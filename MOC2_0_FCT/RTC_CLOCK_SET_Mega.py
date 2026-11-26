#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：RTC 时钟设置（RTC_CLOCK_SET_Mega）
描述：通过SSH连接OS，基于当前时间设置系统时间，并将时间写入 RTC（BIOS HW 时间），
     最后确认 OS 时间（参考 FCT1 计划 TEST_SET 12）
指令：
  1. date -u -s "$(date -u '+%Y-%m-%d %H:%M:%S')"   （基于当前时间设置 UTC）
  2. hwclock -w                                     （写入 RTC / BIOS HW 时间）
  3. date                                           （确认当前 OS 时间）

PASS条件: 三条命令全部返回码 0 且无报错信息
FAIL条件: 任一命令返回码非 0 或 stderr 含报错信息（如无法写入 RTC、日期格式错误等）
超时:     单条命令 10 秒（可用 os_cmd_timeout 覆盖）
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

import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

# 基于当前时间设置 UTC 系统时间（对应计划 "set the time/date base current time"）
DATE_SET_CMD = "date -u -s \"$(date -u '+%Y-%m-%d %H:%M:%S')\""
HWCLOCK_W_CMD = "hwclock -w"
DATE_CMD = "date"


def run_test():
    """执行 RTC 时钟设置测试"""
    logger.info("开始执行 RTC 时钟设置测试")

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

        steps = [DATE_SET_CMD, HWCLOCK_W_CMD, DATE_CMD]
        all_pass = True
        details = []

        for cmd in steps:
            logger.info(f"执行指令: {cmd}")
            try:
                res = ssh.run(cmd, timeout=cmd_timeout)
                stdout = (res.stdout or "").strip()
                stderr = (res.stderr or "").strip()
                if res.returncode != 0 or stderr:
                    detail = f"{cmd}: 执行失败 (returncode={res.returncode})"
                    if stderr:
                        detail += f", stderr: {stderr}"
                    if stdout:
                        detail += f", stdout: {stdout}"
                    logger.error(detail)
                    all_pass = False
                    details.append(detail)
                else:
                    detail = f"{cmd}: 执行成功"
                    if stdout:
                        detail += f" -> {stdout[:120]}"
                    logger.info(detail)
                    details.append(detail)
            except Exception as e:
                detail = f"{cmd}: 执行异常 {str(e)}"
                logger.error(detail)
                all_pass = False
                details.append(detail)

        ssh.close()

        if all_pass:
            success_msg = f"RTC 时钟设置成功: {'; '.join(details)}"
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = f"RTC 时钟设置未通过: {'; '.join(details)}"
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"RTC 时钟设置异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("RTC 时钟设置测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)