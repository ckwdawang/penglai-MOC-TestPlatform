# -*- coding: utf-8 -*-
"""批次（Lot）：老化架一次上架的 N 台 DUT 作为一个整体来追踪。

为什么需要它：
单台测试关心"这一台过没过"，老化架关心"这一批 40 台里哪几台要挑出来"。
没有批次概念时，40 条 run 在历史列表里是散的，班组长要自己数。

设计取舍：
- **批次不复制任何执行逻辑**。它只是给 runs 打一个 lot_id 标签，
  真正的执行仍由 run_manager / run_runner 完成，避免出现第二套执行路径
  （scheduler/dut_worker.py 就是当年的复制品，已经漂移过）。
- **状态与计数都是实时聚合出来的**，不落冗余字段。
  40 台规模下一次 GROUP BY 是常量级开销，比维护一致性更划算。
- 批次状态词表与 run 保持一致（pending/running/pass/fail/stopped/error），
  前端可以直接复用同一套 badge 样式。
"""

import sqlite3
import uuid
from typing import Any, Dict, List, Optional

from db import get_conn, now_str

#: 批次状态。与 run 复用同一套终态词，前端无需另写一套配色
LOT_PENDING = "pending"
LOT_RUNNING = "running"
LOT_PASS = "pass"
LOT_FAIL = "fail"
LOT_STOPPED = "stopped"

TERMINAL = {LOT_PASS, LOT_FAIL, LOT_STOPPED}

CREATE_LOTS = """
CREATE TABLE IF NOT EXISTS lots (
    id          TEXT PRIMARY KEY,
    name        TEXT,
    suite       TEXT,
    test_mode   TEXT,
    stages      TEXT,
    kk_version  TEXT,
    operator    TEXT,
    status      TEXT,
    phase       TEXT,
    expected    INTEGER DEFAULT 0,
    note        TEXT,
    created_at  TEXT,
    started_at  TEXT,
    finished_at TEXT
)
"""

#: 批次阶段。老化架的价值就在这个顺序上：
#: 先全批跑 FCT 把坏板挑出来，再只让合格的进 KK —— 否则一块 SSD 挂了的板子
#: 会白跑 9 小时 KK，机位时间被白白吃掉。
PHASE_FCT = "fct"
PHASE_KK = "kk"
PHASE_DONE = "done"


def init_lots_db() -> None:
    """建表 + 索引 + 轻量迁移。幂等。"""
    with get_conn(write=True) as conn:
        conn.execute(CREATE_LOTS)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(lots)").fetchall()}
        if "phase" not in cols:
            # 阶段化编排引入：fct → kk → done
            conn.execute("ALTER TABLE lots ADD COLUMN phase TEXT")
            # 老批次没有阶段概念，直接视为已完成，不参与推进
            conn.execute("UPDATE lots SET phase = 'done' WHERE phase IS NULL")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_lots_created ON lots(created_at)")


def new_lot_id() -> str:
    return "lot_" + uuid.uuid4().hex[:10]


def create_lot(name: str, suite: str = "", test_mode: str = "formal",
               stages: Optional[List[str]] = None, kk_version: str = "",
               operator: str = "", expected: int = 0, note: str = "",
               phase: str = PHASE_FCT) -> Dict[str, Any]:
    lot_id = new_lot_id()
    stage_list = [s for s in (stages or []) if s]
    with get_conn(write=True) as conn:
        conn.execute(
            "INSERT INTO lots (id, name, suite, test_mode, stages, kk_version,"
            " operator, status, phase, expected, note, created_at, started_at, finished_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL)",
            (lot_id, name, suite, test_mode, ",".join(stage_list),
             kk_version, operator, LOT_PENDING,
             # 不需要 KK 的批次直接进入 done，避免编排器反复空转
             phase if "kk" in stage_list else PHASE_DONE,
             expected, note, now_str()),
        )
    got = get_lot(lot_id)
    assert got is not None
    return got


def _row(row: sqlite3.Row) -> Dict[str, Any]:
    return dict(row)


