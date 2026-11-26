#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：OS SEL 黑名单检查（OS_SEL_INFO_CHECK）
描述：通过SSH连接OS，ipmitool sel elist 读取 SEL 事件，基于黑名单检查
      （计划表: expect no Error，忽略白名单 SEL EVENT；有黑名单字符就 fail）
指令：ipmitool sel elist

PASS条件: SEL 中除白名单事件（默认 BMC_Boot_Up/Timestamp Clock Sync/ACPI Power State/
          BIOS_Boot_Up/Drive Present/Button_Pressed 等，可于 dev.yaml 的 sel_whitelist 配置）外，
          无黑名单字符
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
  - blacklist_words: 黑名单词表（逗号分隔，留空用默认）
  - sel_whitelist: SEL 白名单事件词表（逗号分隔，留空用默认）
  - os_cmd_timeout: 单条命令超时秒数（默认: 10）
"""

import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from tool.blacklist_check import SEL_BLACKLIST, SEL_WHITELIST, merge_list, check_blacklist
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

CMD = "ipmitool sel elist"


def run_test():
    """执行 OS SEL 黑名单检查"""
    logger.info("开始执行 OS SEL 黑名单检查")
    logger.info(f"待执行指令: {CMD}")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 10))
        blacklist = merge_list(env.get("sel_blacklist"), SEL_BLACKLIST)
        whitelist = merge_list(env.get("sel_whitelist"), SEL_WHITELIST)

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

        hits, ignored = check_blacklist(stdout, blacklist, whitelist)
        if hits:
            fail_msg = f"SEL 命中黑名单({blacklist}): " + " | ".join(hits[:5])
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = (f"OS SEL 黑名单检查通过: 无黑名单字符 "
                       f"(SEL {sum(1 for l in stdout.splitlines() if l.strip())} 行, 白名单忽略 {ignored} 行)")
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"OS SEL 黑名单检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("OS SEL 黑名单检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
