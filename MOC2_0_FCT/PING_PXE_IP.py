#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：PXE IP 连通性检查
描述：通过SSH连接BMC，执行 ping 检测 PXE 服务器IP连通性
指令：ping 192.168.1.252 -c 3

PASS条件: 3个包全部收到回复，0% 丢包
FAIL条件: 存在丢包且主机访问不了（拒绝访问、超时无响应、命令执行失败）
超时:     5秒
重试:     0次

【配置说明】
此测试用例的BMC连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_host: BMC设备IP地址（如: 192.168.1.100）
  - ssh_user: SSH用户名（如: root）
  - ssh_pass: SSH密码（建议使用环境变量: ${SSH_PASS}）
可选配置项:
  - bmc_pxe_ip: PXE服务器IP（默认: 192.168.1.252）
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_TIMEOUT = 5   # 命令超时 5 秒
CMD_RETRY = 0     # 重试 0 次
PING_COUNT = 3    # ping 发包数


def run_test():
    """执行 PXE IP 连通性检查测试"""
    logger.info("开始执行 PXE IP 连通性检查测试")

    try:
        env = get_env_config()
        bmc_host = env_require("ssh_host", "devices.bmc.host")
        bmc_user = env_require("ssh_user", "devices.bmc.user")
        bmc_pass = env.get("ssh_pass", "")
        pxe_ip = env_require("bmc_pxe_ip", "baseline.bmc_pxe_ip")

        command = f"ping {pxe_ip} -c {PING_COUNT}"
        logger.info(f"连接BMC: {bmc_user}@{bmc_host}")
        logger.info(f"待执行指令: {command}")

        ssh = SSHRunner(hostname=bmc_host, username=bmc_user, password=bmc_pass)
        ssh.connect()
        logger.info("BMC SSH连接成功")

        result = ssh.run(command, timeout=CMD_TIMEOUT)
        ssh.close()

        output = result.stdout or ""
        stderr = result.stderr or ""
        logger.info(f"ping 返回码: {result.returncode}")

        # 解析丢包率（兼容 busybox/iputils 输出格式）
        loss = None
        loss_match = re.search(r"(\d{1,3})%\s*packet loss", output)
        if loss_match:
            loss = int(loss_match.group(1))
        else:
            trans_match = re.search(r"(\d+)\s*packets? transmitted", output)
            recv_match = re.search(r"(\d+)\s*(?:packets? )?received", output)
            if trans_match and recv_match:
                transmitted = int(trans_match.group(1))
                received = int(recv_match.group(1))
                if transmitted > 0:
                    loss = round((transmitted - received) * 100 / transmitted)

        full_out = (output + "\n" + stderr).strip()

        if loss == 0:
            success_msg = f"PXE IP {pxe_ip} ping 通 (0% 丢包)"
            logger.info(success_msg)
            return Result.PASS, success_msg

        if loss is not None:
            fail_msg = f"PXE IP {pxe_ip} ping 丢包 {loss}%: {full_out[:300]}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        fail_msg = f"PXE IP {pxe_ip} ping 无法执行或主机拒绝访问 (returncode={result.returncode}): {full_out[:300]}"
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"PXE IP 连通性检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("PXE IP 连通性检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)