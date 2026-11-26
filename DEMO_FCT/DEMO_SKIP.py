#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DEMO-3 演示用例：跳过

用途：演示 SKIP 语义 —— "这项对当前配置不适用"，不能算 PASS 也不能算 FAIL。
      平台上 SKIP 是独立结果，不并入通过率。
预期：SKIP，耗时 < 1s
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Log.logger import logger
from config.result import Result


def run_test():
    logger.info("【演示】DEMO_SKIP 开始执行")
    time.sleep(0.4)

    msg = "当前演示配置无独立 BMC 通道，跳过带外检查（演示数据）"
    logger.warning(msg)
    return Result.SKIP, msg


if __name__ == "__main__":
    print(run_test())
