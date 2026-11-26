#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：BMC版本检查
描述：通过SSH连接BMC，读取版本信息文件，确认版本号有效
指令：cat /etc/bmc-release

【配置说明】
此测试用例的BMC连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_host: BMC设备IP地址（如: 192.168.1.100）
  - ssh_user: SSH用户名（如: root）
  - ssh_pass: SSH密码（建议使用环境变量: ${SSH_PASS}）
"""

import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

VERSION_FILE = "/etc/bmc-release"


def run_test():
    """执行BMC版本检查测试"""
    logger.info("开始执行BMC版本检查测试")
    logger.info(f"检查文件: {VERSION_FILE}")

    try:
        env = get_env_config()
        bmc_host = env_require("ssh_host", "devices.bmc.host")
        bmc_user = env_require("ssh_user", "devices.bmc.user")
        bmc_pass = env.get("ssh_pass", "")

        logger.info(f"连接BMC: {bmc_user}@{bmc_host}")

        ssh = SSHRunner(hostname=bmc_host, username=bmc_user, password=bmc_pass)
        ssh.connect()
        logger.info("BMC SSH连接成功")

        result = ssh.run(f"cat {VERSION_FILE}", timeout=8)
        ssh.close()

        if result.returncode != 0:
            error_msg = f"命令执行失败，返回码: {result.returncode}"
            if result.stderr:
                error_msg += f", 错误信息: {result.stderr}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        output = (result.stdout or "").strip()
        if not output:
            error_msg = f"{VERSION_FILE} 内容为空"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        if not any(char.isdigit() for char in output):
            error_msg = f"{VERSION_FILE} 中未找到版本号: {output}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        success_msg = f"BMC版本检查通过: {output}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"BMC版本检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("BMC版本检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
