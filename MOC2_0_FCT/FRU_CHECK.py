#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：FRU 信息校验（FRU_CHECK）
描述：通过SSH连接OS，读取 CPU(FRU 0) 与 FPGA(FRU 1) 板卡的 FRU 信息并校验
指令：ipmitool fru print 0 / ipmitool fru print 1

判读规则（参考 FCT1 计划 TEST_SET 14 EXPECT VALUE）:
  必填字段（两个FRU均校验齐全且非空）:
    Chassis Part Number / Board Mfg Date / Board Mfg / Board Product /
    Product Manufacturer / Product Name / Product Version
  可选字段（存在则须非空，缺失只记录不影响判定）:
    Chassis Serial / Board Serial / Board Part Number /
    Product Part Number / Product Serial / Product Asset Tag

PASS条件: 两个 FRU 的必填字段均齐全且非空
FAIL条件: 命令执行失败、任一 FRU 必填字段缺失或为空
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

import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

# 必填字段（两个 FRU 均需存在且值非空）
REQUIRED_FIELDS = [
    "Chassis Part Number",
    "Board Mfg Date",
    "Board Mfg",
    "Board Product",
    "Product Manufacturer",
    "Product Name",
    "Product Version",
]
# 可选字段（存在则须非空，缺失不影响判定）
OPTIONAL_FIELDS = [
    "Chassis Serial",
    "Board Serial",
    "Board Part Number",
    "Product Part Number",
    "Product Serial",
    "Product Asset Tag",
]


def parse_fru_output(output):
    """
    解析 fru print 输出为 {字段名: 值}

    采用按行分割的方式，兼容字段名含空格、冒号前有多余空格、
    空值、特殊空白字符等情况，避免正则匹配不稳定。
    """
    fields = {}
    for line in output.splitlines():
        if ':' not in line:
            continue
        key, value = line.split(':', 1)
        key = key.strip()
        value = value.strip()
        if key:
            fields[key] = value
    return fields


def run_test():
    """执行 FRU 信息校验测试"""
    logger.info("开始执行 FRU 信息校验测试")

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

        all_pass = True
        summaries = []

        for fru_id, name in [(0, "CPU Board"), (1, "FPGA Board")]:
            logger.info(f"读取 FRU {fru_id} ({name})")
            res = ssh.run(f"ipmitool fru print {fru_id}", timeout=cmd_timeout)
            output = res.stdout or ""

            if res.returncode != 0 or not output.strip():
                detail = f"FRU {fru_id}({name}): 执行失败 (returncode={res.returncode}): {(res.stderr or '无输出')[:200]}"
                logger.error(detail)
                all_pass = False
                summaries.append(detail)
                continue

            fields = parse_fru_output(output)
            missing = [f for f in REQUIRED_FIELDS if f not in fields or not fields[f]]

            absent_optional = []
            for f in OPTIONAL_FIELDS:
                if f in fields and not fields[f]:
                    absent_optional.append(f)

            if missing:
                detail = f"FRU {fru_id}({name}): 必填字段缺失或为空 {missing}"
                logger.error(detail)
                all_pass = False
            else:
                detail = f"FRU {fru_id}({name}): 必填字段校验通过"
                logger.info(detail)
            if absent_optional:
                logger.warning(f"FRU {fru_id}({name}): 可选字段为空 {absent_optional}")
            summaries.append(detail)

        ssh.close()

        if all_pass:
            success_msg = f"FRU 信息校验通过: {'; '.join(summaries)}"
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = f"FRU 信息校验未通过: {'; '.join(summaries)}"
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"FRU 信息校验异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("FRU 信息校验测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)