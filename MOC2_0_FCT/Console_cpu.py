#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：CPU 串口控制台（Console）功能验证
描述：通过SSH连接OS，执行 cu 打开串口控制台会话建立登录，
     会话建立后在会话内执行 cat /etc/centos-release 验证控制台可执行基本命令，
     证明 OS 的远程控制台功能正常
指令：
  1. cu -l ttyUSB1 -s 115200
  2. （会话内发送）cat /etc/centos-release

PASS条件: 串口console口处于开放状态，会话建立成功（收到串口输出），
          且会话内执行 cat /etc/centos-release 的回显包含 CentOS/release 信息
FAIL条件: console端口不开放（无此设备/权限不足）、无输出等error信息、回显无预期内容
退出码:   成功退出0，失败退出1
超时:     5秒（读取会话输出总时长）
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - cpu_serial_port: 串口设备名（默认: ttyUSB1）
  - cpu_serial_baud: 串口波特率（默认: 115200）
"""

import re
import sys
import time
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_TIMEOUT = 5    # 读取会话输出总超时 5 秒
CMD_RETRY = 0      # 重试 0 次
SEND_DELAY = 2     # 收到会话输出后延时 2 秒再发送命令

CONSOLE_CMD = "cat /etc/centos-release"
# 回显校验：CentOS Linux release / CentOS release
RELEASE_PATTERN = re.compile(r"centos\s+(?:linux\s+)?release", re.IGNORECASE)


def run_test():
    """执行 CPU 串口控制台功能验证测试"""
    logger.info("开始执行 CPU 串口控制台功能验证测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        serial_port = env.get("cpu_serial_port", "ttyUSB1")
        serial_baud = env.get("cpu_serial_baud", "115200")

        cmd = f"cu -l {serial_port} -s {serial_baud}"
        logger.info(f"连接OS: {os_user}@{os_host}")
        logger.info(f"待执行指令1: {cmd}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # 直接使用 paramiko 通道执行交互式命令 cu，避免 recv_exit_status 阻塞
        channel = ssh.client.get_transport().open_session()
        channel.settimeout(1)
        channel.exec_command(cmd)
        logger.info(f"cu 会话已发起，开始读取输出（最长 {CMD_TIMEOUT} 秒）")

        output = b""
        stderr = b""
        exited = False
        sent = False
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

            if not sent and output:
                logger.info(f"会话已有输出，延时 {SEND_DELAY} 秒后发送指令2: {CONSOLE_CMD}")
                time.sleep(SEND_DELAY)
                sent = True
                channel.sendall((CONSOLE_CMD + "\r").encode())
                logger.info("指令2 已发送")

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

        out_text = output.decode('utf-8', errors='ignore')
        err_text = stderr.decode('utf-8', errors='ignore').strip()
        full_text = out_text + "\n" + err_text

        if not out_text.strip():
            if exited and (err_text or exit_code):
                fail_msg = f"Console 端口不可用: {err_text or f'退出码 {exit_code}'}"
            else:
                fail_msg = f"Console 无任何输出（超时 {CMD_TIMEOUT} 秒或端口无响应）"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        if not sent:
            fail_msg = "Console 会话无有效输出，指令2 未发送"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        if not RELEASE_PATTERN.search(full_text):
            fail_msg = f"Console 会话内执行 {CONSOLE_CMD} 回显未包含 CentOS/release 信息: {out_text[-300:]}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"CPU Console 控制台功能正常: 会话建立成功，回显 {RELEASE_PATTERN.search(full_text).group(0)}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"CPU Console 控制台验证异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("CPU 串口控制台功能验证测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)