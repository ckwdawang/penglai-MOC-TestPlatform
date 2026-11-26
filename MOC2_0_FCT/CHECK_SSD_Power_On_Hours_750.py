#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：SSD 通电时间检查-早段（Power_On_Hours <= 750，FCT1 测试集7）
描述：通过SSH连接OS，枚举所有 ATA/SSD 设备，使用 smartctl 读取 SMART 属性，
     校验每个设备的 Power_On_Hours 是否满足上限要求（参考 FCT1 测试计划）
指令：
  1. lsscsi | grep ATA
  2. smartctl -a /dev/sdX   （对每个枚举到的设备执行）

PASS条件: 所有 ATA 设备的 Power_On_Hours <= 阈值（默认 750，可配置）
FAIL条件: 未发现 ATA 设备、smartctl 执行失败、解析不到 Power_On_Hours、
          或任一设备通电时间超过阈值（附各设备实际值）
超时:     单条命令 10 秒
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_ssd_poh_max_750: Power_On_Hours 上限（默认: 750，参考计划测试集7）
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

# 匹配 smartctl 属性表中的 Power_On_Hours 行（ID=9），取行末 RAW_VALUE
POH_PATTERN = re.compile(r"^\s*9\s+Power_On_Hours\s+.*\s(\d+)\s*$", re.MULTILINE)
# 匹配 lsscsi 输出中的 /dev/sdX 设备
DEVICE_PATTERN = re.compile(r"(\/dev\/sd[a-z]+)")


def run_test():
    """执行 SSD 通电时间检查测试"""
    logger.info("开始执行 SSD Power_On_Hours 检查测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        poh_max = int(env.get("os_ssd_poh_max_750", 750))
        cmd_timeout = int(env.get("os_cmd_timeout", 10))

        logger.info(f"连接OS: {os_user}@{os_host}")
        logger.info(f"Power_On_Hours 上限: {poh_max}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # ========== 步骤1: 枚举 ATA/SSD 设备 ==========
        result = ssh.run("lsscsi | grep ATA", timeout=cmd_timeout)
        lsscsi_out = (result.stdout or "").replace("\r", "")
        if result.returncode != 0 and not lsscsi_out.strip():
            error_msg = f"lsscsi 执行失败: {result.stderr or '无输出'}"
            logger.error(error_msg)
            ssh.close()
            return Result.FAIL, error_msg

        devices = sorted(set(DEVICE_PATTERN.findall(lsscsi_out)))
        if not devices:
            error_msg = "未发现 ATA/SSD 设备: lsscsi 输出为空或未匹配到 /dev/sdX"
            logger.error(error_msg)
            logger.warning(f"lsscsi 输出: {(lsscsi_out or result.stderr or '').strip()}")
            ssh.close()
            return Result.FAIL, error_msg
        logger.info(f"枚举到 ATA 设备: {devices}")

        # ========== 步骤2: 逐设备读取 Power_On_Hours ==========
        all_results = []
        overall_pass = True

        for dev in devices:
            logger.info(f"检查设备 {dev}")
            try:
                res = ssh.run(f"smartctl -a {dev}", timeout=cmd_timeout)
                output = (res.stdout or "").replace("\r", "")
                stderr = res.stderr or ""

                if res.returncode != 0 and not POH_PATTERN.search(output):
                    logger.error(f"{dev}: smartctl 执行失败 (returncode={res.returncode}): {stderr.strip()[:200]}")
                    all_results.append({"dev": dev, "poh": None, "detail": f"smartctl 执行失败: {stderr.strip()[:200] or '无输出'}"})
                    overall_pass = False
                    continue

                match = POH_PATTERN.search(output)
                if not match:
                    logger.error(f"{dev}: 未解析到 Power_On_Hours 属性")
                    all_results.append({"dev": dev, "poh": None, "detail": "未解析到 Power_On_Hours 属性"})
                    overall_pass = False
                    continue

                poh = int(match.group(1))
                if poh > poh_max:
                    logger.error(f"{dev}: Power_On_Hours={poh} 超过上限 {poh_max}")
                    all_results.append({"dev": dev, "poh": poh, "detail": f"POH={poh} > {poh_max}"})
                    overall_pass = False
                else:
                    logger.info(f"{dev}: Power_On_Hours={poh} 正常 (<= {poh_max})")
                    all_results.append({"dev": dev, "poh": poh, "detail": f"POH={poh} <= {poh_max}"})
            except Exception as e:
                logger.error(f"{dev}: 检查异常: {str(e)}")
                all_results.append({"dev": dev, "poh": None, "detail": f"异常: {str(e)}"})
                overall_pass = False

        ssh.close()

        # ========== 汇总 ==========
        detail_str = "; ".join(
            f"{r['dev']}: {r['detail']}" for r in all_results
        )

        if overall_pass:
            success_msg = f"SSD Power_On_Hours 检查通过: {detail_str}"
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = f"SSD Power_On_Hours 检查未通过: {detail_str}"
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"SSD Power_On_Hours 检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("SSD Power_On_Hours 检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)