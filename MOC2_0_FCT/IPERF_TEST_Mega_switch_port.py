#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：Mega Switch 端口 Iperf3 测试（IPERF_TEST_Mega_switch_port）
描述：在本机启动 iperf3 服务端，再通过SSH连接OS执行 iperf3 客户端测试带宽
     指令：iperf3 -c <iperf_server_ip> -t 10 -i 2

PASS条件: iperf3 输出解析出带宽且 >= 900 Mbit/s（计划表 Limit: 900Mbit/sec）
FAIL条件: 命令执行失败（iperf3 未安装等）、无带宽输出、带宽低于 900 Mbit/s
超时:     20 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
可选配置项:
  - iperf_server_ip: iperf3 服务端 IP（默认: 192.168.1.10，即本机测试机）
  - iperf_min_mbps: 带宽下限 Mbit/s（默认: 900）
  - iperf3_path: iperf3 可执行文件路径（默认: D:\\iperf3.20\\iperf3.exe）
"""

import os
import sys
import time
import socket
import subprocess
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from tool.blacklist_check import parse_iperf_result
from config.settings import get_env_config, env_require
from config.result import Result

IPERF3_DEFAULT_PATH = r"D:\iperf3.20\iperf3.exe"
IPERF3_PORT = 5201
_server_proc = None


def _is_port_open(port):
    """检查本地端口是否被占用"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _start_iperf3_server(iperf3_path):
    """启动 iperf3 服务端（后台），返回 Popen 对象或 None"""
    global _server_proc
    if _is_port_open(IPERF3_PORT):
        logger.info(f"iperf3 服务端已在端口 {IPERF3_PORT} 运行，跳过启动")
        return None
    try:
        _server_proc = subprocess.Popen(
            [iperf3_path, "-s"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        time.sleep(1)
        if _is_port_open(IPERF3_PORT):
            logger.info(f"iperf3 服务端启动成功 (PID={_server_proc.pid})")
            return _server_proc
        logger.warning("iperf3 服务端启动后端口未监听，继续尝试")
        return _server_proc
    except Exception as e:
        logger.warning(f"iperf3 服务端启动异常: {e}")
        return None


def _stop_iperf3_server(proc):
    """停止 iperf3 服务端"""
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3)
        logger.info("iperf3 服务端已停止")
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_test():
    """执行 Mega Switch 端口 Iperf3 测试"""
    logger.info("开始执行 Mega Switch 端口 Iperf3 测试")

    server_proc = None
    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 10))
        server_ip = env_require("iperf_server_ip", "baseline.iperf_server_ip")
        min_mbps = float(env.get("iperf_min_mbps", 900))
        iperf3_path = env.get("iperf3_path", IPERF3_DEFAULT_PATH)

        if not os.path.isfile(iperf3_path):
            return Result.FAIL, f"iperf3 不存在: {iperf3_path}"

        # 1) 启动本机 iperf3 服务端
        logger.info("启动本机 iperf3 服务端...")
        server_proc = _start_iperf3_server(iperf3_path)

        # 2) DUT 执行 iperf3 客户端
        cmd = f"iperf3 -c {server_ip} -t 10 -i 2"
        logger.info(f"待执行指令: {cmd}")

        logger.info(f"连接OS: {os_user}@{os_host}")
        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        result = ssh.run(cmd, timeout=cmd_timeout)
        ssh.close()

        stdout = result.stdout or ""
        stderr = result.stderr or ""
        logger.info(f"iperf3 客户端输出:\n{stdout}")

        if result.returncode != 0:
            fail_msg = (f"iperf3 执行失败 (returncode={result.returncode}): "
                        f"{(stderr or stdout or '无输出')[:400]}")
            if "command not found" in (stdout + stderr).lower():
                fail_msg += "（DUT 未安装 iperf3？需先安装 iperf3-3.1.7）"
            elif "unable to connect" in (stdout + stderr).lower():
                fail_msg += f"（无法连接 {server_ip}:{IPERF3_PORT}，请确认服务端已启动）"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        # 3) 解析带宽
        mbps = parse_iperf_result(stdout)
        if mbps is None:
            logger.error(f"未解析出带宽; 实际输出: {stdout[:400]}")
            return Result.FAIL, f"未解析出带宽: {stdout[:300]}"

        if mbps < min_mbps:
            fail_msg = f"带宽不足: {mbps:.1f} Mbit/s < {min_mbps:g} Mbit/s"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"Mega Switch 端口 Iperf3 测试通过: 带宽 {mbps:.1f} Mbit/s >= {min_mbps:g} Mbit/s"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"Mega Switch 端口 Iperf3 测试异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg

    finally:
        _stop_iperf3_server(server_proc)


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("Mega Switch 端口 Iperf3 测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
