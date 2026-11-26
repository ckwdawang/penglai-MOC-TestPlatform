#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：OS磁盘空间检查
描述：通过SSH连接OS，检查各挂载点使用率，并统计磁盘设备数量
指令：df -h

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_disk_used_max: 允许的最大使用率百分比（如: 90），默认 90
  - os_disk_count_min: 最小要求的磁盘设备数量（如: 4），未配置时仅检查使用率
"""

import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result


def run_test():
    """执行OS磁盘空间检查测试"""
    logger.info("开始执行OS磁盘空间检查测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        used_max = int(env.get("os_disk_used_max", 90))
        disk_min = env.get("os_disk_count_min", None)

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        result = ssh.run("df -h", timeout=8)
        ssh.close()

        if result.returncode != 0:
            error_msg = f"df 执行失败，返回码: {result.returncode}"
            if result.stderr:
                error_msg += f", 错误信息: {result.stderr}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        lines = (result.stdout or "").splitlines()
        if not lines:
            error_msg = "df 输出为空"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        overload = []
        for line in lines[1:]:
            parts = line.split()
            if len(parts) >= 5:
                percent_str = parts[4].rstrip("%")
                if percent_str.isdigit() and int(percent_str) > used_max:
                    overload.append(line.strip())

        if overload:
            error_msg = f"存在使用率超过 {used_max}% 的挂载点: {overload}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        if disk_min:
            device_count = sum(
                1 for line in lines[1:]
                if line.split() and line.split()[0].startswith("/dev/")
            )
            if device_count < int(disk_min):
                error_msg = f"磁盘设备数量不满足要求: 期望 >= {disk_min}, 实际 {device_count}"
                logger.error(error_msg)
                return Result.FAIL, error_msg
            logger.info(f"磁盘设备数量: {device_count}")

        success_msg = f"OS磁盘空间检查通过 (所有挂载点使用率 <= {used_max}%)"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"OS磁盘空间检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("OS磁盘空间检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
