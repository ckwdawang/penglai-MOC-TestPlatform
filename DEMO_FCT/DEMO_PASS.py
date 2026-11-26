#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DEMO-1 演示用例：立即通过

用途：演示最基本的 PASS 路径，以及中文日志输出。
预期：PASS，耗时 < 1s
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Log.logger import logger
from config.result import Result


def run_test():
    logger.info("【演示】DEMO_PASS 开始执行")
    time.sleep(0.5)

    detail = "模拟检查项：电压轨 12V / 3.3V 均在容差范围内（演示数据，非真实采集）"
    logger.info(detail)

    time.sleep(0.3)
    logger.info("【演示】DEMO_PASS 执行完成，判定通过")
    return Result.PASS, detail


if __name__ == "__main__":
    print(run_test())
