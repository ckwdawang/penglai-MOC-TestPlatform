#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：RTC 时钟校验（RTC_CLOCK_CHECK）
描述：通过SSH连接OS，对比 OS 系统时间与 RTC 硬件时间，确认两者差异在允许范围内
指令：
  1. date         （OS 系统时间）
  2. hwclock -r   （RTC 硬件时间）

PASS条件: OS 时间与 RTC 时间差异 < 5 秒（参考计划: check current OS time on Mega card，diff<5s）
FAIL条件: 差异 >= 5 秒、命令执行失败、时间解析失败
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

CMD_RETRY = 0      # 重试 0 次
MAX_DIFF_SEC = 5   # 允许的最大时间差异（秒）


def run_test():
    """执行 RTC 时钟校验测试"""
    logger.info("开始执行 RTC 时钟校验测试")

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

        # 1. 读取 hwclock 前的 OS 时间（epoch 秒）
        res = ssh.run("date +%s", timeout=cmd_timeout)
        if res.returncode != 0 or not (res.stdout or "").strip().isdigit():
            error_msg = f"读取 OS 时间失败 (returncode={res.returncode}): {res.stderr or res.stdout or '无输出'}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg
        os_before = int(res.stdout.strip())
        logger.info(f"读取 hwclock 前 OS 时间: {os_before}")

        # 2. 执行计划指令 date + hwclock -r（日志记录）
        res_date = ssh.run("date", timeout=cmd_timeout)
        logger.info(f"date 输出: {(res_date.stdout or '').strip() or '(空)'}")

        res = ssh.run("hwclock -r", timeout=cmd_timeout)
        hwclock_out = res.stdout or ""
        hwclock_err = res.stderr or ""
        if res.returncode != 0 or not hwclock_out.strip():
            error_msg = f"hwclock -r 执行失败 (returncode={res.returncode}): {hwclock_err or '无输出'}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg
        logger.info(f"hwclock -r 输出: {hwclock_out.strip()}")

        # 3. 读取 hwclock 后的 OS 时间
        res = ssh.run("date +%s", timeout=cmd_timeout)
        if res.returncode != 0 or not (res.stdout or "").strip().isdigit():
            error_msg = f"读取 OS 时间失败 (returncode={res.returncode}): {res.stderr or res.stdout or '无输出'}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg
        os_after = int(res.stdout.strip())
        logger.info(f"读取 hwclock 后 OS 时间: {os_after}")

        # 4. 将 hwclock 时间文本转为 epoch（取前7个字段：Thu 28 Jun 2018 05:38:27 AM CST）
        time_str = " ".join(hwclock_out.split()[:7]).strip()
        res = ssh.run(f"date -d '{time_str}' +%s", timeout=cmd_timeout)
        ssh.close()

        if res.returncode != 0 or not (res.stdout or "").strip().isdigit():
            error_msg = f"hwclock 时间解析失败: {time_str!r} (returncode={res.returncode}): {res.stderr or '无输出'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg
        rtc_epoch = int(res.stdout.strip())

        # 5. 对比差异（以 hwclock 前后 OS 时间中值为参考）
        os_ref = (os_before + os_after) // 2
        diff = abs(rtc_epoch - os_ref)
        logger.info(f"OS 参考时间: {os_ref}, RTC 时间: {rtc_epoch}, 差异: {diff}s")

        if diff < MAX_DIFF_SEC:
            success_msg = f"RTC 时钟校验通过: OS与RTC时间差异 {diff}s < {MAX_DIFF_SEC}s"
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = f"RTC 时钟校验未通过: OS与RTC时间差异 {diff}s >= {MAX_DIFF_SEC}s (OS={os_ref}, RTC={rtc_epoch})"
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"RTC 时钟校验异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("RTC 时钟校验测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)