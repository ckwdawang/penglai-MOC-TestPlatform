#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：MAC地址校验与更新（4-2）
描述：通过SSH连接OS，先读取NVM中nic=2、nic=3的MAC地址，
     校验是否与期望MAC一致：
       - 一致 → PASS（无需写入，BIOS刷写后MAC未丢失）
       - 不一致 → 先擦除NVM，再写入期望MAC，写入后再次校验

期望MAC:
  nic=2 → 00E0EC888B4E
  nic=3 → 00E0EC888B4F

PASS条件: 两个NIC的NVM MAC均与期望值一致（无论是否经过擦除+写入）
FAIL条件: 擦除/写入后仍不一致，或擦除/写入过程出错
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

EEUPDATE_CMD = "/usr/bin/eeupdate64e"
CMD_TIMEOUT = 10

NIC_MAC_PAIRS = [
    (2, "00E0EC888B4E"),
    (3, "00E0EC888B4F"),
]

MAC_DUMP_RE = re.compile(r"^\s*\d+:\s*LAN MAC Address is\s+([0-9A-Fa-f]{12})", re.MULTILINE)


def read_nvm_mac(ssh, nic_num):
    """读取指定NIC的NVM MAC地址，返回12位大写十六进制字符串，失败返回None"""
    cmd = f"{EEUPDATE_CMD} /nic={nic_num} /mac_dump"
    try:
        result = ssh.run(cmd, timeout=CMD_TIMEOUT)
        output = result.stdout or ""
        m = MAC_DUMP_RE.search(output)
        if m:
            return m.group(1).upper()
    except Exception as e:
        logger.warning(f"读取 nic={nic_num} NVM MAC 异常: {e}")
    return None


def erase_nvm(ssh, nic_num):
    """擦除指定NIC的NVM，返回是否成功"""
    cmd = f"{EEUPDATE_CMD} /nic={nic_num} /erase"
    try:
        result = ssh.run(cmd, timeout=CMD_TIMEOUT)
        output = (result.stdout or "").lower()
        if "fail" in output or result.returncode != 0:
            logger.error(f"nic={nic_num} NVM擦除失败: {result.stdout}")
            return False
        logger.info(f"nic={nic_num} NVM擦除成功")
        return True
    except Exception as e:
        logger.error(f"nic={nic_num} NVM擦除异常: {e}")
        return False


def write_nvm_mac(ssh, nic_num, mac_hex):
    """写入MAC到指定NIC的NVM，返回是否成功"""
    cmd = f"{EEUPDATE_CMD} /nic={nic_num} /mac={mac_hex}"
    try:
        result = ssh.run(cmd, timeout=CMD_TIMEOUT)
        output = (result.stdout or "").lower()
        if "fail" in output or result.returncode != 0:
            logger.error(f"nic={nic_num} MAC写入失败: {result.stdout}")
            return False
        logger.info(f"nic={nic_num} MAC写入成功")
        return True
    except Exception as e:
        logger.error(f"nic={nic_num} MAC写入异常: {e}")
        return False


def run_test():
    """执行MAC地址校验与更新测试"""
    logger.info("开始执行MAC地址校验与更新测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")

        logger.info(f"连接OS: {os_user}@{os_host}")
        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        results = []

        for nic_num, expected_mac in NIC_MAC_PAIRS:
            logger.info(f"[nic={nic_num}] 期望MAC: {expected_mac}")

            # 1) 读取NVM当前MAC
            current_mac = read_nvm_mac(ssh, nic_num)
            logger.info(f"[nic={nic_num}] NVM MAC: {current_mac or '读取失败'}")

            if current_mac == expected_mac:
                logger.info(f"[nic={nic_num}] MAC已存在且匹配，无需擦除写入 → PASS")
                results.append({
                    "nic": nic_num, "expected": expected_mac,
                    "actual": current_mac, "status": "PASS",
                    "detail": "NVM MAC已存在，跳过擦除写入",
                })
                continue

            # 2) MAC不匹配，先擦除再写入
            logger.info(f"[nic={nic_num}] NVM MAC不匹配，先擦除再写入 {expected_mac}")

            erase_ok = erase_nvm(ssh, nic_num)
            if not erase_ok:
                logger.warning(f"[nic={nic_num}] 擦除失败，尝试继续写入")

            write_ok = write_nvm_mac(ssh, nic_num, expected_mac)

            # 3) 写入后再次读取校验
            verify_mac = read_nvm_mac(ssh, nic_num)
            logger.info(f"[nic={nic_num}] 写入后NVM MAC: {verify_mac or '读取失败'}")

            if verify_mac == expected_mac:
                logger.info(f"[nic={nic_num}] 写入成功并校验通过 → PASS")
                results.append({
                    "nic": nic_num, "expected": expected_mac,
                    "actual": verify_mac, "status": "PASS",
                    "detail": f"擦除+写入成功 (原MAC: {current_mac})",
                })
            else:
                logger.error(f"[nic={nic_num}] 写入后校验失败 → FAIL")
                results.append({
                    "nic": nic_num, "expected": expected_mac,
                    "actual": verify_mac, "status": "FAIL",
                    "detail": f"写入后MAC仍不匹配 (期望: {expected_mac}, 实际: {verify_mac})",
                })

        ssh.close()

        # 汇总
        for r in results:
            logger.info(f"[结果] nic={r['nic']} {r['status']} | 期望={r['expected']} 实际={r['actual']} | {r['detail']}")

        all_pass = all(r["status"] == "PASS" for r in results)
        if all_pass:
            msg = f"MAC地址校验通过 ({len(results)}/{len(results)})"
            logger.info(msg)
            return Result.PASS, msg
        else:
            failed = [r for r in results if r["status"] != "PASS"]
            msg = f"MAC地址校验失败: nic={[r['nic'] for r in failed]}"
            logger.error(msg)
            return Result.FAIL, msg

    except Exception as e:
        error_msg = f"MAC地址校验测试异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("MAC地址校验与更新测试 (4-2)")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
