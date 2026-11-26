#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：更新 Board Mfg Date（UPDATE_BOARD_MFG_DATE）
描述：通过SSH连接OS，将 Board Mfg Date 写入 CPU(FRU 0) 与 FPGA(FRU 1)
     的 Mega 卡 FRU 信息（参考 FCT1 计划 TEST_SET 14）
实现依据（DESCRIPTION&EXPECT VALUE）:
  Board Mfg Date 中的时间信息是从 1996/01/01 00:00:00 开始到写入时间的分钟数，
  分钟数按先低字节后高字节（小端）写入，Board Mfg Date 在 Mega 卡 FRU 的
  offset 是 0x3B 0x00（低位在前）
指令：
  ipmitool raw 0x0a 0x12 0x00 0x3B 0x00 <min0> <min1> <min2>   （CPU fru）
  ipmitool raw 0x0a 0x12 0x01 0x3B 0x00 <min0> <min1> <min2>   （FPGA fru）

PASS条件: 两条命令返回码 0 且无报错
FAIL条件: 任一命令返回码非 0 或 stderr 含报错信息
超时:     10 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_cmd_timeout: 单条命令超时秒数（默认: 10）
"""

import datetime
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

# 1996/01/01 00:00:00 UTC 的 epoch 秒（Board Mfg Date 基准）
BASE_EPOCH = int(datetime.datetime(1996, 1, 1, tzinfo=datetime.timezone.utc).timestamp())


def run_test():
    """执行 Board Mfg Date 更新测试"""
    logger.info("开始执行 Board Mfg Date 更新测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 10))

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # 以 OS 本地时间计算分钟数
        res = ssh.run("date -u +%s", timeout=cmd_timeout)
        if res.returncode != 0 or not (res.stdout or "").strip().isdigit():
            error_msg = f"读取 OS 时间失败 (returncode={res.returncode})"
            logger.error(error_msg)
            ssh.close()
            return Result.ERROR, error_msg

        epoch = int(res.stdout.strip())
        minutes = int((epoch - BASE_EPOCH) // 60)
        m0, m1, m2 = minutes & 0xFF, (minutes >> 8) & 0xFF, (minutes >> 16) & 0xFF
        logger.info(f"当前UTC时间={epoch}, 相对1996/01/01分钟数={minutes} (0x{m0:02x} {m1:02x} {m2:02x})")

        commands = [
            f"ipmitool raw 0x0a 0x12 0x00 0x3B 0x00 {m0} {m1} {m2}",
            f"ipmitool raw 0x0a 0x12 0x01 0x3B 0x00 {m0} {m1} {m2}",
        ]

        all_pass = True
        details = []
        for cmd in commands:
            logger.info(f"执行: {cmd}")
            res = ssh.run(cmd, timeout=cmd_timeout)
            stdout = (res.stdout or "").strip()
            stderr = (res.stderr or "").strip()
            if res.returncode != 0 or stderr:
                detail = f"{cmd}: 执行失败 (returncode={res.returncode})"
                if stdout:
                    detail += f", stdout: {stdout}"
                if stderr:
                    detail += f", stderr: {stderr}"
                logger.error(detail)
                all_pass = False
            else:
                detail = f"{cmd}: 执行成功"
                if stdout:
                    detail += f", 输出: {stdout}"
                logger.info(detail)
            details.append(detail)

        ssh.close()

        if all_pass:
            success_msg = f"Board Mfg Date 更新成功 (CPU/FPGA FRU): {details[0]}; {details[1]}"
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = "Board Mfg Date 更新未通过: " + "; ".join(details)
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"Board Mfg Date 更新异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("Board Mfg Date 更新测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)