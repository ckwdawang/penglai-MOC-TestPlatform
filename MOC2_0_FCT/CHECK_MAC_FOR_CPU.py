#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：MAC地址验证（4-3）
描述：通过SSH连接OS，执行 ifconfig -a 检查 RJ45 MAC 和 4 SFP MAC 地址，
     验证 4-2 的 MAC 更新是否完成。

期望MAC:
  00E0EC888B4E（nic=2 对应网卡）
  00E0EC888B4F（nic=3 对应网卡）

PASS条件: ifconfig 输出中可观察到两个期望MAC
FAIL条件: ifconfig 中缺少任一目标MAC
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_TIMEOUT = 10

EXPECTED_MACS = [
    ("nic=2", "00E0EC888B4E"),
    ("nic=3", "00E0EC888B4F"),
]


def normalize_mac(text):
    """提取MAC地址的十六进制字符并转大写"""
    return "".join(ch for ch in str(text).upper() if ch in "0123456789ABCDEF")


def run_test():
    """执行MAC地址验证测试（ifconfig检查）"""
    logger.info("开始执行MAC地址验证测试 (ifconfig -a)")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")

        logger.info(f"连接OS: {os_user}@{os_host}")
        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # 执行 ifconfig -a
        logger.info("执行: ifconfig -a")
        result = ssh.run("ifconfig -a", timeout=CMD_TIMEOUT)
        ssh.close()

        ifconfig_output = result.stdout or ""
        if not ifconfig_output:
            return Result.FAIL, "ifconfig -a 输出为空"

        logger.info(f"ifconfig 输出长度: {len(ifconfig_output)} 字符")

        # 检查每个期望MAC是否出现在ifconfig输出中
        normalized_ifconfig = normalize_mac(ifconfig_output)
        missing = []

        for label, mac in EXPECTED_MACS:
            normalized_expected = normalize_mac(mac)
            if normalized_expected in normalized_ifconfig:
                logger.info(f"[{label}] MAC {mac} → 在ifconfig中找到 ✓")
            else:
                logger.error(f"[{label}] MAC {mac} → ifconfig中未找到 ✗")
                missing.append((label, mac))

        if missing:
            missing_str = ", ".join(f"{label}={mac}" for label, mac in missing)
            msg = f"ifconfig缺少MAC: {missing_str}"
            logger.error(msg)
            return Result.FAIL, msg

        msg = f"MAC地址验证通过: ifconfig中所有目标MAC均存在"
        logger.info(msg)
        return Result.PASS, msg

    except Exception as e:
        error_msg = f"MAC地址验证测试异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("MAC地址验证测试 (4-3)")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
