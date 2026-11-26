#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：Mega OS PCI 设备扫描（SCAN_PCI_DEVICE_Mega_OS）
描述：通过SSH连接OS，执行 lspci -vv 检查 Mega 卡上所有 PCI 设备信息
      （Device ID、Name、LnkCap、LnkSta，含 Speed、Width），并确认存在 2 个 x8 设备
指令：lspci -vv

PASS条件: 输出可解析出设备，且 LnkSta 为 "Speed 8GT/s, Width x8" 的设备数 >= 2
FAIL条件: 命令执行失败、输出为空、x8 设备不足 2 个
超时:     14 秒（可用 os_cmd_timeout 覆盖）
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

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

CMD = "lspci -vv"

# 设备块起始行： bus:dev.func 设备名（lspci 输出第一列）
DEV_RE = re.compile(r"^\s*([0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f])\s+(.+?)\s*$")
DEV_RE_SHORT = re.compile(r"^\s*([0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f])\s+(.+?)\s*$")
LNKCAP_RE = re.compile(r"LnkCap:\s+Port #[0-9]+, Speed (\S+), Width (x\d+)")
LNKSTA_RE = re.compile(r"LnkSta:\s+Speed (\S+), Width (x\d+)")

REQUIRED_X8 = 2  # 期望的 x8 设备数（计划表: 2 x8 device）


def run_test():
    """执行 Mega OS PCI 设备扫描"""
    logger.info("开始执行 Mega OS PCI 设备扫描")
    logger.info(f"待执行指令: {CMD}")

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

        result = ssh.run(CMD, timeout=cmd_timeout)
        ssh.close()

        output = result.stdout or ""
        if result.returncode != 0 or not output.strip():
            error_msg = f"命令执行失败 (returncode={result.returncode}): {result.stderr or '无输出'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        # 统一清理 \r，避免 SSH 输出干扰正则
        output = output.replace("\r", "")

        # 按设备块解析
        devices = []  # {bdf, name, cap_speed, cap_width, sta_speed, sta_width}
        cur = None
        for line in output.splitlines():
            m = DEV_RE.match(line) or DEV_RE_SHORT.match(line)
            if m and cur and (cur["cap_width"] or cur["sta_width"]):
                devices.append(cur)
                cur = None
            if m:
                cur = {"bdf": m.group(1), "name": m.group(2).strip(),
                       "cap_speed": None, "cap_width": None,
                       "sta_speed": None, "sta_width": None}
                continue
            if cur:
                c = LNKCAP_RE.search(line)
                if c:
                    cur["cap_speed"], cur["cap_width"] = c.group(1), c.group(2)
                s = LNKSTA_RE.search(line)
                if s:
                    cur["sta_speed"], cur["sta_width"] = s.group(1), s.group(2)
        if cur and (cur["cap_width"] or cur["sta_width"]):
            devices.append(cur)

        if not devices:
            logger.error(f"未解析到 PCI 设备; 实际输出: {output[:400]}")
            return Result.FAIL, "未解析到 PCI 设备"

        x8_devices = [
            d for d in devices
            if d["sta_width"] == "x8" and d["sta_speed"] == "8GT/s"
        ]
        detail = "; ".join(
            f"{d['bdf']} {d['name']} (LnkCap: {d['cap_speed'] or '?'} {d['cap_width'] or '?'}, "
            f"LnkSta: {d['sta_speed'] or '?'} {d['sta_width'] or '?'})"
            for d in devices
        )
        if len(x8_devices) < REQUIRED_X8:
            fail_msg = (f"x8 设备不足 {REQUIRED_X8} 个: 实际 {len(x8_devices)} 个; 设备列表: {detail}")
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"Mega OS PCI 设备扫描通过: 共 {len(devices)} 个设备, 其中 x8 设备 {len(x8_devices)} 个; {detail}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"Mega OS PCI 设备扫描异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("Mega OS PCI 设备扫描")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)