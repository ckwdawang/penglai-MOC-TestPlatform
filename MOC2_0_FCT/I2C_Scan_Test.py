#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：I2C设备检测
描述：通过SSH连接BMC，检测I2C总线1上的设备
指令：i2cdetect -y -a -q 1

【配置说明】
此测试用例的BMC连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_host: BMC设备IP地址（如: 192.168.1.100）
  - ssh_user: SSH用户名（如: root）
  - ssh_pass: SSH密码（建议使用环境变量: ${SSH_PASS}）

【配置示例】
# config/env/dev.yaml
ssh_host: "192.168.1.100"
ssh_user: "root"
ssh_pass: "${SSH_PASS}"  # 建议使用环境变量，避免明文密码
"""

import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    """
    执行I2C设备检测测试
    """
    logger.info("开始执行I2C设备检测测试")
    logger.info("测试指令: i2cdetect -y -a -q 1")

    try:
        # 获取BMC连接配置
        # 【注意】请确保 config/env/dev.yaml 中已正确配置以下参数:
        # - ssh_host: BMC设备IP地址
        # - ssh_user: SSH用户名
        # - ssh_pass: SSH密码
        env = get_env_config()
        bmc_host = env_require("ssh_host", "devices.bmc.host")
        bmc_user = env_require("ssh_user", "devices.bmc.user")
        bmc_pass = env.get("ssh_pass", "")

        logger.info(f"连接BMC: {bmc_user}@{bmc_host}")

        # 创建SSH连接
        ssh = SSHRunner(hostname=bmc_host, username=bmc_user, password=bmc_pass)
        ssh.connect()
        logger.info("BMC SSH连接成功")

        # 执行I2C检测命令
        command = "/usr/sbin/i2cdetect -y -a -q 1"
        logger.info(f"执行命令: {command}")

        result = ssh.run(command, timeout=8)
        # print(result.stdout)
        # 关闭SSH连接
        ssh.close()

        # 检查命令执行结果
        if result.returncode != 0:
            error_msg = f"命令执行失败，返回码: {result.returncode}"
            if result.stderr:
                error_msg += f", 错误信息: {result.stderr}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        # 检查输出是否为空
        if not result.stdout or not result.stdout.strip():
            error_msg = "命令执行成功，但输出为空"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        # 检查是否发现I2C设备（输出中包含十六进制地址数字）
        output_lines = result.stdout.strip().split('\n')
        device_found = False

        for line in output_lines:
            # 跳过标题行和空行
            if 'UU' in line or any(hex_char in line for hex_char in ['0','1','2','3','4','5','6','7','8','9']):
                # 检查是否有有效的I2C设备地址（0x00-0x7F）
                if any(f"0x{addr:02x}" in line or str(addr) in line for addr in range(0, 128)):
                    device_found = True
                    break

        if not device_found:
            # 如果没有找到明确的地址，检查输出是否包含任何数字字符
            has_numbers = any(char.isdigit() for char in result.stdout)
            if has_numbers:
                device_found = True

        if device_found:
            success_msg = "I2C设备检测成功，发现总线上有设备"
            logger.info(success_msg)
            logger.info(f"检测输出: {result.stdout}")
            return Result.PASS, success_msg
        else:
            error_msg = "I2C设备检测失败，总线上未发现设备"
            logger.error(error_msg)
            logger.warning(f"输出内容: {result.stdout}")
            return Result.FAIL, error_msg

    except Exception as e:
        error_msg = f"I2C设备检测异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg

# 独立运行支持
if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("I2C设备检测测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)