#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：Mega Console 串口控制台功能验证
描述：通过SSH连接BMC，执行 cu 打开串口控制台会话，验证 Mega Console 端口处于开放状态，
     会话能够成功建立（收到串口输出），证明 BMC 的远程控制台功能正常
指令：cu -l ttyUSB0 -s 115200

PASS条件: 5秒内从串口会话收到任意输出（如 login 提示符、引导日志等）
FAIL条件: 端口不开放（无此设备/权限不足）、命令报错退出、或超时无任何输出
退出码:   成功退出0，失败退出1
超时:     5秒（读取会话输出总时长）
重试:     0次

【配置说明】
此测试用例的BMC连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_host: BMC设备IP地址（如: 192.168.1.100）
  - ssh_user: SSH用户名（如: root）
  - ssh_pass: SSH密码（建议使用环境变量: ${SSH_PASS}）
可选配置项:
  - bmc_serial_port: 串口设备名（默认: ttyUSB0）
  - bmc_serial_baud: 串口波特率（默认: 115200）
"""

import sys
import time
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_TIMEOUT = 5   # 读取会话输出总超时 5 秒
CMD_RETRY = 0     # 重试 0 次


def run_test():
    """执行 Mega Console 串口控制台功能验证测试"""
    logger.info("开始执行 Mega Console 串口控制台功能验证测试")

    try:
        env = get_env_config()
        bmc_host = env_require("ssh_host", "devices.bmc.host")
        bmc_user = env_require("ssh_user", "devices.bmc.user")
        bmc_pass = env.get("ssh_pass", "")
        serial_port = env.get("bmc_serial_port", "ttyUSB0")
        serial_baud = env.get("bmc_serial_baud", "115200")

        command = f"cu -l {serial_port} -s {serial_baud}"
        logger.info(f"连接BMC: {bmc_user}@{bmc_host}")
        logger.info(f"待执行指令: {command}")

        ssh = SSHRunner(hostname=bmc_host, username=bmc_user, password=bmc_pass)
        ssh.connect()
        logger.info("BMC SSH连接成功")

        # 直接使用 paramiko 通道执行交互式命令 cu，避免 recv_exit_status 阻塞
        transport = ssh.client.get_transport()
        channel = transport.open_session()
        channel.settimeout(1)
        channel.exec_command(command)
        logger.info(f"cu 会话已发起，开始读取输出（最长 {CMD_TIMEOUT} 秒）")

        output = b""
        stderr = b""
        exited = False
        deadline = time.time() + CMD_TIMEOUT

        while time.time() < deadline:
            if channel.recv_ready():
                data = channel.recv(4096)
                if data:
                    output += data
                    continue
            if channel.exit_status_ready():
                exited = True
                break
            try:
                err = channel.recv_stderr(4096)
                if err:
                    stderr += err
            except Exception:
                pass
            time.sleep(0.1)

        # 排空剩余输出
        while channel.recv_ready():
            data = channel.recv(4096)
            if not data:
                break
            output += data
        try:
            while channel.recv_stderr_ready():
                err = channel.recv_stderr(4096)
                if not err:
                    break
                stderr += err
        except Exception:
            pass

        exit_code = None
        if exited:
            try:
                exit_code = channel.recv_exit_status()
            except Exception:
                exit_code = None

        channel.close()
        ssh.close()

        out_text = output.decode('utf-8', errors='ignore').strip()
        err_text = stderr.decode('utf-8', errors='ignore').strip()

        if out_text:
            success_msg = f"Mega Console 会话建立成功，收到串口输出: {out_text[:200]}"
            logger.info(success_msg)
            return Result.PASS, success_msg

        if exited and (err_text or exit_code):
            fail_msg = f"Mega Console 端口不可用: {err_text or f'退出码 {exit_code}'}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        fail_msg = f"Mega Console 无任何输出（超时 {CMD_TIMEOUT} 秒或端口无响应）"
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"Mega Console 验证异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("Mega Console 串口控制台功能验证测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)