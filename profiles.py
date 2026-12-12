#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DUT 档案门面（对外唯一入口）

历史背景：本模块最早直接读 `config/dut_profiles/<dut_id>.yaml`，web 上只能选不能改。
现在档案已经搬到 SQLite（见 dut_store.py），本模块只是把它包成稳定的函数签名，
调用方（run_manager / run_runner / app.py）不需要感知存储介质换过。

字段（与 dut_profiles 表一致）：
  dut_id    主键，创建后不可改（runs.dut_id 引用它）
  name      展示名
  env       基础 env（dev = MOC2.0 / j43 = MOC1.5 / demo = 演示），必填
  os_ip     DUT 的 OS 地址，也是 DUT 独占锁的键
  bmc_ip    BMC 地址，可空（MOC1.5 无独立 BMC）
  suite     默认 suite（v1.5 / v2.0 / demo）
  rack      机架名，默认 A
  slot_code 槽位号 R{n}-S{m}，可空（空 = 未分配物理位置）
  os_user   可空，空 = 沿用 env
  os_pass   可空，空 = 沿用 env；**绝不返回前端**
  enabled   是否在 web 上可选
  note      备注
"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

import dut_store
import secret

BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / "config" / "dut_profiles"

_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9\-.]{0,253})$")

#: dut_id 允许中文（如 "工位-001"）。\w 在 Python3 默认 re.UNICODE 下包含汉字；
#: 显式排除路径分隔符与 ".."，防止通过 dut_id 做目录穿越（导出/导入时仍会拼路径）。
_DUT_ID_RE = re.compile(r"^[\w\-.]{1,64}$", re.UNICODE)


class ProfileError(ValueError):
    """profile 不存在 / 字段非法 / 唯一约束冲突。"""


def _check_dut_id(dut_id: str) -> str:
    dut_id = (dut_id or "").strip()
    if (not dut_id or not _DUT_ID_RE.match(dut_id)
            or dut_id in (".", "..")):
        raise ProfileError(f"dut_id 非法: {dut_id!r}（允许中文、字母、数字、- _ .，最长 64）")
    return dut_id


def _public_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    """对外结构：绝不返回密码明文，只给"是否已单独配置"的布尔。"""
    code = (raw.get("slot_code") or "").strip()
    return {
        "dut_id": raw.get("dut_id"),
        "name": raw.get("name") or raw.get("dut_id"),
        "env": raw.get("env") or "",
        "suite": raw.get("suite") or "",
        "os_ip": raw.get("os_ip") or "",
        "bmc_ip": raw.get("bmc_ip") or "",
        "enabled": bool(raw.get("enabled")),
        "rack": raw.get("rack") or "A",
        "slot_code": code,
        "slot": dut_store.parse_slot(code)[1] if code else None,  # 兼容旧前端
        # 绑定的机台配置（config/stations/<station>.yaml）。空 = 走旧的 env 路径
        "station": raw.get("station") or "",
        "note": raw.get("note") or "",
        "has_own_credential": bool((raw.get("os_user") or "").strip()),
        "retired": bool(raw.get("deleted_at")),
        "updated_at": raw.get("updated_at") or "",
        "updated_by": raw.get("updated_by") or "",
    }


# ---------------------------------------------------------------- 读

def list_profiles(include_disabled: bool = True,
                  include_retired: bool = False) -> List[Dict[str, Any]]:
    """全部档案，按机架物理顺序（R 行 → S 列）。

    排序在 SQL 里按 slot_row / slot_col 数值做 —— 字符串排序会得到
    R10-S1 排在 R2-S1 前面，现场看排号是乱的。
    """
    return [_public_view(r) for r in
            dut_store.list_all(include_disabled=include_disabled,
                               include_deleted=include_retired)]


def get_profile(dut_id: str) -> Dict[str, Any]:
    """内部使用：返回原始字段（含账号密码），**不得直接返回给前端**。

    只做"存在、未退役"的最低校验；能否真正运行由 validate_for_run() 判断 ——
    禁用的机位也要能被读到，前端要看得到它为什么不可选。
    """
    raw = dut_store.get(_check_dut_id(dut_id))
    if not raw:
        raise ProfileError(f"DUT profile 不存在: {dut_id}（请到「机位配置」新增）")
    if raw.get("deleted_at"):
        raise ProfileError(f"DUT profile 已退役: {dut_id}（请先在「机位配置」恢复）")
    return raw


