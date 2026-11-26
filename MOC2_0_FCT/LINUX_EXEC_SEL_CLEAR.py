#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：清除 SEL 日志（LINUX_EXEC_SEL_CLEAR）
描述：通过SSH连接OS，执行 ipmitool sel clear 清除 SEL 事件日志
      （计划表: Clearing SEL EVENT，清除 sel 日志；
       备注: 由于 BMC 的 log 机制，清除后 Entries 可能仍为 1（Log area reset/cleared），
       其他事件均已清空，属正常现象）
指令：ipmitool sel clear
    ipmitool sel info
    ipmitool sel list

PASS条件: 命令返回码 0 且无报错（出现 "Clearing SEL" 输出）
FAIL条件: 命令执行失败（返回码非 0 / stderr 有报错）
超时:     12 秒（可用 os_cmd_timeout 覆盖）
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

CMD = "ipmitool sel clear"



def run_test():
    """执行清除 SEL 日志"""
    logger.info("开始执行清除 SEL 日志")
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
        if result.returncode != 0 or stderr:
            fail_msg = f"ipmitool sel clear 执行失败 (returncode={result.returncode})"
            if stdout:
                fail_msg += f", stdout: {stdout}"
            if stderr:
                fail_msg += f", stderr: {stderr}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = "SEL 日志已清除 (备注: 因 BMC log 机制，Entries 可能仍为 1，属正常)"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"清除 SEL 日志异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("清除 SEL 日志")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)