#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DEMO-6 演示用例：结果在两次执行之间翻转

用途：演示"失败项重跑"和"两轮对比"——
      第一次跑 FAIL，重跑一次变 PASS，正好展示 统计页的 FAIL→PASS。

实现：用一个计数文件记录被执行的次数，奇数次数 FAIL、偶数次数 PASS。
      计数文件在 data/demo/flaky_count.txt，删掉即可重置。
预期：交替 FAIL / PASS，耗时 < 1s
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from Log.logger import logger
from config.result import Result

STATE = BASE / "data" / "demo" / "flaky_count.txt"


def _next_round() -> int:
    """读取并递增执行次数（容错：文件损坏时当作第一次）。"""
    try:
        n = int(STATE.read_text(encoding="utf-8").strip() or "0")
    except (OSError, ValueError):
        n = 0
    n += 1
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(str(n), encoding="utf-8")
    except OSError:
        pass
    return n


def run_test():
    n = _next_round()
    logger.info(f"【演示】DEMO_FLAKY 第 {n} 次执行")

    if n % 2 == 1:
        msg = f"第 {n} 次执行：模拟 SSD 固件版本不匹配（演示数据，重跑会变 PASS）"
        logger.error(msg)
        return Result.FAIL, msg

    msg = f"第 {n} 次执行：复测通过（演示数据）"
    logger.info(msg)
    return Result.PASS, msg


if __name__ == "__main__":
    print(run_test())
