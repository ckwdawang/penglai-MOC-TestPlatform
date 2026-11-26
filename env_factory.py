#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
按任务生成临时 env 配置文件

背景：现有用例不接收参数，一律通过 config.settings.get_env_config() 读扁平化配置，
      而 ENV_CONFIG 在 import 期由 MOC_ENV_FILE（或 suite 的 env 字段）决定。
      因此要让 POST 里的 dut_ip 生效，唯一不改动现有脚本的办法是：
      为每个任务生成一份临时 env yaml，交给子进程通过 MOC_ENV_FILE 加载。

做法：以 config/env/<base_env>.yaml 为底（只读，不修改原文件），
      覆盖 devices.os.host = dut_ip、devices.bmc.host = params.bmc_ip（缺省同 dut_ip），
      再把 params 的其余键合并进去，输出到 data/api_env/<task_id>.yaml。

安全：临时文件含凭据，权限设为 0o600，任务结束后立即删除。
"""

import os
import contextlib
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

BASE_DIR = Path(__file__).resolve().parent
ENV_DIR = BASE_DIR / "config" / "env"


def _tmp_dir() -> Path:
    raw = (os.environ.get("API_ENV_DIR") or "").strip() or "./data/api_env"
    p = Path(raw)
    if not p.is_absolute():
        p = BASE_DIR / p
    return p


def _deep_merge(dst: Dict[str, Any], src: Dict[str, Any]) -> None:
    """递归合并，src 覆盖 dst 同名键。"""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = v


#: params 中可直接映射到 devices.os 的便捷键
_OS_KEYS = {"os_user": "user", "os_pass": "pass", "os_port": "port"}


def build_env_file(task_id: str, dut_ip: str, base_env: str = "dev",
                   params: Optional[Dict[str, Any]] = None) -> Path:
    """生成该任务专属的 env yaml，返回路径。

    params 支持：
      - bmc_ip            : BMC 地址（缺省与 dut_ip 相同）
      - os_user / os_pass : 覆盖 OS 账号
      - devices / baseline / global_tools : 深合并
      - 其余任意键        : 平铺到顶层（settings 会把顶层键原样保留，用例可 env.get 到）
    """
    params = dict(params or {})
    base_path = ENV_DIR / f"{base_env}.yaml"
    if not base_path.exists():
        raise FileNotFoundError(f"基础 env 配置不存在: {base_path}")

    with open(base_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    if not isinstance(cfg, dict):
        raise ValueError(f"env 配置格式非法: {base_path}")

    devices = cfg.setdefault("devices", {})
    os_sec = devices.setdefault("os", {})
    os_sec["host"] = dut_ip

    bmc_ip = params.pop("bmc_ip", None)
    # 只在原本就有 bmc 段、或显式给了 bmc_ip 时才动 bmc，避免给 J43 造出假的独立 BMC
    if "bmc" in devices or bmc_ip:
        bmc_sec = devices.setdefault("bmc", {}) or {}
        devices["bmc"] = bmc_sec
        bmc_sec["host"] = bmc_ip or dut_ip
        # BMC 与 OS 同机时，若未单独给账号，沿用 OS 账号
        if bmc_ip and bmc_ip != dut_ip and not bmc_sec.get("user"):
            bmc_sec["user"] = os_sec.get("user")
            bmc_sec["pass"] = os_sec.get("pass")

    for src_key, dst_key in _OS_KEYS.items():
        if src_key in params:
            os_sec[dst_key] = params.pop(src_key)

    for section in ("devices", "baseline", "global_tools"):
        if isinstance(params.get(section), dict):
            _deep_merge(cfg.setdefault(section, {}), params.pop(section))

    # 剩余键平铺到顶层，settings 加载后仍可通过 env.get(key) 取到
    cfg.update(params)

    out_dir = _tmp_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{task_id}.yaml"
    tmp_path = out_path.with_suffix(".yaml.part")
    with open(tmp_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    os.replace(tmp_path, out_path)

    with contextlib.suppress(OSError):
        os.chmod(out_path, 0o600)   # 含凭据，仅本用户可读
    return out_path


def cleanup_env_file(path: Optional[Path]) -> None:
    """删除临时 env 文件（容错，不影响任务结果）。"""
    if not path:
        return
    with contextlib.suppress(OSError):
        Path(path).unlink()


def cleanup_all_env_files() -> int:
    """清空临时 env 目录。仅在"确认没有 run 在跑"时调用（服务启动恢复阶段）。"""
    removed = 0
    d = _tmp_dir()
    if not d.exists():
        return 0
    for p in d.glob("*.yaml"):
        with contextlib.suppress(OSError):
            p.unlink()
            removed += 1
    return removed


if __name__ == "__main__":
    p = build_env_file("demo_task", "192.168.1.110", "dev", {"bmc_ip": "192.168.1.12"})
    print("生成:", p)
    print(p.read_text(encoding="utf-8")[:400])
    cleanup_env_file(p)
    print("已清理")
