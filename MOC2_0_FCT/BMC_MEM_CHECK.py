#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：BMC 内存信息检查（BMC_MEM_CHECK）
描述：通过SSH连接BMC，执行 cat /proc/meminfo 读取内存信息
     （meminfo 在 /proc 虚拟文件系统下，必须使用完整路径）
指令：cat /proc/meminfo

PASS条件: MemTotal 字段存在且数值 > 0
FAIL条件: 命令执行失败、输出为空、MemTotal 缺失或为 0
超时:     10 秒（可用 os_cmd_timeout 覆盖）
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

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

CMD = "cat /proc/meminfo"

MEMTOTAL_RE = re.compile(r"^\s*MemTotal:\s*(\d+)\s*kB", re.MULTILINE)


def run_test():
    """执行 BMC 内存信息检查"""
    logger.info("开始执行 BMC 内存信息检查")
    logger.info(f"待执行指令: {CMD}")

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

        result = ssh.run(CMD, timeout=cmd_timeout)
        ssh.close()

        output = result.stdout or ""
        if result.returncode != 0 or not output.strip():
            error_msg = f"命令执行失败 (returncode={result.returncode}): {result.stderr or '无输出'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        m = MEMTOTAL_RE.search(output)
        if not m:
            logger.error(f"MemTotal 字段缺失; 实际输出: {output[:400]}")
            return Result.FAIL, "MemTotal 字段缺失"

        mem_total_kb = int(m.group(1))
        if mem_total_kb <= 0:
            logger.error(f"MemTotal 数值无效: {mem_total_kb} kB")
            return Result.FAIL, f"MemTotal 数值无效: {mem_total_kb} kB"

        success_msg = f"BMC 内存信息检查通过: MemTotal = {mem_total_kb} kB"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"BMC 内存信息检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("BMC 内存信息检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)