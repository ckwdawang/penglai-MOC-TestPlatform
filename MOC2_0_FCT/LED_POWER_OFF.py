#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：红色LED 关闭（RED_LED_POWER_OFF）
描述：通过SSH连接OS，执行 ipmitool raw 命令设置红色LED为关闭状态，
     设置成功由命令返回码与报错信息判定，关闭效果由操作员目检（iPROPMT 环节，参照SOP）
指令：ipmitool raw 0x3e 0x01 0x00 0x4c 0xa5 0x01 0x01 0x01 0x01 0 0 0 0 0 0 0

PASS条件: 命令返回码 0 且 stderr 无报错信息
FAIL条件: 返回码非 0 或 stderr 含报错信息（如 Unable to send RAW command / 权限不足等）
超时:     10 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_cmd_timeout: 单条命令超时秒数（默认: 10）
"""

import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

LED_OFF_CMD = "ipmitool raw 0x3e 0x01 0x00 0x4c 0xa5 0x01 0x01 0x01 0x01 0 0 0 0 0 0 0"


def run_test():
    """执行红色LED关闭设置测试"""
    logger.info("开始执行红色LED关闭设置测试")
    logger.info(f"待执行指令: {LED_OFF_CMD}")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 10))

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        result = ssh.run(LED_OFF_CMD, timeout=cmd_timeout)
        ssh.close()

        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()

        if result.returncode != 0 or stderr:
            fail_msg = f"红色LED关闭设置失败 (returncode={result.returncode})"
            if stdout:
                fail_msg += f", stdout: {stdout}"
            if stderr:
                fail_msg += f", stderr: {stderr}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"红色LED关闭设置成功 (returncode=0，无报错)"
        if stdout:
            success_msg += f", 输出: {stdout}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"红色LED关闭设置异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("红色LED关闭设置测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)