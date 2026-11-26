#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：内存信息检查（MEMORY_CHECK）
描述：通过SSH连接OS，执行 dmidecode -t memory 读取内存信息；
     检查两条（及以上）内存条的 Manufacturer（Vendor）与 Part Number（PN）是否相同，
     并记录每条内存的 Serial Number
指令：dmidecode -t memory

PASS条件: 至少 2 条已安装内存（Size > 0），各内存 Manufacturer 与 Part Number
          均一致且非空，且 Maximum Capacity 字段存在
FAIL条件: 命令执行失败、输出为空、已安装内存少于 2 条、
          任一内存 Manufacturer/Part Number 为空或不一致、Maximum Capacity 缺失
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

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

CMD = "dmidecode -t memory"

MAX_CAP_RE = re.compile(r"^\s*Maximum Capacity:\s*(.+?)\s*$", re.MULTILINE)
# 每个 Memory Device 块：从 "Memory Device" 到下一个空行后的新 Handle 或结束
BLOCK_RE = re.compile(r"Memory Device(.*?)(?=\n\s*\n|$)", re.DOTALL)
SIZE_RE = re.compile(r"^\s*Size:\s*(\d+)\s*MB", re.MULTILINE)
LOCATOR_RE = re.compile(r"^\s*Locator:\s*(.+?)\s*$", re.MULTILINE)
MANU_RE = re.compile(r"^\s*Manufacturer:\s*(.+?)\s*$", re.MULTILINE)
SN_RE = re.compile(r"^\s*Serial Number:\s*(.+?)\s*$", re.MULTILINE)
PN_RE = re.compile(r"^\s*Part Number:\s*(.+?)\s*$", re.MULTILINE)


def run_test():
    """执行内存信息检查"""
    logger.info("开始执行内存信息检查")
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

        if not MAX_CAP_RE.search(output):
            logger.error(f"Maximum Capacity 字段缺失; 实际输出: {output[:400]}")
            return Result.FAIL, "Maximum Capacity 字段缺失"

        # 解析各 Memory Device 块，仅统计已安装内存（Size 为 MB 数值）
        modules = []
        for block in BLOCK_RE.finditer(output):
            size_m = SIZE_RE.search(block.group(1))
            if not size_m:
                continue
            modules.append({
                "locator": (LOCATOR_RE.search(block.group(1)).group(1).strip()
                            if LOCATOR_RE.search(block.group(1)) else ""),
                "manufacturer": (MANU_RE.search(block.group(1)).group(1).strip()
                                 if MANU_RE.search(block.group(1)) else ""),
                "sn": (SN_RE.search(block.group(1)).group(1).strip()
                       if SN_RE.search(block.group(1)) else ""),
                "pn": (PN_RE.search(block.group(1)).group(1).strip()
                       if PN_RE.search(block.group(1)) else ""),
                "size_mb": int(size_m.group(1)),
            })

        if len(modules) < 2:
            fail_msg = f"已安装内存少于 2 条: {len(modules)} 条; 实际输出: {output[:400]}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        bad = [m for m in modules if not m["manufacturer"] or not m["pn"]]
        if bad:
            fail_msg = f"存在 Manufacturer/Part Number 为空的模块: {bad}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        manufacturers = {m["manufacturer"] for m in modules}
        pns = {m["pn"] for m in modules}
        if len(manufacturers) != 1 or len(pns) != 1:
            fail_msg = (f"各内存 Manufacturer/Part Number 不一致: "
                        f"Manufacturers={manufacturers}, PartNumbers={pns}")
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        sn_list = "; ".join(f"{m['locator']}={m['sn']}" for m in modules)
        detail = (f"{len(modules)} 条内存: Manufacturer={modules[0]['manufacturer']}, "
                  f"Part Number={modules[0]['pn']}（全部一致）; SN: {sn_list}")
        success_msg = f"内存信息检查通过: {detail}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"内存信息检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("内存信息检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)