#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：BMC运行状态检查
描述：通过SSH连接BMC，检查负载、内存、磁盘等运行状态
指令：
  1. uptime
  2. free -m
  3. df -h

【配置说明】
此测试用例的BMC连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_host: BMC设备IP地址（如: 192.168.1.100）
  - ssh_user: SSH用户名（如: root）
  - ssh_pass: SSH密码（建议使用环境变量: ${SSH_PASS}）
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

LOAD_THRESHOLD = 8.0
MEM_AVAILABLE_MIN_MB = 50
DISK_USED_MAX_PERCENT = 95


def run_test():
    """执行BMC运行状态检查测试"""
    logger.info("开始执行BMC运行状态检查测试")

    try:
        env = get_env_config()
        bmc_host = env_require("ssh_host", "devices.bmc.host")
        bmc_user = env_require("ssh_user", "devices.bmc.user")
        bmc_pass = env.get("ssh_pass", "")

        logger.info(f"连接BMC: {bmc_user}@{bmc_host}")

        ssh = SSHRunner(hostname=bmc_host, username=bmc_user, password=bmc_pass)
        ssh.connect()
        logger.info("BMC SSH连接成功")

        # 1. 负载检查
        uptime_res = ssh.run("uptime", timeout=8)
        uptime_out = uptime_res.stdout or ""
        load_match = re.search(r"load average:\s*([\d.]+),?\s*([\d.]+)?,?\s*([\d.]+)?", uptime_out)
        load_1min = float(load_match.group(1)) if load_match else None

        if uptime_res.returncode != 0:
            logger.error(f"uptime 执行失败: {uptime_res.stderr}")
            ssh.close()
            return Result.FAIL, f"uptime 执行失败: {uptime_res.stderr}"

        if load_1min is None or load_1min > LOAD_THRESHOLD:
            error_msg = f"BMC负载异常: load average={uptime_out.strip() or '未知'}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg
        logger.info(f"BMC负载正常: {uptime_out.strip()}")

        # 2. 内存检查
        mem_res = ssh.run("free -m", timeout=8)
        mem_out = mem_res.stdout or ""
        mem_match = re.search(r"Mem:\s+(\d+)\s+(\d+)\s+(\d+)", mem_out)
        mem_avail = int(mem_match.group(3)) if mem_match else None

        if mem_res.returncode != 0:
            logger.error(f"free 执行失败: {mem_res.stderr}")
            ssh.close()
            return Result.FAIL, f"free 执行失败: {mem_res.stderr}"

        if mem_avail is None or mem_avail < MEM_AVAILABLE_MIN_MB:
            error_msg = f"BMC可用内存不足: {mem_out.strip() or '未知'}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg
        logger.info(f"BMC可用内存正常: {mem_avail}MB")

        # 3. 磁盘检查
        df_res = ssh.run("df -h", timeout=8)
        df_out = df_res.stdout or ""
        ssh.close()

        if df_res.returncode != 0:
            logger.error(f"df 执行失败: {df_res.stderr}")
            return Result.FAIL, f"df 执行失败: {df_res.stderr}"

        disk_overload = []
        for line in df_out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 5:
                percent_str = parts[4].rstrip("%")
                if percent_str.isdigit() and int(percent_str) > DISK_USED_MAX_PERCENT:
                    disk_overload.append(line.strip())

        if disk_overload:
            error_msg = f"BMC磁盘使用率过高: {disk_overload}"
            logger.error(error_msg)
            return Result.FAIL, error_msg
        logger.info("BMC磁盘使用率正常")

        success_msg = f"BMC运行状态检查通过 (load={load_1min}, mem_avail={mem_avail}MB)"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"BMC运行状态检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("BMC运行状态检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
