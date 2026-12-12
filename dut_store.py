#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DUT 档案（机位）持久层：SQLite 为准，YAML 只用于导入/导出。

为什么从 `config/dut_profiles/*.yaml` 搬到数据库：
  1. 老化架是 40 个物理槽位，一份 yaml 一个文件意味着 40 个文件；改一排要开 10 个编辑
     器，漏一个就少一台。
  2. 文件系统没有事务。批量添加 10 个槽位做到一半失败，留下的是"半数生效"的状态，
     而且没有回滚。数据库一个事务就是全成或全不成。
  3. 没有并发保护。两个浏览器同时改同一个 yaml，后写的静默覆盖前一个。
  4. 删除/改名都要动文件系统，Windows 上还有文件占用（杀软、编辑器）导致的偶发失败。
  5. 没有审计。谁在什么时候把某台机器的 IP 从 .100 改成 .110，查不到。

为什么仍然保留 YAML 导入/导出：
  - 导出 = 备份。40 台机位的配置比日志重要得多，必须能一键打包带走。
  - 导入 = 迁移 + 拷机。换一台服务器部署，把 yaml 丢进 config/dut_profiles 再点一次导入。
  - **但运行时绝不读 YAML**：两套真相迟早不一致，那种 bug 极难查。

关键约束（都是踩过或能预见的坑）：
  - `dut_id` 是主键，且 `runs.dut_id` / `lots` 都存的是这个字符串。**创建后不允许改名**，
    否则历史 run 全部变孤儿。要改展示名请改 `name`。
  - 删除走软删除（`deleted_at`），保留历史关联；同一 IP / 同一槽位在退役后可以重新投入。
    唯一索引用 partial index（`WHERE deleted_at IS NULL`）才能做到这一点。
  - `os_ip` 是 DUT 独占锁的键（见 runs.py 的部分唯一索引），两台机位填同一个 IP
    会导致"一台在跑，另一台也显示空闲"，所以这里必须有唯一约束兜住。
"""

import re
import sqlite3
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

import db
import secret

# ---------------------------------------------------------------- schema

CREATE_PROFILES = """
CREATE TABLE IF NOT EXISTS dut_profiles (
    dut_id     TEXT PRIMARY KEY,
    name       TEXT NOT NULL DEFAULT '',
    env        TEXT NOT NULL DEFAULT '',
    suite      TEXT,
    os_ip      TEXT,
    bmc_ip     TEXT,
    os_user    TEXT,
    os_pass    TEXT,
    enabled    INTEGER NOT NULL DEFAULT 1,
    rack       TEXT NOT NULL DEFAULT 'A',
    slot_code  TEXT,
    slot_row   INTEGER,
    slot_col   INTEGER,
    station    TEXT,
    note       TEXT,
    created_at TEXT,
    updated_at TEXT,
    updated_by TEXT,
    deleted_at TEXT
)
"""

#: 唯一索引一律带 `deleted_at IS NULL`：退役的设备不该继续霸占 IP 和槽位。
#: slot_row / slot_col 单独落列，是为了能 ORDER BY 出物理顺序 ——
#: 靠字符串排 "R10-S1" < "R2-S1"，现场看到的排号会是乱的。
INDEX_PROFILES = (
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_profiles_os_ip ON dut_profiles(os_ip)"
    " WHERE os_ip IS NOT NULL AND os_ip <> '' AND deleted_at IS NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_profiles_slot"
    " ON dut_profiles(rack, slot_code)"
    " WHERE slot_code IS NOT NULL AND slot_code <> '' AND deleted_at IS NULL",
    "CREATE INDEX IF NOT EXISTS ix_profiles_live ON dut_profiles(deleted_at, enabled)",
)

CREATE_SETTINGS = """
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT,
    updated_at TEXT
)
"""

#: 可写列白名单（dut_id 不在其中：主键不可改；时间和操作人由本模块维护）
WRITABLE = ("name", "env", "suite", "os_ip", "bmc_ip", "os_user", "os_pass",
            "enabled", "rack", "slot_code", "station", "note")

#: 机台 station id 的合法形式：与 config/stations/<id>.yaml 的文件名一一对应。
#: 限定字符集是防"填了 ../ 之类把采集器引到别的目录去"。
_STATION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

#: 机架尺寸的默认值：4 排 × 10 列 = 40 槽位，正好一台标准老化架
DEFAULT_RACK = {"rows": 4, "cols": 10, "name": "A"}

_SLOT_RE = re.compile(r"^R(\d{1,3})-S(\d{1,3})$", re.IGNORECASE)


class StoreError(ValueError):
    """数据层可见的业务错误（唯一约束冲突等），由上层转成 4xx。"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def init_dut_db() -> None:
    """建表 + 索引。幂等。

    刻意不在这里碰 `PRAGMA journal_mode=WAL`：WAL 只在 db.init_db() 设置一次。
    多处设置会在并发连接上偶发 "database is locked"。
    """
    with db.get_conn(write=True) as conn:
        conn.execute(CREATE_PROFILES)
        for sql in INDEX_PROFILES:
            conn.execute(sql)
        conn.execute(CREATE_SETTINGS)
        # 老库补列（P4-B 引入）：CREATE TABLE IF NOT EXISTS 不会给已存在的表加列
        cols = {r[1] for r in conn.execute("PRAGMA table_info(dut_profiles)")}
        if "station" not in cols:
            conn.execute("ALTER TABLE dut_profiles ADD COLUMN station TEXT")


