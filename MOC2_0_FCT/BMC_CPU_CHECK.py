#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：BMC CPU 信息检查（BMC_CPU_CHECK）
描述：通过SSH连接BMC，执行 cat /proc/cpuinfo 读取 CPU 信息
     （cpuinfo 文件不在当前目录，而是在 /proc 虚拟文件系统下，必须使用完整路径）
指令：cat /proc/cpuinfo

PASS条件: model name / BogoMIPS / Hardware 三个字段齐全且非空
FAIL条件: 命令执行失败、输出为空、任一字段缺失或为空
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

CMD = "cat /proc/cpuinfo"

MODEL_RE = re.compile(r"^\s*model name\s*:\s*(.+?)\s*$", re.MULTILINE)
BOGO_RE = re.compile(r"^\s*BogoMIPS\s*:\s*([0-9.]+)", re.MULTILINE)
HARDWARE_RE = re.compile(r"^\s*Hardware\s*:\s*(.+?)\s*$", re.MULTILINE)


def run_test():
    """执行 BMC CPU 信息检查"""
    logger.info("开始执行 BMC CPU 信息检查")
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

        model = MODEL_RE.search(output)
        bogo = BOGO_RE.search(output)
        hw = HARDWARE_RE.search(output)

        if not model or not model.group(1).strip():
            logger.error(f"model name 字段缺失或为空; 实际输出: {output[:400]}")
            return Result.FAIL, "model name 字段缺失或为空"
        if not bogo or float(bogo.group(1)) <= 0:
            logger.error(f"BogoMIPS 字段缺失或无效; 实际输出: {output[:400]}")
            return Result.FAIL, "BogoMIPS 字段缺失或无效"
        if not hw or not hw.group(1).strip():
            logger.error(f"Hardware 字段缺失或为空; 实际输出: {output[:400]}")
            return Result.FAIL, "Hardware 字段缺失或为空"

        detail = (f"model name={model.group(1).strip()}, "
                  f"BogoMIPS={bogo.group(1)}, Hardware={hw.group(1).strip()}")
        success_msg = f"BMC CPU 信息检查通过: {detail}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"BMC CPU 信息检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("BMC CPU 信息检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)