def get_lot(lot_id: str, with_runs: bool = True) -> Optional[Dict[str, Any]]:
    """批次详情。计数与状态实时聚合。"""
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM lots WHERE id = ?", (lot_id,)).fetchone()
        if r is None:
            return None
        lot = _row(r)
        lot["counts"] = _counts(conn, lot_id, lot.get("stages") or "")
        if with_runs:
            rows = conn.execute(
                "SELECT id, dut_id, os_ip, slot_code, suite, sn, test_mode, stages,"
                " status, exit_code, report_dir, round_stamp, error_msg,"
                " created_at, started_at, finished_at"
                " FROM runs WHERE lot_id = ? ORDER BY created_at, dut_id",
                (lot_id,),
            ).fetchall()
            lot["runs"] = [_row(x) for x in rows]
        else:
            lot["runs"] = []
    return lot


def _fill(bucket: Dict[str, int]) -> Dict[str, int]:
    out = dict(bucket)
    for k in ("pending", "running", "pass", "fail", "stopped", "error", "interrupted"):
        out.setdefault(k, 0)
    return out


def _counts(conn, lot_id: str, stages: str = "") -> Dict[str, Any]:
    """按阶段分组统计。

    批次可能先后有两批 run：FCT 一批、KK 一批。分开展示才对得上现场语义
    ——「FCT 40 台过 38，KK 38 台过 35」。顶层字段给的是**最终结果**
    （有 KK 就看 KK，没有就看 FCT），供列表页和状态推导使用。
    """
    rows = conn.execute(
        "SELECT stages, status, COUNT(1) AS n FROM runs WHERE lot_id = ?"
        " GROUP BY stages, status",
        (lot_id,),
    ).fetchall()

    fct: Dict[str, int] = {}
    kk: Dict[str, int] = {}
    for r in rows:
        bucket = kk if (r["stages"] or "") == "kk" else fct
        bucket[r["status"]] = bucket.get(r["status"], 0) + r["n"]

    need_kk = "kk" in (stages or "")
    total = max(sum(fct.values()), sum(kk.values()))
    final = kk if (need_kk and kk) else fct
    final = _fill(final)

    return {
        "total": total,
        "need_kk": need_kk,
        "fct": _fill(fct),
        "kk": _fill(kk),
        # 顶层：最终结果（KK 优先）
        "pending": final["pending"],
        "running": final["running"],
        "pass": final["pass"],
        "fail": final["fail"] + final["error"] + final["interrupted"],
        "stopped": final["stopped"],
        "error": final["error"],
        "interrupted": final["interrupted"],
    }


def derive_status(counts: Dict[str, Any], need_kk: bool = None) -> str:
    """由成员 run 的状态推导批次状态。纯函数，不碰数据库。

    「FCT 都跑完了但 KK 还没建出来」这一瞬间必须判成 running，
    否则前端会先闪一下 fail 再变 running，看着像出了故障。
    """
    if need_kk is None:
        need_kk = bool(counts.get("need_kk"))

    total = counts.get("total", 0)
    if total == 0:
        return LOT_PENDING
    if counts.get("pending", 0) or counts.get("running", 0):
        return LOT_RUNNING

    fct = counts.get("fct") or {}
    kk = counts.get("kk") or {}
    if need_kk and not sum(kk.values()):
        # FCT 全结束、KK 尚未开始：还有合格机位就说明即将推进
        return LOT_RUNNING if fct.get("pass", 0) else LOT_FAIL

    if counts.get("pass", 0) == total:
        return LOT_PASS
    if counts.get("stopped", 0) == total:
        return LOT_STOPPED
    return LOT_FAIL


def rename_lot(lot_id: str, name: str) -> None:
    """改名。整批提交时个别机位可能失败，名字里的台数要按实际成功数修正。"""
    with get_conn(write=True) as conn:
        conn.execute("UPDATE lots SET name = ? WHERE id = ?", (name, lot_id))


def delete_lot(lot_id: str) -> bool:
    """删除批次记录（仅用于「整批提交全部失败」的清理，不删成员 run）。"""
    with get_conn(write=True) as conn:
        cur = conn.execute("DELETE FROM lots WHERE id = ?", (lot_id,))
    return cur.rowcount > 0


