#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DEMO-8 演示用例：并行组 A

用途：与 DEMO_PARALLEL_B 配对，在 testplan 里同时标 parallel: true，
      演示平台的并行执行（两项同时起跑，总耗时接近单项而不是相加）。
预期：PASS，耗时约 4s
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Log.logger import logger
from config.result import Result

SECONDS = 4


def run_test():
    logger.info(f"【演示】DEMO_PARALLEL_A 开始（并行组 A，预计 {SECONDS}s）")
    for i in range(SECONDS):
        time.sleep(1)
        logger.info(f"【演示】并行组 A 运行中 {i + 1}/{SECONDS}s")
    logger.info("【演示】DEMO_PARALLEL_A 完成")
    return Result.PASS, "并行组 A 完成（演示数据）"


if __name__ == "__main__":
    print(run_test())
