#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：OS网络状态检查
描述：通过SSH连接OS，检查网卡链路状态、IPv4地址及默认网关
指令：
  1. ip -br link
  2. ip -4 addr show
  3. ip route

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_net_min_up: 最少要求的UP网卡数量（如: 2），默认 1
  - os_need_gateway: 是否需要默认网关，默认 true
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
    """执行OS网络状态检查测试"""
    logger.info("开始执行OS网络状态检查测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        min_up = int(env.get("os_net_min_up", 1))
        need_gateway = str(env.get("os_need_gateway", "true")).lower() == "true"

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # 1. 网卡链路状态
        link_res = ssh.run("ip -br link", timeout=8)
        link_out = link_res.stdout or ""
        if link_res.returncode != 0:
            error_msg = f"ip link 执行失败，返回码: {link_res.returncode}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg

        up_links = []
        for line in link_out.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[1] == "UP":
                up_links.append(parts[0])

        if len(up_links) < min_up:
            error_msg = f"UP状态的网卡数量不足: 期望 >= {min_up}, 实际 {len(up_links)}: {up_links}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg
        logger.info(f"OS网卡链路正常: {up_links}")

        # 2. IPv4地址
        addr_res = ssh.run("ip -4 addr show", timeout=8)
        addr_out = addr_res.stdout or ""
        if addr_res.returncode != 0:
            error_msg = f"ip addr 执行失败，返回码: {addr_res.returncode}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg

        ip_list = re.findall(r"inet\s+([\d.]+/\d+)", addr_out)
        if not ip_list:
            error_msg = "OS未配置IPv4地址"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg
        logger.info(f"OS IPv4地址: {ip_list}")

        # 3. 默认网关
        route_res = ssh.run("ip route", timeout=8)
        route_out = route_res.stdout or ""
        ssh.close()

        if route_res.returncode != 0:
            error_msg = f"ip route 执行失败，返回码: {route_res.returncode}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        has_default = "default" in route_out
        if need_gateway and not has_default:
            error_msg = f"OS缺少默认网关: {route_out.strip() or '无路由信息'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        success_msg = f"OS网络状态检查通过 (up_links={len(up_links)}, ips={len(ip_list)}, gateway={'yes' if has_default else 'no'})"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"OS网络状态检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("OS网络状态检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