def public_profile(dut_id: str) -> Dict[str, Any]:
    return _public_view(get_profile(dut_id))


def validate_for_run(dut_id: str, raw: Dict[str, Any]) -> str:
    """校验该 profile 是否可以真正发起测试，返回 os_ip。不合格抛 ProfileError。"""
    if not raw.get("enabled"):
        note = (raw.get("note") or "").strip()
        raise ProfileError(f"{dut_id} 已禁用"
                           + (f"：{note}" if note else ""))
    os_ip = (raw.get("os_ip") or "").strip()
    if not os_ip:
        raise ProfileError(f"{dut_id} 未配置 os_ip，无法运行（机位可能离线，请填实 IP 后再启用）")
    if not _HOST_RE.match(os_ip):
        raise ProfileError(f"{dut_id}: os_ip 格式非法: {os_ip}")
    if not (raw.get("env") or "").strip():
        raise ProfileError(f"{dut_id}: 缺少 env 字段")
    return os_ip


def build_env_params(raw: Dict[str, Any]) -> Dict[str, Any]:
    """把 profile 转成 env_factory.build_env_file 的 params。

    只传非空值，避免用空串把基础 env 里的账号覆盖掉。
    """
    params: Dict[str, Any] = {}
    bmc_ip = (raw.get("bmc_ip") or "").strip()
    if bmc_ip:
        params["bmc_ip"] = bmc_ip
    os_user = (raw.get("os_user") or "").strip()
    if os_user:
        params["os_user"] = os_user
    os_pass = raw.get("os_pass")
    if isinstance(os_pass, str) and os_pass.strip():
        params["os_pass"] = os_pass
    return params


# ---------------------------------------------------------------- 写

def _validate_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """落库前的业务校验。返回清洗后的 payload。"""
    out = dict(payload)
    os_ip = (out.get("os_ip") or "").strip()
    if os_ip and not _HOST_RE.match(os_ip):
        raise ProfileError(f"os_ip 格式非法: {os_ip}")
    bmc_ip = (out.get("bmc_ip") or "").strip()
    if bmc_ip and not _HOST_RE.match(bmc_ip):
        raise ProfileError(f"bmc_ip 格式非法: {bmc_ip}")
    if "slot_code" in out:
        try:
            out["slot_code"] = dut_store.norm_slot(out["slot_code"])
        except dut_store.StoreError as exc:
            raise ProfileError(str(exc))
    return out


def create_profile(dut_id: str, payload: Dict[str, Any],
                   operator: str = "") -> Dict[str, Any]:
    """新增一台机位/槽位。dut_id 重复（含已退役）直接拒绝，避免覆盖。"""
    dut_id = _check_dut_id(dut_id)
    data = _validate_payload(payload)
    if not (data.get("env") or "").strip():
        raise ProfileError("env 必填（dev / j43 / demo）")
    try:
        raw = dut_store.insert(dut_id, data, operator=operator)
    except dut_store.StoreError as exc:
        raise ProfileError(str(exc))
    return _public_view(raw)


def update_profile(dut_id: str, payload: Dict[str, Any],
                   operator: str = "") -> Dict[str, Any]:
    """按字段更新。注意：dut_id 不可改，改的是 name。"""
    dut_id = _check_dut_id(dut_id)
    data = _validate_payload(payload)
    if "env" in data and not data["env"]:
        raise ProfileError("env 不能为空")
    try:
        raw = dut_store.update(dut_id, data, operator=operator)
    except dut_store.StoreError as exc:
        raise ProfileError(str(exc))
    return _public_view(raw)


def retire_profile(dut_id: str, operator: str = "") -> bool:
    """退役（软删除）：保留历史 run 关联，但不再出现在可选机位里。"""
    dut_id = _check_dut_id(dut_id)
    return dut_store.soft_delete(dut_id, operator=operator)


def restore_profile(dut_id: str, operator: str = "") -> bool:
    try:
        return dut_store.restore(dut_id, operator=operator)
    except dut_store.StoreError as exc:
        raise ProfileError(str(exc))


def has_history(dut_id: str) -> bool:
    """该机位是否跑过测试。跑过的只能用退役，不能物理删除。"""
    try:
        import runs
        return bool(runs.count_runs(dut_id=dut_id))
    except Exception:
        return False


