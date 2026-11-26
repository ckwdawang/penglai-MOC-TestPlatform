#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FCT1 #13: LED_Blink_check — 检查 LED 闪烁状态

流程: 发送 LED 命令 → 等待红灯闪烁 → 再次读取状态 → 判断结果
  0c = LED 正常闪烁 → PASS
  04 = LED 异常     → FAIL
"""
import sys
import time
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

LED_CMD = "ipmitool raw 6 0x52 1 0xc0 1 0x09"
LED_BLINK_WAIT_SEC = 10  # 等待红灯闪烁时间,可通过 env led_blink_wait_sec 覆盖


def run_test():
    logger.info("LED_Blink_check: 检查 LED 闪烁状态")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        wait_sec = int(env.get("led_blink_wait_sec", LED_BLINK_WAIT_SEC))

        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()

        # 1. 发送 LED 闪烁命令
        result = ssh.run(LED_CMD, timeout=timeout)
        output = (result.stdout or "").strip()
        if result.returncode != 0:
            ssh.close()
            return Result.FAIL, f"LED 检查命令失败: {result.stderr or output}"
        logger.info(f"LED 命令输出(首次): {output}")

        # 2. 等待红灯闪烁
        logger.info(f"等待 {wait_sec}s 红灯闪烁...")
        time.sleep(wait_sec)

        # 3. 再次读取 LED 状态
        result2 = ssh.run(LED_CMD, timeout=timeout)
        output2 = (result2.stdout or "").strip()
        ssh.close()
        logger.info(f"LED 命令输出(二次): {output2}")

        # 4. 判断结果
        #    0c = LED 正常闪烁 → PASS
        #    04 = LED 异常     → FAIL
        if output2 == "0c":
            return Result.PASS, f"LED 状态正常: {output2}"
        elif output2 == "04":
            return Result.FAIL, f"LED 状态异常: {output2}"
        else:
            return Result.FAIL, f"LED 状态未知: {output2}"

    except Exception as e:
        msg = f"LED_Blink_check 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
