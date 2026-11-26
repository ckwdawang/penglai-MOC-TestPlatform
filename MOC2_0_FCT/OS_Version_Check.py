#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：OS系统版本检查
描述：通过SSH连接OS，读取系统发行版信息，与预期版本比对
指令：cat /etc/os-release

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - remote_os: 期望的OS发行版名称（如: Ubuntu / CentOS-7），未配置时仅检查输出有效性
"""

import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

OS_RELEASE_FILE = "/etc/os-release"


def run_test():
    """执行OS系统版本检查测试"""
    logger.info("开始执行OS系统版本检查测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        expected_os = env.get("remote_os", None)

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        result = ssh.run(f"cat {OS_RELEASE_FILE}", timeout=8)
        ssh.close()

        if result.returncode != 0:
            error_msg = f"命令执行失败，返回码: {result.returncode}"
            if result.stderr:
                error_msg += f", 错误信息: {result.stderr}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        output = (result.stdout or "").strip()
        if not output:
            error_msg = f"{OS_RELEASE_FILE} 内容为空"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        if expected_os and expected_os not in output:
            error_msg = f"OS发行版不匹配: 期望包含 {expected_os}, 实际内容: {output}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        name_match = [line for line in output.splitlines() if line.startswith("NAME=")]
        success_msg = f"OS版本检查通过: {name_match[0] if name_match else output.splitlines()[0]}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"OS系统版本检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("OS系统版本检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
