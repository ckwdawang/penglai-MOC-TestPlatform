#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DEMO-2 演示用例：判定失败

用途：演示 FAIL 路径，以及"失败原因带具体数值"的日志样式，
      便于演示报告里的红色 FAIL 行和统计页的失败率。
预期：FAIL，耗时 < 1s
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Log.logger import logger
from config.result import Result

#: 演示用的阈值与实测值（写死，保证每次演示结果稳定可预期）
LIMIT_HOURS = 1000
MOCK_ACTUAL_HOURS = 1025


def run_test():
    logger.info("【演示】DEMO_FAIL 开始执行")
    time.sleep(0.5)

    logger.info(f"读取 SSD 通电时长（模拟）：{MOCK_ACTUAL_HOURS} 小时，阈值 {LIMIT_HOURS} 小时")

    if MOCK_ACTUAL_HOURS > LIMIT_HOURS:
        msg = (f"SSD Power_On_Hours 检查未通过: /dev/sda: "
               f"POH={MOCK_ACTUAL_HOURS} > {LIMIT_HOURS}（演示数据）")
        logger.error(msg)
        return Result.FAIL, msg

    return Result.PASS, "SSD 通电时长正常（演示数据）"


if __name__ == "__main__":
    print(run_test())
