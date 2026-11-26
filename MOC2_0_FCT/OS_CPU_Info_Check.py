#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：OS CPU信息检查
描述：通过SSH连接OS，检查CPU型号、物理数量、核心数与逻辑处理器数
指令：lscpu

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_cpu_min: 最小要求的CPU逻辑处理器数（如: 8），未配置时仅检查输出有效性
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result


def parse_lscpu(output):
    """解析 lscpu 输出，返回 {key: value} 字典"""
    info = {}
    for line in output.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            info[key.strip()] = value.strip()
    return info


def run_test():
    """执行OS CPU信息检查测试"""
    logger.info("开始执行OS CPU信息检查测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        min_cpus = env.get("os_cpu_min", None)

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        result = ssh.run("lscpu", timeout=8)
        ssh.close()

        if result.returncode != 0:
            error_msg = f"lscpu 执行失败，返回码: {result.returncode}"
            if result.stderr:
                error_msg += f", 错误信息: {result.stderr}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        cpu_info = parse_lscpu(result.stdout or "")
        model_name = cpu_info.get("Model name") or cpu_info.get("型号名称") or "未知"
        logical_cpu = cpu_info.get("CPU(s)")
        sockets = cpu_info.get("Socket(s)") or cpu_info.get("座")

        if not logical_cpu or not logical_cpu.isdigit():
            error_msg = f"lscpu 输出解析失败，未获取到CPU数量: {(result.stdout or '').strip()}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        if min_cpus and int(logical_cpu) < int(min_cpus):
            error_msg = f"CPU逻辑处理器数不满足要求: 期望 >= {min_cpus}, 实际 {logical_cpu}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        success_msg = f"OS CPU信息检查通过 (model={model_name}, sockets={sockets or 'NA'}, cpus={logical_cpu})"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"OS CPU信息检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("OS CPU信息检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
