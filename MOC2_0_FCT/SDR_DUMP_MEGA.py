#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：SDR 信息导出与黑名单检查（SDR_DUMP_MEGA）
描述：通过SSH连接OS，ipmitool sdr list 读取所有传感器读数，
     状态非 ok/ns 的传感器视为异常（计划表: checkSel_blacklist）
指令：ipmitool sdr list

PASS条件: 命令执行成功且所有传感器状态为 ok 或 ns（no reading）
FAIL条件: 命令执行失败、输出为空、存在状态为 cr/nr/lnr/lcr/ucr/unr 等异常的传感器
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
from tool.blacklist_check import SEL_BLACKLIST, merge_list, check_blacklist, parse_sdr_status
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

CMD = "ipmitool sdr list"


def run_test():
    """执行 SDR 信息导出与黑名单检查"""
    logger.info("开始执行 SDR 信息导出与黑名单检查")
    logger.info(f"待执行指令: {CMD}")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 10))
        blacklist = merge_list(env.get("sel_blacklist"), SEL_BLACKLIST)

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        result = ssh.run(CMD, timeout=cmd_timeout)
        ssh.close()

        stdout = result.stdout or ""
        if result.returncode != 0 or not stdout.strip():
            error_msg = f"命令执行失败 (returncode={result.returncode}): {result.stderr or '无输出'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        bad, count, ok_count = parse_sdr_status(stdout)
        total = count + ok_count
        if bad:
            fail_msg = f"SDR 存在异常状态传感器: " + " | ".join(bad[:10])
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        # 额外检查 SEL 黑名单关键词
        hits, _ = check_blacklist(stdout, blacklist)
        if hits:
            fail_msg = f"SDR 命中 SEL 黑名单: " + " | ".join(hits[:5])
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"SDR 检查通过: {total} 个传感器均正常 (ok={ok_count}, ns={count})"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"SDR 信息导出与黑名单检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("SDR 信息导出与黑名单检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)