#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DEMO-5 演示用例：慢速分步执行

用途：演示**实时日志**与进度 —— 每 2 秒打一行，共 12 秒，
      便于在 web 上展示 SSE 日志滚动、以及"跑到一半停掉"的中止能力。
预期：PASS，耗时约 12s（testplan 里 timeout 要 >= 16）
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Log.logger import logger
from config.result import Result

STEPS = 6
INTERVAL = 2.0


def run_test():
    logger.info(f"【演示】DEMO_SLOW 开始：共 {STEPS} 步，每步 {INTERVAL:.0f} 秒")

    for i in range(1, STEPS + 1):
        time.sleep(INTERVAL)
        logger.info(f"【演示】进度 {i}/{STEPS} —— 模拟采集第 {i} 组寄存器，结果正常（演示数据）")

    logger.info("【演示】DEMO_SLOW 全部步骤完成")
    return Result.PASS, f"{STEPS} 个步骤全部完成（演示数据）"


if __name__ == "__main__":
    print(run_test())
