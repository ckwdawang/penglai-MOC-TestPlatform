#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DEMO-4 演示用例：未捕获异常

用途：演示"用例自己崩了"时平台如何兜底 —— 记 ERROR 而不是崩溃整轮，
      并把异常摘要写进日志与报告。
预期：ERROR，耗时 < 1s

注意：这里**故意不 try/except**，让异常冒到平台。正式用例不要学这个写法。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Log.logger import logger


def run_test():
    logger.info("【演示】DEMO_ERROR 开始执行，接下来会故意抛一个异常")
    result = 1 / 0  # noqa: F841  —— 故意的
    return "PASS", f"不会走到这里: {result}"


if __name__ == "__main__":
    print(run_test())
