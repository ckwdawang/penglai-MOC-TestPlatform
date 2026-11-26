#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DEMO-7 演示用例：中文与终端控制字符

用途：专门演示**日志展示**这件事 ——
      中文、ANSI 颜色码、CRLF 混排，都能在 web 日志窗口里正常显示
      （平台在展示层做了编码判定 + ANSI 剥离，原始日志文件保持不动）。
预期：PASS，耗时 < 1s
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Log.logger import logger
from config.result import Result


def run_test():
    logger.info("【演示】DEMO_CHINESE 开始：验证中文、颜色码、控制字符的展示")

    # 1. 纯中文
    logger.info("第一行：纯中文输出，含标点符号——逗号、句号、顿号、括号（全角）。")

    # 2. 带 ANSI 颜色（真实用例里 TestRunner 和 DUT 工具都会这么输出）
    logger.info("\033[96m第二行：这行带 ANSI 青色控制符，网页上应当只看到文字，不该出现 [96m\033[0m")
    logger.info("\033[1;32;40mPpuStressTest PASS\033[0m  ← 这行模仿 DUT 命令的原始彩色输出")

    # 3. 模拟带 CR 的进度输出（有些工具用 \r 原地刷新）
    for pct in (25, 50, 75, 100):
        sys.stdout.write(f"\r采集进度 {pct}%")
        sys.stdout.flush()
        time.sleep(0.15)
    sys.stdout.write("\n")

    # 4. 中英混排 + 路径
    logger.info(r"第四行：中英混排 C:\蓬莱测试平台\logs\demo，以及型号 MOC2.0 / J44。")

    time.sleep(0.3)
    logger.info("【演示】DEMO_CHINESE 结束：以上内容在网页日志窗口中应全部正常显示")
    return Result.PASS, "中文与 ANSI 控制符展示检查通过（演示数据）"


if __name__ == "__main__":
    print(run_test())
