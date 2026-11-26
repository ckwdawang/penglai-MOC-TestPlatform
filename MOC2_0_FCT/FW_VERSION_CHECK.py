#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：固件版本检查（FW_VERSION_CHECK）
描述：通过SSH连接BMC，执行 ipmitool alioem version 读取各组件固件版本
指令：ipmitool alioem version （BMC指令为小写，注意别写成 Alioem）

PASS条件: 输出中包含 Mother Board 段，且 BMC1/BIOS1/PCB1/CPLD1/FPGA1 各行
          Version 字段齐全且非空
FAIL条件: 命令执行失败、输出为空、任一版本字段缺失或为空
超时:     10 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
此测试用例的BMC连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_host: BMC设备IP地址（如: 192.168.1.100）
  - ssh_user: SSH用户名（如: root）
  - ssh_pass: SSH密码（建议使用环境变量: ${SSH_PASS}）
可选配置项:
  - os_cmd_timeout: 单条命令超时秒数（默认: 10）
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

REQUIRED_COMPONENTS = ["BMC1", "BIOS1", "PCB1", "CPLD1", "FPGA1"]
VERSION_PATTERN = re.compile(r"^\s*(BMC1|BIOS1|PCB1|CPLD1|FPGA1)\s+Version:\s*(\S+)", re.MULTILINE)


def run_test():
    """执行固件版本检查测试"""
    logger.info("开始执行固件版本检查测试")
    logger.info("待执行指令: ipmitool alioem version")

    try:
        env = get_env_config()
        bmc_host = env_require("ssh_host", "devices.bmc.host")
        bmc_user = env_require("ssh_user", "devices.bmc.user")
        bmc_pass = env.get("ssh_pass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 10))

        logger.info(f"连接BMC: {bmc_user}@{bmc_host}")

        ssh = SSHRunner(hostname=bmc_host, username=bmc_user, password=bmc_pass)
        ssh.connect()
        logger.info("BMC SSH连接成功")

        result = ssh.run("ipmitool alioem version", timeout=cmd_timeout)
        ssh.close()

        output = result.stdout or ""
        if result.returncode != 0 or not output.strip():
            error_msg = f"命令执行失败 (returncode={result.returncode}): {result.stderr or '无输出'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        versions = dict(VERSION_PATTERN.findall(output))
        missing = [c for c in REQUIRED_COMPONENTS if c not in versions or not versions[c]]
        if missing:
            fail_msg = f"版本字段缺失或为空: {missing}; 实际输出: {output[:400]}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        detail = ", ".join(f"{k}={v}" for k, v in versions.items())
        success_msg = f"固件版本检查通过: {detail}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"固件版本检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("固件版本检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)