# ---------------------------------------------------------------- 槽位编号

def parse_slot(code: Any) -> Optional[Tuple[int, int]]:
    """'R2-S10' -> (2, 10)；非法返回 None。"""
    if code is None:
        return None
    m = _SLOT_RE.match(str(code).strip().upper())
    if not m:
        return None
    row, col = int(m.group(1)), int(m.group(2))
    if row < 1 or col < 1:
        return None
    return row, col


def format_slot(row: int, col: int) -> str:
    return f"R{int(row)}-S{int(col)}"


def norm_slot(code: Any) -> str:
    """规范化槽位号：'r2-s03' -> 'R2-S3'；空值 -> ''；非法抛 StoreError。

    统一大小写和前导零，否则 'R1-S01' 和 'R1-S1' 会被当成两个不同的槽位，
    唯一约束也就白建了。
    """
    if code is None or str(code).strip() == "":
        return ""
    parsed = parse_slot(code)
    if not parsed:
        raise StoreError(f"槽位号格式非法: {code!r}（应形如 R1-S1）")
    return format_slot(*parsed)


def slot_sequence(start: Any, count: int, per_row: int) -> List[str]:
    """从 start 起连续生成 count 个槽位号，按 per_row 换行。

    现场的做法是"从 R1-S1 摆满一排再摆下一排"，所以列号超过 per_row 就进下一排第 1 列。
    """
    head = parse_slot(norm_slot(start))
    if not head:
        raise StoreError("起始槽位非法，应形如 R1-S1")
    if count < 1 or count > 400:
        raise StoreError("数量需在 1~400 之间")
    per_row = max(1, min(int(per_row or 10), 100))
    row, col = head
    out: List[str] = []
    for _ in range(count):
        out.append(format_slot(row, col))
        col += 1
        if col > per_row:
            col = 1
            row += 1
    return out


# ---------------------------------------------------------------- 设置（KV）

def get_settings() -> Dict[str, Any]:
    """机架尺寸。缺省返回 DEFAULT_RACK（4×10=40 槽位）。"""
    out = dict(DEFAULT_RACK)
    with db.get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
    raw = {r["key"]: r["value"] for r in rows}
    for k in ("rows", "cols"):
        try:
            v = int(raw.get(f"rack_{k}") or 0)
            if v > 0:
                out[k] = min(v, 100)
        except (TypeError, ValueError):
            pass
    if raw.get("rack_name"):
        out["name"] = raw["rack_name"]
    return out


def save_settings(rows: Optional[int] = None, cols: Optional[int] = None,
                  name: Optional[str] = None) -> Dict[str, Any]:
    payload: Dict[str, str] = {}
    if rows is not None:
        payload["rack_rows"] = str(max(1, min(int(rows), 100)))
    if cols is not None:
        payload["rack_cols"] = str(max(1, min(int(cols), 100)))
    if name is not None:
        payload["rack_name"] = (name or "A").strip()[:32] or "A"
    if payload:
        ts = _now()
        with db.get_conn(write=True) as conn:
            for k, v in payload.items():
                conn.execute(
                    "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value = excluded.value,"
                    " updated_at = excluded.updated_at",
                    (k, v, ts),
                )
    return get_settings()


# ---------------------------------------------------------------- 读写

def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["enabled"] = bool(d.get("enabled"))
    return d


def list_all(include_disabled: bool = True,
             include_deleted: bool = False) -> List[Dict[str, Any]]:
    """全部档案，按物理槽位顺序（未分配槽位的排在最后，按 dut_id）。"""
    where: List[str] = []
    args: List[Any] = []
    if not include_deleted:
        where.append("deleted_at IS NULL")
    if not include_disabled:
        where.append("enabled = 1")
    sql = "SELECT * FROM dut_profiles"
    if where:
        sql += " WHERE " + " AND ".join(where)
    # 没分配槽位的排最后；有槽位的按 row/col 数值排（不是字符串排）
    sql += (" ORDER BY (slot_row IS NULL), slot_row, slot_col,"
            " rack, dut_id")
    with db.get_conn() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [_row_to_dict(r) for r in rows]


