#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：PC 端 iperf 服务端（Iperf_on_pc）
描述：通过SSH连接治具背板 PC，检查 iperf 服务端进程，
     若未运行则启动 nohup iperf -s 后台服务，为 Mega Switch port IPERF 测试做准备
指令：
  1. ps -ef | grep iperf | grep -v aim | grep -v color | grep -v grep
  2. nohup iperf -s &

PASS条件: 已存在 iperf 服务端进程，或启动命令执行成功（返回码 0）
FAIL条件: 连接失败、命令执行失败、启动后仍无 iperf 进程
超时:     18 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
此测试用例的PC连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - pc_host: 治具背板 PC 的 IP 地址（如: 192.168.1.222）
  - pc_user: PC 的 SSH 用户名（如: root）
  - pc_pass: PC 的 SSH 密码
可选配置项:
  - os_cmd_timeout: 单条命令超时秒数（默认: 10）
"""

import sys
import time
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

PS_CMD = "ps -ef | grep iperf | grep -v aim | grep -v color | grep -v grep"


def run_test():
    """执行 PC 端 iperf 服务端检查"""
    logger.info("开始执行 PC 端 iperf 服务端检查")
    logger.info("待执行指令: " + PS_CMD + " ; 若无进程则 nohup iperf -s &")

    try:
        env = get_env_config()
        pc_host = env_require("pc_host", "devices.pc.host")
        pc_user = env_require("pc_user", "devices.pc.user")
        pc_pass = env.get("pc_pass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 18))

        logger.info(f"连接PC: {pc_user}@{pc_host}")

        ssh = SSHRunner(hostname=pc_host, username=pc_user, password=pc_pass)
        ssh.connect()
        logger.info("PC SSH连接成功")

        # 1. 检查是否已有 iperf 服务端
        res = ssh.run(PS_CMD, timeout=cmd_timeout)
        if res.returncode == 0 and (res.stdout or "").strip():
            ssh.close()
            success_msg = f"iperf 服务端已运行: {(res.stdout or '').strip()[:200]}"
            logger.info(success_msg)
            return Result.PASS, success_msg

        # 2. 启动 iperf 服务端（后台，输出重定向避免占用通道）
        start_cmd = "nohup iperf -s > /dev/null 2>&1 & echo started"
        logger.info(f"待执行指令: {start_cmd}")
        res = ssh.run(start_cmd, timeout=cmd_timeout)
        if res.returncode != 0:
            fail_msg = (f"iperf 服务端启动失败 (returncode={res.returncode}): "
                        f"{res.stderr or res.stdout or '无输出'}")
            logger.error(fail_msg)
            ssh.close()
            return Result.FAIL, fail_msg

        time.sleep(2)
        res = ssh.run(PS_CMD, timeout=cmd_timeout)
        ssh.close()
        if res.returncode != 0 or not (res.stdout or "").strip():
            fail_msg = "iperf 服务端启动后未检测到进程"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"iperf 服务端启动成功: {(res.stdout or '').strip()[:200]}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"PC 端 iperf 服务端检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("PC 端 iperf 服务端检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)