#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：BMC网络状态检查
描述：通过SSH连接BMC，检查网卡链路状态及管理IP地址
指令：
  1. ip -br link
  2. ip -4 addr show

【配置说明】
此测试用例的BMC连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_host: BMC设备IP地址（如: 192.168.1.100）
  - ssh_user: SSH用户名（如: root）
  - ssh_pass: SSH密码（建议使用环境变量: ${SSH_PASS}）
可选配置项（用于校验BMC管理IP，未配置则跳过IP校验）:
  - bmc_expected_ip: 期望的BMC管理IP（如: 192.168.1.12）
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
    """执行BMC网络状态检查测试"""
    logger.info("开始执行BMC网络状态检查测试")

    try:
        env = get_env_config()
        bmc_host = env_require("ssh_host", "devices.bmc.host")
        bmc_user = env_require("ssh_user", "devices.bmc.user")
        bmc_pass = env.get("ssh_pass", "")
        expected_ip = env.get("bmc_expected_ip", None)

        logger.info(f"连接BMC: {bmc_user}@{bmc_host}")

        ssh = SSHRunner(hostname=bmc_host, username=bmc_user, password=bmc_pass)
        ssh.connect()
        logger.info("BMC SSH连接成功")

        # 1. 网卡链路状态
        link_res = ssh.run("ifconfig", timeout=8)
        link_out = link_res.stdout or ""

        if link_res.returncode != 0:
            error_msg = f"ifconfig 执行失败，返回码: {link_res.returncode}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg

        up_links = []
        for line in link_out.splitlines():
            if "UP" in line and "RUNNING" in line:
                m = re.match(r"^(\S+):", line)
                if m:
                    up_links.append(m.group(1))

        if not up_links:
            error_msg = f"BMC无UP状态的网卡: {link_out.strip() or '无输出'}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg
        logger.info(f"BMC网卡链路正常: {up_links}")

        # 2. IP地址检查
        addr_res = ssh.run("ifconfig", timeout=8)
        addr_out = addr_res.stdout or ""
        ssh.close()

        if addr_res.returncode != 0:
            error_msg = f"ifconfig 执行失败，返回码: {addr_res.returncode}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        ip_list = re.findall(r"inet\s+([\d.]+)", addr_out)
        if not ip_list:
            error_msg = "BMC未配置IPv4地址"
            logger.error(error_msg)
            return Result.FAIL, error_msg
        logger.info(f"BMC IP地址: {ip_list}")

        # 3. 可选：校验期望IP
        if expected_ip:
            if expected_ip not in addr_out:
                error_msg = f"BMC管理IP不匹配: 期望 {expected_ip}, 实际 {ip_list}"
                logger.error(error_msg)
                return Result.FAIL, error_msg
            logger.info(f"BMC管理IP校验通过: {expected_ip}")

        success_msg = f"BMC网络状态检查通过 (link={up_links}, ip={ip_list})"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"BMC网络状态检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("BMC网络状态检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