def get(dut_id: str) -> Optional[Dict[str, Any]]:
    """按主键取一条（含账号密码，**不得直接返回前端**）。已删除的也返回。

    返回的 os_pass 是**解密后的明文** —— 调用方（env_factory）要拿它去 login。
    密文只在库里，`list_all()` 才按密文返回（导出时用）。
    """
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM dut_profiles WHERE dut_id = ?", (dut_id,)
        ).fetchone()
    if not row:
        return None
    d = _row_to_dict(row)
    d["os_pass"] = secret.decrypt(d.get("os_pass"))
    return d


def _exists(conn, dut_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM dut_profiles WHERE dut_id = ?", (dut_id,)
    ).fetchone() is not None


def _check_unique(conn, payload: Dict[str, Any],
                  exclude: Optional[str] = None) -> None:
    """把唯一约束翻译成人话。

    不靠 sqlite3.IntegrityError 的英文原文报错（"UNIQUE constraint failed:
    dut_profiles.os_ip"），前端直接显示会看不懂。
    """
    os_ip = (payload.get("os_ip") or "").strip()
    if os_ip:
        row = conn.execute(
            "SELECT dut_id FROM dut_profiles WHERE os_ip = ?"
            " AND deleted_at IS NULL AND dut_id <> ?",
            (os_ip, exclude or ""),
        ).fetchone()
        if row:
            raise StoreError(f"IP {os_ip} 已被「{row['dut_id']}」占用，一台机器只能对应一个机位")
    code = payload.get("slot_code") or ""
    if code:
        row = conn.execute(
            "SELECT dut_id FROM dut_profiles WHERE slot_code = ? AND rack = ?"
            " AND deleted_at IS NULL AND dut_id <> ?",
            (code, payload.get("rack") or "A", exclude or ""),
        ).fetchone()
        if row:
            raise StoreError(f"槽位 {code} 已被「{row['dut_id']}」占用")


def _normalize(payload: Dict[str, Any]) -> Dict[str, Any]:
    """只保留白名单列并做类型/格式归一。"""
    out: Dict[str, Any] = {}
    for k in WRITABLE:
        if k not in payload:
            continue
        v = payload[k]
        if k == "enabled":
            out[k] = 1 if v in (True, 1, "1", "true", "True", "on") else 0
        elif k == "os_pass":
            # 密码落盘即加密（Fernet）。空值保持空；已经是密文的原样写入，
            # 避免"导出再导入"时被套上两层密文。
            out[k] = secret.encrypt(v)
        elif k == "slot_code":
            out[k] = norm_slot(v)
        elif k == "station":
            val = (v or "").strip() if isinstance(v, str) else ""
            if val and not _STATION_RE.match(val):
                raise StoreError(
                    f"station 只能是文件名（字母数字 _ . -），当前 {v!r}")
            out[k] = val
        elif v is None:
            out[k] = ""
        else:
            out[k] = str(v).strip()
    if "slot_code" in out:
        parsed = parse_slot(out["slot_code"])
        out["slot_row"] = parsed[0] if parsed else None
        out["slot_col"] = parsed[1] if parsed else None
    if not out.get("rack"):
        out["rack"] = payload.get("rack") or "A"
    out["rack"] = str(payload.get("rack") or out.get("rack") or "A").strip()[:16] or "A"
    return out


def insert(dut_id: str, payload: Dict[str, Any],
           operator: str = "") -> Dict[str, Any]:
    data = _normalize(payload)
    data.setdefault("enabled", 1)
    ts = _now()
    data.update({"dut_id": dut_id, "created_at": ts, "updated_at": ts,
                 "updated_by": operator or "", "deleted_at": None})
    data.setdefault("name", dut_id)
    if not data.get("name"):
        data["name"] = dut_id
    cols = list(data.keys())
    sql = (f"INSERT INTO dut_profiles ({', '.join(cols)})"
           f" VALUES ({', '.join('?' for _ in cols)})")
    try:
        with db.get_conn(write=True) as conn:
            if _exists(conn, dut_id):
                raise StoreError(f"dut_id「{dut_id}」已存在（含已退役记录，"
                                 f"请换一个编号或在列表里恢复）")
            _check_unique(conn, data)
            conn.execute(sql, [data[c] for c in cols])
    except sqlite3.IntegrityError as exc:
        raise StoreError(f"写入冲突: {exc}")
    return get(dut_id) or {}


