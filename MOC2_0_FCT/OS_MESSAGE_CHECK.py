#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：OS messages 黑名单检查（OS_MESSAGE_CHECK）
描述：通过SSH连接OS，cat /var/log/messages 读取系统日志，基于黑名单检查
     （计划表: check message black list，有黑名单字符就 fail）
指令：cat /var/log/messages

PASS条件: 输出中无黑名单字符（默认 error/failed/critical/panic 等，
          可于 config/env/dev.yaml 的 blacklist_words 配置）
FAIL条件: 命令执行失败、输出为空、命中黑名单
超时:     6 秒（可用 os_cmd_timeout 覆盖）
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
from tool.blacklist_check import MESSAGE_BLACKLIST, merge_list, check_blacklist
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

CMD = "tail -500 /var/log/messages"

# 内核正常日志白名单（包含这些关键词的行视为正常，跳过黑名单检查）
OS_MSG_WHITELIST = [
    "unchecked MSR access error",
    "cpu bug",
    "firmware bug",
    "bios _osi",
    "mds cpu bug",
    "taa cpu bug",
    "check_bugs",
]


def run_test():
    """执行 OS messages 黑名单检查"""
    logger.info("开始执行 OS messages 黑名单检查")
    logger.info(f"待执行指令: {CMD}")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 10))
        blacklist = merge_list(env.get("message_blacklist"), MESSAGE_BLACKLIST)

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        result = ssh.run(CMD, timeout=cmd_timeout)
        ssh.close()

        stdout = (result.stdout or "").replace("\r", "")
        if result.returncode != 0 or not stdout.strip():
            error_msg = f"命令执行失败 (returncode={result.returncode}): {result.stderr or '无输出'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        hits, _ = check_blacklist(stdout, blacklist, OS_MSG_WHITELIST)
        if hits:
            fail_msg = f"messages 命中黑名单({blacklist}): " + " | ".join(hits[:5])
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"OS messages 黑名单检查通过: 无黑名单字符 (共 {len(stdout.splitlines())} 行)"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"OS messages 黑名单检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("OS messages 黑名单检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)