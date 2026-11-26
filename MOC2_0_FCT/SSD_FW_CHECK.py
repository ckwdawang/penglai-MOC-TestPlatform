#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：SSD 固件版本检查（SSD_FW_CHECK）
描述：通过SSH连接OS，枚举 ATA/SSD 设备并使用 smartctl 读取设备型号与固件版本，
     校验是否匹配期望的固件组合（参考 FCT1 计划 TEST_SET 13）
指令：
  1. lsscsi | grep ATA     （计划原为 lsscsi|grep SSD_flag，无返回值时按备注处理）
  2. smartctl -a /dev/sdX

PASS条件: 任一设备匹配期望组合之一:
          - INTEL SSDSCKJB240G7 + Firmware N2010112
          - INTEL SSDSCKKB240G8 + Firmware XC311102
FAIL条件: 无 ATA 设备、smartctl 执行失败、无任一设备匹配期望组合（附实际型号/固件）
超时:     30 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_ssd_dev:     smartctl 枚举失败时的回退设备（默认: /dev/sda）
  - os_cmd_timeout: 单条命令超时秒数（默认: 30）
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

# 期望固件组合（型号关键字 -> 固件版本）
EXPECTED_COMBOS = [
    ("SSDSCKJB240G7", "N2010112"),
    ("SSDSCKKB240G8", "XC311102"),
]

DEVICE_PATTERN = re.compile(r"(/dev/sd[a-z]+)")
MODEL_PATTERN = re.compile(r"Device Model:\s*(\S+)")
FW_PATTERN = re.compile(r"Firmware Version:\s*([A-Za-z0-9]+)")


def run_test():
    """执行 SSD 固件版本检查测试"""
    logger.info("开始执行 SSD 固件版本检查测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        fallback_dev = env.get("os_ssd_dev", "/dev/sda")
        cmd_timeout = int(env.get("os_cmd_timeout", 30))

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # 1. 枚举 ATA 设备（lsscsi 无返回值时回退到 /dev/sda）
        devices = []
        try:
            res = ssh.run("lsscsi | grep ATA", timeout=cmd_timeout)
            devices = sorted(set(DEVICE_PATTERN.findall(res.stdout or "")))
        except Exception as e:
            logger.warning(f"lsscsi 枚举异常（回退 {fallback_dev}）: {str(e)}")

        if not devices:
            logger.warning(f"lsscsi 未枚举到 ATA 设备，回退到 {fallback_dev}")
            devices = [fallback_dev]
        logger.info(f"检查设备: {devices}")

        # 2. 逐个读取型号与固件版本
        found = []
        for dev in devices:
            logger.info(f"检查设备 {dev}")
            try:
                res = ssh.run(f"smartctl -a {dev}", timeout=cmd_timeout)
                output = res.stdout or ""
                model = MODEL_PATTERN.search(output)
                fw = FW_PATTERN.search(output)
                if not model or not fw:
                    logger.error(f"{dev}: 未解析到 Device Model 或 Firmware Version")
                    continue
                pair = (model.group(1), fw.group(1))
                logger.info(f"{dev}: Model={pair[0]}, Firmware={pair[1]}")
                found.append((dev, pair[0], pair[1]))
            except Exception as e:
                logger.error(f"{dev}: 检查异常: {str(e)}")

        ssh.close()

        if not found:
            fail_msg = "SSD 固件检查未通过: 未能读取到任何设备的型号/固件信息"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        # 3. 校验是否匹配任一期望组合
        matched = False
        for dev, model, fw in found:
            if any(key in model.upper() and fw.upper() == expect_fw.upper()
                   for key, expect_fw in EXPECTED_COMBOS):
                matched = True
                break

        detail = "; ".join(f"{dev}: Model={model}, FW={fw}" for dev, model, fw in found)
        if matched:
            success_msg = f"SSD 固件检查通过: {detail}"
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = f"SSD 固件检查未通过: 无设备匹配期望组合 {EXPECTED_COMBOS}; 实际: {detail}"
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"SSD 固件检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("SSD 固件版本检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)