def delete_profile(dut_id: str) -> bool:
    """物理删除。**只允许从未跑过测试的机位**。

    跑过的机位一旦物理删除，runs 里的 dut_id 就成了悬空字符串，
    统计页按机位聚合时会冒出一行查不到配置的幽灵数据。
    """
    dut_id = _check_dut_id(dut_id)
    if has_history(dut_id):
        raise ProfileError(f"「{dut_id}」已有测试记录，只能退役不能删除"
                           f"（否则历史报告会指不到机位）")
    return dut_store.hard_delete(dut_id)


# ---------------------------------------------------------------- 批量

def bulk_create(start_slot: str, count: int, payload: Dict[str, Any],
                id_prefix: str = "工位-",                 start_seq: Optional[int] = None,
                operator: str = "") -> Dict[str, Any]:
    """从某个槽位起连续创建 count 台，自动编号与分配槽位。

    IP 支持两种模式：
      - 手填：payload 里给 os_ip，则按 ip_step 递增（默认 1）
      - 留空：只建槽位档案，IP 之后再填（现场常先摆板再配网）

    返回 {"created": [...], "skipped": [...], "errors": [...]}，
    单条失败不影响其他条 —— 40 个槽位不能因为第 17 个 IP 冲突就全废。
    """
    settings = dut_store.get_settings()
    per_row = int(payload.pop("_per_row", 0) or settings["cols"])
    codes = dut_store.slot_sequence(start_slot, count, per_row)
    used = dut_store.used_slots(payload.get("rack") or "A")

    ip_start = (payload.get("os_ip") or "").strip()
    ip_step = int(payload.get("_ip_step") or 1)
    base_payload = {k: v for k, v in payload.items() if not k.startswith("_")}
    base_payload.pop("os_ip", None)

    seq = int(start_seq or dut_store.next_dut_seq(id_prefix))
    created: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    for i, code in enumerate(codes):
        if code in used:
            skipped.append({"slot_code": code, "reason": f"已被「{used[code]}」占用"})
            continue
        dut_id = f"{id_prefix}{seq:03d}"
        seq += 1
        item = dict(base_payload)
        item["slot_code"] = code
        if not item.get("name"):
            # 默认展示名用编号：卡片上"R1-S3"是大字，"工位-003"是副标题，
            # 两者都等于槽位号就重复了
            item["name"] = dut_id
        if ip_start:
            try:
                item["os_ip"] = _bump_ip(ip_start, i * ip_step)
            except ValueError as exc:
                errors.append({"slot_code": code, "reason": str(exc)})
                continue
        try:
            created.append(create_profile(dut_id, item, operator=operator))
        except ProfileError as exc:
            errors.append({"slot_code": code, "dut_id": dut_id, "reason": str(exc)})

    return {"created": created, "skipped": skipped, "errors": errors,
            "slots": codes, "settings": settings}


def _bump_ip(ip: str, offset: int) -> str:
    """IPv4 末段递增。跨段（.255 → 下一段）不做，直接报错让人显式指定。"""
    parts = ip.split(".")
    if len(parts) != 4:
        raise ValueError(f"IP 格式非法: {ip}")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        raise ValueError(f"IP 格式非法: {ip}")
    if any(n < 0 or n > 255 for n in nums):
        raise ValueError(f"IP 格式非法: {ip}")
    last = nums[3] + offset
    if last > 254:
        raise ValueError(f"IP 递增越界: {ip} + {offset}（末段超过 254，请换起始地址）")
    return f"{nums[0]}.{nums[1]}.{nums[2]}.{last}"


# ---------------------------------------------------------------- YAML 导入 / 导出

