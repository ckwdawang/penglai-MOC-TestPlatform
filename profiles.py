#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DUT profile 读取层

设计意图：
  不让 web 直接编辑 config/env/*.yaml（含明文密码）或 dut_pool.yaml（scheduler 的输入），
  而是引入一层"待测机配置"：config/dut_profiles/<dut_id>.yaml。
  profile 只描述"这台机器是谁、用哪个 suite、IP 是多少"，账号密码默认沿用基础 env；
  需要单独指定时再填 os_user / os_pass。

  P0 阶段本模块**只读**（web 上只能选，不能改）；P1 再加白名单表单写入。

profile 字段：
  name      展示名
  env       基础 env（dev= MOC2.0 / j43= MOC1.5），必填
  os_ip     DUT 的 OS 地址，必填（也是 DUT 独占锁的键）
  bmc_ip    BMC 地址，可空（MOC1.5 无独立 BMC）
  suite     默认 suite（v1.5 / v2.0）
  os_user   可选，空=沿用 env
  os_pass   可选，空=沿用 env
  enabled   是否在 web 上可选
  note      备注
"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / "config" / "dut_profiles"

_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9\-.]{0,253})$")

#: dut_id（profile 文件名）允许中文，如 "工位-001"。
#: \w 在 Python3 默认 re.UNICODE 下包含汉字；显式排除路径分隔符与 ".."，
#: 防止通过 dut_id 做目录穿越。
_DUT_ID_RE = re.compile(r"^[\w\-.]{1,64}$", re.UNICODE)


class ProfileError(ValueError):
    """profile 不存在 / 字段非法。"""


def _profile_path(dut_id: str) -> Path:
    if (not dut_id or not _DUT_ID_RE.match(dut_id)
            or dut_id in (".", "..")):
        raise ProfileError(f"dut_id 非法: {dut_id!r}")
    path = PROFILE_DIR / f"{dut_id}.yaml"
    # 二次确认解析后仍落在 profile 目录内（防穿越）
    if path.resolve().parent != PROFILE_DIR.resolve():
        raise ProfileError(f"dut_id 非法: {dut_id!r}")
    return path


def _load_raw(dut_id: str) -> Dict[str, Any]:
    path = _profile_path(dut_id)
    if not path.exists():
        raise ProfileError(f"DUT profile 不存在: {dut_id}")
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ProfileError(f"DUT profile 格式非法: {path.name}")
    data.setdefault("dut_id", dut_id)
    return data


def _public_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    """对外结构：绝不返回密码明文，只给"是否已单独配置"的布尔。

    slot 是老化架上的物理位置序号（可选）。填了就按它排，不填按文件名排 ——
    现场按"第几排第几个"认位置，位置顺序必须稳定，不能靠文件名碰运气。
    """
    slot = raw.get("slot")
    try:
        slot = int(slot) if slot is not None and str(slot).strip() != "" else None
    except (TypeError, ValueError):
        slot = None
    return {
        "dut_id": raw.get("dut_id"),
        "name": raw.get("name") or raw.get("dut_id"),
        "env": raw.get("env") or "",
        "suite": raw.get("suite") or "",
        "os_ip": raw.get("os_ip") or "",
        "bmc_ip": raw.get("bmc_ip") or "",
        "enabled": bool(raw.get("enabled", True)),
        "slot": slot,
        "note": raw.get("note") or "",
        "has_own_credential": bool((raw.get("os_user") or "").strip()),
    }


def list_profiles(include_disabled: bool = True) -> List[Dict[str, Any]]:
    """列出全部 profile。

    直接读文件、不经 dut_id 校验：这样即使某个文件命名不规范或内容损坏，
    也只是"这一条跳过并打印原因"，而不是整个列表为空 —— 之前用
    `_load_raw(f.stem)` + 裸 except 静默跳过，导致改了中文文件名后
    web 上 DUT 列表直接空掉且毫无提示。
    """
    out: List[Dict[str, Any]] = []
    if not PROFILE_DIR.exists():
        return out
    for f in sorted(PROFILE_DIR.glob("*.yaml")):
        try:
            with open(f, "r", encoding="utf-8") as fh:
                raw = yaml.safe_load(fh) or {}
            if not isinstance(raw, dict):
                raise ValueError("内容不是 YAML 字典")
            raw.setdefault("dut_id", f.stem)
        except Exception as exc:
            print(f"[profiles] 跳过无法解析的 profile {f.name}: "
                  f"{type(exc).__name__}: {exc}")
            continue
        if not include_disabled and not raw.get("enabled", True):
            continue
        out.append(_public_view(raw))
    # 位置顺序 = 老化架槽位顺序：显式写了 slot 的按 slot 升序在前，
    # 没写的按文件名排在后面，保证看板上的 R/S 编号每次打开都一样
    out.sort(key=lambda p: (0 if p.get("slot") else 1, p.get("slot") or 0,
                            str(p.get("dut_id") or "")))
    return out


def get_profile(dut_id: str) -> Dict[str, Any]:
    """内部使用：返回原始字段（含账号密码），**不得直接返回给前端**。

    这里只做"文件能读、结构是 dict"的最低校验；能否真正运行由 validate_for_run()
    判断 —— 这样禁用的机位也能被列出（前端要看得到它为什么不可选）。
    """
    return _load_raw(dut_id)


def validate_for_run(dut_id: str, raw: Dict[str, Any]) -> str:
    """校验该 profile 是否可以真正发起测试，返回 os_ip。不合格抛 ProfileError。

    把"禁用 / 没填 IP"这类问题在这一层拦住，避免用错误 IP 跑出假结果。
    """
    if not raw.get("enabled", True):
        note = (raw.get("note") or "").strip()
        raise ProfileError(f"{dut_id} 已禁用（profile 里 enabled: false）"
                           + (f"：{note}" if note else ""))
    os_ip = (raw.get("os_ip") or "").strip()
    if not os_ip:
        raise ProfileError(f"{dut_id} 未配置 os_ip，无法运行（机位可能离线，请填实 IP 后再启用）")
    if not _HOST_RE.match(os_ip):
        raise ProfileError(f"{dut_id}: os_ip 格式非法: {os_ip}")
    if not (raw.get("env") or "").strip():
        raise ProfileError(f"{dut_id}: 缺少 env 字段")
    return os_ip


def public_profile(dut_id: str) -> Dict[str, Any]:
    return _public_view(get_profile(dut_id))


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


if __name__ == "__main__":
    print("profiles:")
    for p in list_profiles():
        print("  ", p)
