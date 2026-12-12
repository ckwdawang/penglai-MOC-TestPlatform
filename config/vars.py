#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用例侧变量读取（P3）

用例不直接读 yaml，也不自己连设备拿 SN——统一从这里取：
    from config.vars import var, all_variables
    sn = var("board_sn")            # 缺失直接抛错，不返回 None 埋雷

数据来源：环境变量 `MOC_VARS_FILE` 指向的 JSON（由 `extract_runner.py` 在
全量前置阶段生成）。没设置时返回空字典，用例应据此走 SKIP 而不是假装有值。

为什么不在 import 期读：
  一轮测试可能跨多个机台，变量文件随 run 变化。import 期缓存会拿到上一轮的值，
  这种 bug 极难查（和 settings.py 当年 ENV_CONFIG 踩过的坑同一类）。
  这里按 文件路径 + mtime 做缓存，文件一变就重读。
"""

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional

ENV_NAME = "MOC_VARS_FILE"

_lock = threading.Lock()
_cached: Optional[Dict[str, Any]] = None
_cached_key: tuple = ()


class VarMissing(KeyError):
    """用例要求的变量不存在。"""

    def __str__(self) -> str:
        return self.args[0] if self.args else "变量缺失"


def _path() -> Optional[Path]:
    raw = (os.environ.get(ENV_NAME) or "").strip()
    return Path(raw) if raw else None


def load(force: bool = False) -> Dict[str, Any]:
    """读取变量文件（带 mtime 缓存）。文件不存在或解析失败返回空字典。"""
    global _cached, _cached_key
    p = _path()
    if p is None or not p.exists():
        return {}
    try:
        key = (str(p), p.stat().st_mtime_ns)
    except OSError:
        return {}
    if not force and _cached is not None and key == _cached_key:
        return _cached
    with _lock:
        if not force and _cached is not None and key == _cached_key:
            return _cached
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
        var_block = data.get("variables") if isinstance(data, dict) else None
        if not isinstance(var_block, dict):
            return {}
        _cached, _cached_key = var_block, key
        return _cached


def all_variables() -> Dict[str, Any]:
    return dict(load())


def has(name: str) -> bool:
    return name in load()


def var(name: str, default: Any = None, required: bool = False) -> Any:
    """取单个变量。

    required=True 时缺失直接抛 VarMissing；否则返回 default。
    生产用例建议 required（缺变量就该红，不该静默用默认值跑出假 PASS）。
    """
    data = load()
    if name in data:
        return data[name]
    if required:
        raise VarMissing(
            f"变量 {name!r} 不存在（{ENV_NAME}={_path() or '未设置'}）。"
            f"现有变量: {', '.join(sorted(data)) or '无'}")
    return default


def describe() -> str:
    """一行摘要，便于用例日志里交代"这轮用的是哪套变量"。"""
    p = _path()
    if p is None:
        return "未设置 MOC_VARS_FILE"
    data = load()
    return f"{p}（{len(data)} 个变量）"


def reset_cache() -> None:
    """测试用：清缓存。"""
    global _cached, _cached_key
    with _lock:
        _cached, _cached_key = None, ()
