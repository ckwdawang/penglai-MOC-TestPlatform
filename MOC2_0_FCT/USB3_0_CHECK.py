#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：USB3.0 设备检查（US3.0_CHECK）
描述：通过SSH连接OS，检查 USB3.0 测试夹具（SanDisk U 盘）是否插入且工作正常
指令：
  1. lsusb | grep SanDisk
  2. lsusb -v -s <bus>:<dev> | grep bcdUSB

PASS条件: 存在 SanDisk 设备 且 其 bcdUSB = 3.00
FAIL条件: 未找到 SanDisk 设备、命令执行失败（返回码非0或无输出）、
          bcdUSB 不是 3.00（设备插错口或非USB3.0模式）
超时:     单条命令 5 秒
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root，直连免 sudo）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_cmd_timeout: 单条命令超时秒数（默认: 5）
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

EXPECTED_USB = "3.00"

# lsusb 输出行: Bus 004 Device 002: ID 0781:558b SanDisk Corp.
LSUSB_LINE_PATTERN = re.compile(r"Bus\s+(\d+)\s+Device\s+(\d+):\s+ID\s+[\da-fA-F]{4}:[\da-fA-F]{4}\s+(.+)")
# lsusb -v 输出中的 bcdUSB 行: bcdUSB               3.00
BCDUSB_PATTERN = re.compile(r"bcdUSB\s+(\d+\.\d+)", re.IGNORECASE)


def run_test():
    """执行 USB3.0 设备检查测试"""
    logger.info("开始执行 USB3.0 设备检查测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 5))

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # ========== 步骤1: 查找 SanDisk 设备 ==========
        result = ssh.run("lsusb | grep SanDisk", timeout=cmd_timeout)
        output = (result.stdout or "").replace("\r", "")

        if result.returncode != 0 and not output.strip():
            error_msg = f"lsusb 执行失败: {result.stderr or '无输出'}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg

        devices = LSUSB_LINE_PATTERN.findall(output)
        san_disk = [d for d in devices if "SanDisk" in d[2]]
        if not san_disk:
            error_msg = "未找到 SanDisk 设备，请确认 USB3.0 夹具(US3.0/U盘)已插入"
            logger.error(error_msg)
            logger.warning(f"lsusb|grep SanDisk 输出: {output.strip() or '(空)'}")
            ssh.close()
            return Result.FAIL, error_msg

        logger.info(f"发现 SanDisk 设备: {san_disk}")

        # ========== 步骤2: 逐个验证 bcdUSB 版本 ==========
        all_pass = True
        details = []
        for bus, dev, desc in san_disk:
            logger.info(f"检查设备 Bus {bus} Device {dev} ({desc})")
            res = ssh.run(f"lsusb -v -s {bus}:{dev} | grep -i bcdUSB", timeout=cmd_timeout)
            lsusb_out = (res.stdout or "").replace("\r", "")

            if res.returncode != 0 or not lsusb_out.strip():
                logger.error(f"Bus {bus} Device {dev}: 命令执行失败或无输出")
                all_pass = False
                details.append(f"Bus {bus} Device {dev}({desc}): 执行失败或无输出")
                continue

            match = BCDUSB_PATTERN.search(lsusb_out)
            if not match:
                logger.error(f"Bus {bus} Device {dev}: 未解析到 bcdUSB 版本")
                all_pass = False
                details.append(f"Bus {bus} Device {dev}({desc}): 未解析到 bcdUSB")
                continue

            usb_version = match.group(1)
            if usb_version != EXPECTED_USB:
                logger.error(f"Bus {bus} Device {dev}: bcdUSB={usb_version} != {EXPECTED_USB}")
                all_pass = False
                details.append(f"Bus {bus} Device {dev}({desc}): bcdUSB={usb_version}")
            else:
                logger.info(f"Bus {bus} Device {dev}: bcdUSB={usb_version} 校验通过")
                details.append(f"Bus {bus} Device {dev}({desc}): bcdUSB={usb_version}")

        ssh.close()

        if all_pass:
            success_msg = f"USB3.0 检查通过: {len(san_disk)} 个 SanDisk 设备均 USB {EXPECTED_USB} ({'; '.join(details)})"
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = f"USB3.0 检查未通过: {'; '.join(details)}"
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"USB3.0 检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("USB3.0 设备检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)