def update(dut_id: str, payload: Dict[str, Any],
           operator: str = "") -> Dict[str, Any]:
    """按字段更新。未传的列保持原值（不做"缺省即清空"）。"""
    data = _normalize(payload)
    if not data:
        return get(dut_id) or {}
    cur = get(dut_id)
    if not cur:
        raise StoreError(f"机位「{dut_id}」不存在")
    if cur.get("deleted_at"):
        raise StoreError(f"机位「{dut_id}」已退役，请先恢复再修改")
    # rack 只在显式传了才改：_normalize 为了 INSERT 会补默认值 'A'，
    # 这里若照单全收，改个备注就会把机架 A 之外的位置全搬回 A。
    rack = data.pop("rack", None) or (cur.get("rack") or "A")
    check = {"rack": rack,
             "os_ip": data.get("os_ip", cur.get("os_ip") or ""),
             "slot_code": data.get("slot_code", cur.get("slot_code") or "")}
    data["updated_at"] = _now()
    data["updated_by"] = operator or ""
    cols = list(data.keys())
    sql = ("UPDATE dut_profiles SET "
           + ", ".join(f"{c} = ?" for c in cols)
           + " WHERE dut_id = ? AND deleted_at IS NULL")
    try:
        with db.get_conn(write=True) as conn:
            _check_unique(conn, check, exclude=dut_id)
            conn.execute(sql, [data[c] for c in cols] + [dut_id])
    except sqlite3.IntegrityError as exc:
        raise StoreError(f"写入冲突: {exc}")
    return get(dut_id) or {}


def soft_delete(dut_id: str, operator: str = "") -> bool:
    """退役：只打 deleted_at，保留历史 run 的关联。

    刻意**不**清空 os_ip / slot_code：退役往往是"板卡返修，过几天还回来"，
    清掉就丢失了它原本占的位置。部分唯一索引带 `deleted_at IS NULL`，
    所以这两个资源会立即被释放给新设备；如果被占了，restore() 会明确告知。
    """
    ts = _now()
    with db.get_conn(write=True) as conn:
        cur = conn.execute(
            "UPDATE dut_profiles SET deleted_at = ?, updated_at = ?,"
            " updated_by = ?, enabled = 0 WHERE dut_id = ? AND deleted_at IS NULL",
            (ts, ts, operator or "", dut_id),
        )
        return cur.rowcount > 0


def restore(dut_id: str, operator: str = "") -> bool:
    """恢复一个已退役的机位。

    恢复前必须重新检查 os_ip / slot_code 是否已被别人占用 —— 退役时这两个资源是
    立刻释放的，很可能已经被新设备拿去用。直接 UPDATE 会撞部分唯一索引，抛出来的
    是一句英文 IntegrityError，现场根本看不懂，所以这里先查再给中文原因。
    """
    raw = get(dut_id)
    if not raw or not raw.get("deleted_at"):
        return False
    with db.get_conn(write=True) as conn:
        _check_unique(conn, {"rack": raw.get("rack") or "A",
                             "os_ip": raw.get("os_ip") or "",
                             "slot_code": raw.get("slot_code") or ""},
                      exclude=dut_id)
        ts = _now()
        try:
            cur = conn.execute(
                "UPDATE dut_profiles SET deleted_at = NULL, updated_at = ?,"
                " updated_by = ? WHERE dut_id = ? AND deleted_at IS NOT NULL",
                (ts, operator or "", dut_id),
            )
        except sqlite3.IntegrityError as exc:
            raise StoreError(f"恢复失败，位置或 IP 已被占用: {exc}")
        return cur.rowcount > 0


def hard_delete(dut_id: str) -> bool:
    """彻底抹掉一条记录。仅用于"建错了要重来"，接口层只对无历史 run 的开放。"""
    with db.get_conn(write=True) as conn:
        cur = conn.execute("DELETE FROM dut_profiles WHERE dut_id = ?", (dut_id,))
        return cur.rowcount > 0


def used_slots(rack: str = "A") -> Dict[str, str]:
    """{slot_code: dut_id}，用于批量添加时跳过已占用位置。"""
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT slot_code, dut_id FROM dut_profiles"
            " WHERE deleted_at IS NULL AND rack = ? AND slot_code <> ''",
            (rack,),
        ).fetchall()
    return {r["slot_code"]: r["dut_id"] for r in rows}


def count_live() -> int:
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(1) AS c FROM dut_profiles WHERE deleted_at IS NULL"
        ).fetchone()
    return int(row["c"]) if row else 0


def next_dut_seq(prefix: str) -> int:
    """批量添加时接着现有最大编号往下排（工位-007 -> 8）。

    扫全表而不是只看未删除的：编号被退役设备占着时直接复用会撞主键。
    """
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT dut_id FROM dut_profiles WHERE dut_id LIKE ?",
            (prefix + "%",),
        ).fetchall()
    top = 0
    for r in rows:
        tail = str(r["dut_id"])[len(prefix):]
        if tail.isdigit():
            top = max(top, int(tail))
    return top + 1