def import_from_yaml(operator: str = "", overwrite: bool = False) -> Dict[str, Any]:
    """把 config/dut_profiles/*.yaml 导入数据库（迁移 / 拷机用）。

    运行时不读 YAML，所以这是一个**显式动作**，不是启动时的隐式行为。
    已存在的 dut_id 默认跳过（不覆盖现场改过的配置），overwrite=True 才覆盖。
    """
    result: Dict[str, Any] = {"imported": [], "skipped": [], "errors": []}
    if not PROFILE_DIR.exists():
        return result
    for f in sorted(PROFILE_DIR.glob("*.yaml")):
        dut_id = f.stem
        try:
            with open(f, "r", encoding="utf-8") as fh:
                raw = yaml.safe_load(fh) or {}
            if not isinstance(raw, dict):
                raise ValueError("内容不是 YAML 字典")
        except Exception as exc:
            result["errors"].append({"file": f.name,
                                     "reason": f"{type(exc).__name__}: {exc}"})
            continue
        exists = dut_store.get(dut_id) is not None
        if exists and not overwrite:
            result["skipped"].append({"dut_id": dut_id, "reason": "已存在"})
            continue
        payload = {
            "name": raw.get("name") or dut_id,
            "env": raw.get("env") or "",
            "suite": raw.get("suite") or "",
            "os_ip": raw.get("os_ip") or "",
            "bmc_ip": raw.get("bmc_ip") or "",
            "os_user": raw.get("os_user") or "",
            "os_pass": raw.get("os_pass") or "",
            "enabled": raw.get("enabled", True),
            "station": raw.get("station") or "",
            "note": raw.get("note") or "",
        }
        # yaml 里若有 slot 序号（旧字段），换算成 R/S；没有就留空等人工分配，
        # 绝不按文件名顺序瞎猜 —— 猜错就是"报告对不上物理位置"。
        slot_no = raw.get("slot")
        if slot_no not in (None, ""):
            try:
                n = int(slot_no)
                cols = dut_store.get_settings()["cols"]
                payload["slot_code"] = dut_store.format_slot(
                    (n - 1) // cols + 1, (n - 1) % cols + 1)
            except (TypeError, ValueError):
                pass
        try:
            if exists:
                update_profile(dut_id, payload, operator=operator)
                result["imported"].append({"dut_id": dut_id, "action": "overwrite"})
            else:
                create_profile(dut_id, payload, operator=operator)
                result["imported"].append({"dut_id": dut_id, "action": "create"})
        except ProfileError as exc:
            result["errors"].append({"file": f.name, "reason": str(exc)})
    return result


def export_yaml(plain: bool = False) -> Dict[str, Any]:
    """导出全部在用档案（**含密码**，仅供管理员备份/拷机）。

    默认导出的是**密文**（`enc:v1:…`）：备份文件常被拷来拷去，明文就等于把现场
    所有机器的口令撒出去。密文只有在持有同一把密钥的机器上才有用 ——
    换机器部署时把 `data/.mpwy_key`（或环境变量 MOC_SECRET_KEY）一起带过去即可。

    `plain=True` 才导出明文，给"要导进另一套完全不同密钥的平台"这种场景用。
    两个分支都必须限 admin。
    """
    items = []
    for raw in dut_store.list_all(include_deleted=False):
        pwd = raw.get("os_pass") or ""
        items.append({
            "dut_id": raw["dut_id"],
            "name": raw.get("name") or raw["dut_id"],
            "env": raw.get("env") or "",
            "suite": raw.get("suite") or "",
            "os_ip": raw.get("os_ip") or "",
            "bmc_ip": raw.get("bmc_ip") or "",
            "os_user": raw.get("os_user") or "",
            "os_pass": secret.decrypt(pwd) if plain else pwd,
            "enabled": bool(raw.get("enabled")),
            "rack": raw.get("rack") or "A",
            "slot_code": raw.get("slot_code") or "",
            "station": raw.get("station") or "",
            "note": raw.get("note") or "",
        })
    return {
        "exported_at": dut_store._now(),
        "total": len(items),
        "password_format": "plain" if plain else "encrypted",
        "key_fingerprint": secret.key_info().get("fingerprint"),
        "duts": items,
    }


def migrate_if_empty(operator: str = "migrate") -> Dict[str, Any]:
    """启动时的一次性迁移：库里没有档案而 yaml 有，就自动导入一次。

    只在"库为空"时跑，不会覆盖之后在 web 上做的任何修改。
    """
    if dut_store.count_live() > 0:
        return {"migrated": 0, "reason": "库中已有档案，跳过"}
    res = import_from_yaml(operator=operator)
    n = len(res["imported"])
    if n:
        print(f"[profiles] 已从 config/dut_profiles/*.yaml 迁移 {n} 条档案到数据库"
              f"（YAML 之后不再参与运行，仅作备份/导入源）")
    return {"migrated": n, **res}


if __name__ == "__main__":
    import dut_store as _s
    _s.init_dut_db()
    print("profiles:")
    for p in list_profiles():
        print("  ", p)
