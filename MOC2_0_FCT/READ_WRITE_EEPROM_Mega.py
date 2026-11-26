#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：FRU 信息读写功能检查（READ_WRITE_EEPROM_Mega）
描述：通过SSH连接OS，执行 ipmitool raw 读取 Mega 卡 FRU（EEPROM）信息，
     检查 FRU 信息读写功能（计划表: 检查fru信息读写功能，有返回值就判定PASS）
指令：ipmitool raw 6 0x52 0x9 0xa6 2 0 0

PASS条件: 命令返回码 0 且 stdout 有返回值（非空）
FAIL条件: 命令执行失败（返回码非 0 / 报错）、无返回值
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

CMD = "ipmitool raw 6 0x52 0x9 0xa6 2 0 0"


def run_test():
    """执行 FRU 信息读写功能检查"""
    logger.info("开始执行 FRU 信息读写功能检查")
    logger.info(f"待执行指令: {CMD}")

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

        result = ssh.run(CMD, timeout=cmd_timeout)
        ssh.close()

        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()

        if result.returncode != 0:
            fail_msg = f"命令执行失败 (returncode={result.returncode})"
            if stdout:
                fail_msg += f", stdout: {stdout}"
            if stderr:
                fail_msg += f", stderr: {stderr}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        if not stdout:
            error_msg = f"命令无返回值: {stderr or 'stdout 为空'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        success_msg = f"FRU 信息读写功能检查通过: 有返回值 {stdout}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"FRU 信息读写功能检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("FRU 信息读写功能检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)