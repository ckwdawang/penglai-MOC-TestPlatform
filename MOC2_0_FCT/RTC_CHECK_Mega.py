#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：RTC 时间校验（RTC_CHECK_Mega）
描述：通过SSH连接OS，执行 date 读取系统时间，
     与测试机当前真实时间对比，确认 OS 日期时间正确（check current date is correct）
指令：date

PASS条件: OS 系统时间（epoch）与当前真实时间差异 < 60 秒（可用 os_time_diff_max 覆盖）
FAIL条件: 差异 >= 60 秒、命令执行失败、时间解析失败
超时:     10 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_time_diff_max: 允许的最大时间差异（秒，默认: 60）
  - os_cmd_timeout: 单条命令超时秒数（默认: 10）
"""

import sys
import time
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次


def run_test():
    """执行 RTC 时间校验"""
    logger.info("开始执行 RTC 时间校验")
    logger.info("待执行指令: date （判断 OS 时间是否与当前真实时间一致）")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 10))
        max_diff = int(env.get("os_time_diff_max", 60))

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # 计划指令 date（日志记录）
        res_date = ssh.run("date", timeout=cmd_timeout)
        if res_date.returncode != 0:
            error_msg = f"date 执行失败 (returncode={res_date.returncode}): {res_date.stderr or '无输出'}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg
        logger.info(f"date 输出: {(res_date.stdout or '').strip()}")

        # OS 当前时间（epoch 秒，与本地时区无关）
        res = ssh.run("date +%s", timeout=cmd_timeout)
        ssh.close()

        if res.returncode != 0 or not (res.stdout or "").strip().isdigit():
            error_msg = f"读取 OS 时间失败 (returncode={res.returncode}): {res.stderr or res.stdout or '无输出'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        os_now = int(res.stdout.strip())
        real_now = int(time.time())
        diff = abs(os_now - real_now)
        logger.info(f"OS 时间: {os_now}, 当前真实时间: {real_now}, 差异: {diff}s")

        if diff < max_diff:
            success_msg = (
                f"RTC 时间校验通过: OS={os_now}, 当前={real_now}, 差异 {diff}s < {max_diff}s "
                f"（date: {(res_date.stdout or '').strip()}）"
            )
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = (
            f"RTC 时间校验未通过: OS={os_now}, 当前={real_now}, 差异 {diff}s >= {max_diff}s "
            f"（date: {(res_date.stdout or '').strip()}）"
        )
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"RTC 时间校验异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("RTC 时间校验")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)