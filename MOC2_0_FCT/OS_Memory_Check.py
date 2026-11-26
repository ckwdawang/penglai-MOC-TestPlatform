#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：OS内存检查
描述：通过SSH连接OS，检查总内存及可用内存
指令：free -m

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_mem_total_min: 最小总内存MB数（如: 8192），未配置时仅检查输出有效性
  - os_mem_avail_min: 最小可用内存MB数（如: 1024），未配置时默认不限制
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result


def run_test():
    """执行OS内存检查测试"""
    logger.info("开始执行OS内存检查测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        total_min = env.get("os_mem_total_min", None)
        avail_min = env.get("os_mem_avail_min", None)

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        result = ssh.run("free -m", timeout=8)
        ssh.close()

        if result.returncode != 0:
            error_msg = f"free 执行失败，返回码: {result.returncode}"
            if result.stderr:
                error_msg += f", 错误信息: {result.stderr}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        mem_match = re.search(r"Mem:\s+(\d+)\s+\d+\s+\d+\s+\d+\s+\d+\s+(\d+)", result.stdout or "")
        if not mem_match:
            error_msg = f"free 输出解析失败: {(result.stdout or '').strip()}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        mem_total = int(mem_match.group(1))
        mem_avail = int(mem_match.group(2))

        if total_min and mem_total < int(total_min):
            error_msg = f"总内存不满足要求: 期望 >= {total_min}MB, 实际 {mem_total}MB"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        if avail_min and mem_avail < int(avail_min):
            error_msg = f"可用内存不足: 期望 >= {avail_min}MB, 实际 {mem_avail}MB"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        success_msg = f"OS内存检查通过 (total={mem_total}MB, available={mem_avail}MB)"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"OS内存检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("OS内存检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