def set_phase(lot_id: str, phase: str) -> None:
    with get_conn(write=True) as conn:
        conn.execute("UPDATE lots SET phase = ? WHERE id = ?", (phase, lot_id))


def list_active_lots(limit: int = 50) -> List[Dict[str, Any]]:
    """给编排器用：还没走完阶段、且仍在推进中的批次（不含 done）。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM lots WHERE COALESCE(phase,'done') != ?"
            " ORDER BY created_at DESC LIMIT ?",
            (PHASE_DONE, limit),
        ).fetchall()
        out = []
        for r in rows:
            d = _row(r)
            d["counts"] = _counts(conn, d["id"], d.get("stages") or "")
            out.append(d)
    return out


def runs_of_lot(lot_id: str, stage: Optional[str] = None) -> List[Dict[str, Any]]:
    """批次下的 run。stage 传 'kk' 只看 KK 批，传 'fct' 只看 FCT 批。

    批次模式的 run 是分阶段创建的（stages 字段为 'fct' 或 'kk'），
    单台模式则是 'fct,kk'，归入 FCT 批。
    """
    sql = "SELECT * FROM runs WHERE lot_id = ?"
    args: List[Any] = [lot_id]
    if stage == "kk":
        sql += " AND stages = 'kk'"
    elif stage == "fct":
        sql += " AND stages != 'kk'"
    sql += " ORDER BY dut_id"
    with get_conn() as conn:
        return [_row(r) for r in conn.execute(sql, args).fetchall()]


def refresh_lot(lot_id: str) -> Dict[str, Any]:
    """按成员 run 的状态聚合出批次状态，并补 started_at / finished_at。

    聚合规则（刻意保守）：
      - 还有 pending/running 的成员 → running
      - 全部终态：全 pass → pass；否则 fail（含 stopped/error）
    这条规则不需要额外的"批次状态机"就能正确反映现状，
    真正的阶段化编排（FCT 全批筛完再进 KK）由上层按 stages 驱动。
    """
    with get_conn(write=True) as conn:
        r = conn.execute("SELECT * FROM lots WHERE id = ?", (lot_id,)).fetchone()
        if r is None:
            return {}
        lot = _row(r)
        counts = _counts(conn, lot_id, lot.get("stages") or "")
        status = derive_status(counts)

        started = lot.get("started_at")
        if not started and (counts["running"] or counts["pass"] or counts["fail"]):
            started = now_str()

        finished = lot.get("finished_at")
        if status in TERMINAL and not finished:
            finished = now_str()
        elif status not in TERMINAL:
            finished = None

        conn.execute(
            "UPDATE lots SET status = ?, started_at = ?, finished_at = ? WHERE id = ?",
            (status, started, finished, lot_id),
        )
    got = get_lot(lot_id)
    assert got is not None
    return got


def list_lots(limit: int = 20, offset: int = 0,
              status: Optional[str] = None) -> Dict[str, Any]:
    """批次列表（不含 runs 明细，只带计数）。最新的在前。"""
    limit = max(1, min(int(limit), 200))
    where, args = "1=1", []
    if status:
        where += " AND status = ?"
        args.append(status)

    with get_conn() as conn:
        total = conn.execute(
            f"SELECT COUNT(1) AS n FROM lots WHERE {where}", args
        ).fetchone()["n"]
        rows = conn.execute(
            f"SELECT * FROM lots WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            args + [limit, offset],
        ).fetchall()
        items = []
        for r in rows:
            d = _row(r)
            d["counts"] = _counts(conn, d["id"], d.get("stages") or "")
            # 显示状态用实时推导值，避免依赖落库的那份可能滞后的 status
            d["status"] = derive_status(d["counts"])
            items.append(d)
    return {"total": total, "limit": limit, "offset": offset, "lots": items}


def lots_summary() -> Dict[str, int]:
    """首页汇总条用：各状态的批次数。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(1) AS n FROM lots GROUP BY status"
        ).fetchall()
    out = {r["status"]: r["n"] for r in rows}
    out["total"] = sum(out.values())
    return out
