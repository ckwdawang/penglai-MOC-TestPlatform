#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DEMO-10 变量系统演示

用途：验证 P3 的变量链路——`extract_runner.py` 生成的变量文件能被用例读到，
且嵌套引用 `${demo_sn}-${demo_limit}` 已由变量系统算好。

预期：
  - 设置了 MOC_VARS_FILE 且变量齐全 → PASS
  - 没设置（老演示流程）      → SKIP，不影响其它演示项
  - 变量缺失或组合不对        → FAIL

用法（不带硬件）：
  py -3.9 extract_runner.py run --station config/stations/st-demo.yaml \\
      --out data/vars/demo.json
  set MOC_VARS_FILE=data\\vars\\demo.json && py -3.9 run_test.py --mode fct --suite demo
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Log.logger import logger
from config.result import Result
from config.vars import all_variables, describe


def run_test():
    logger.info("【演示】DEMO_VARS 开始执行")

    meta = describe()
    logger.info(f"变量来源: {meta}")
    data = all_variables()

    if not data:
        detail = "未设置 MOC_VARS_FILE，跳过变量校验（不影响其它演示项）"
        logger.info(detail)
        return Result.SKIP, detail

    need = ("demo_sn", "demo_limit", "demo_combo")
    missing = [k for k in need if k not in data]
    if missing:
        detail = f"变量缺失: {', '.join(missing)}；现有 {', '.join(sorted(data))}"
        logger.error(detail)
        return Result.FAIL, detail

    expect = f"{data['demo_sn']}-{data['demo_limit']}"
    logger.info(f"期望 demo_combo = {expect}")
    logger.info(f"实际 demo_combo = {data['demo_combo']}")
    if str(data["demo_combo"]) != expect:
        detail = f"嵌套引用错误: 期望 {expect}，实际 {data['demo_combo']}"
        logger.error(detail)
        return Result.FAIL, detail

    detail = f"变量链路正常（{len(data)} 个变量，demo_combo={expect}）"
    logger.info(f"【演示】{detail}")
    return Result.PASS, detail
