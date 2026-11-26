#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：BMC Customoem SEL 黑名单检查（BMC_Customoem_sel_CHECK）
描述：通过SSH连接BMC读取自定义 SEL 事件，基于黑名单检查
     （计划表备注: 文档所给的 ipmitool Customoem sel 命令无法使用，
      已修改为 ipmitool alioem sel，有返回数据，还需验证是否正确）
指令：ipmitool alioem sel

PASS条件: 输出中无黑名单字符（默认 error/failed/critical/panic 等，
          可于 config/env/dev.yaml 的 blacklist_words 配置）
FAIL条件: 命令执行失败、输出为空、命中黑名单
超时:     12 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
此测试用例的BMC连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_host: BMC设备IP地址（如: 192.168.1.12）
  - ssh_user: SSH用户名（如: root）
  - ssh_pass: SSH密码（建议使用环境变量: ${SSH_PASS}）
可选配置项:
  - os_cmd_timeout: 单条命令超时秒数（默认: 10）
"""

import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from tool.blacklist_check import ALIOEM_SEL_BLACKLIST, merge_list, check_blacklist
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

CMD = "ipmitool alioem sel"


def run_test():
    """执行 BMC Customoem SEL 黑名单检查"""
    logger.info("开始执行 BMC Customoem SEL 黑名单检查")
    logger.info(f"待执行指令: {CMD} (Customoem 不可用，按备注改用 alioem)")

    try:
        env = get_env_config()
        bmc_host = env_require("ssh_host", "devices.bmc.host")
        bmc_user = env_require("ssh_user", "devices.bmc.user")
        bmc_pass = env.get("ssh_pass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 10))
        blacklist = merge_list(env.get("alioem_sel_blacklist"), ALIOEM_SEL_BLACKLIST)

        logger.info(f"连接BMC: {bmc_user}@{bmc_host}")

        ssh = SSHRunner(hostname=bmc_host, username=bmc_user, password=bmc_pass)
        ssh.connect()
        logger.info("BMC SSH连接成功")

        result = ssh.run(CMD, timeout=cmd_timeout)
        ssh.close()

        stdout = (result.stdout or "").replace("\r", "")
        if result.returncode != 0 or not stdout.strip():
            error_msg = f"命令执行失败 (returncode={result.returncode}): {result.stderr or '无输出'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        hits, _ = check_blacklist(stdout, blacklist)
        if hits:
            fail_msg = f"alioem sel 命中黑名单({blacklist}): " + " | ".join(hits[:5])
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"BMC Customoem SEL 黑名单检查通过: 无黑名单字符 (共 {len(stdout.splitlines())} 行)"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"BMC Customoem SEL 黑名单检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("BMC Customoem SEL 黑名单检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)