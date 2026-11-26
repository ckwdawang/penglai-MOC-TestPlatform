#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：传感器温度检查（SENSOR_TEMP_CHECK）
描述：通过SSH连接OS，执行两条命令读取传感器温度：
     1. ipmitool alioem getsensorvalue  — 读取各传感器温度/电压值
     2. ipmitool sdr | grep Temp        — 读取 SDR 标准温度传感器
     两条命令的输出分别校验，任一失败则整体 FAIL

传感器范围（来自计划表 DESCRIPTION&EXPECT VALUE）:
  CPU Temperature           10 ~ 83 度
  CPU margin temperature    10 ~ 83 度
  Inlet temperature         < 60 度
  Outlet temperature        < 65 度
  Memory temperature        10 ~ 75 度（可多条）
  其余（功耗/电压等）       仅校验有返回且数值有效

PASS条件: 两条命令均执行成功且所有温度值在范围内
FAIL条件: 任一命令执行失败/输出为空、任一传感器段缺失/数值无效、带范围段超出范围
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

CMD = "ipmitool alioem getsensorvalue"
CMD_SDR = "ipmitool sdr | grep Temp"

# 段名关键字 -> (下限, 上限)；None 表示无范围仅需数值有效
SECTIONS = [
    ("CPU Temperature", (10, 83)),
    ("CPU margin temperature", (10, 83)),
    ("Inlet temperature", (None, 60)),
    ("Outlet temperature", (None, 65)),
    ("Memory temperature", (10, 75)),
    ("System power consumption", None),
    ("Node input 12V voltage", None),
    ("RTC Battery voltage", None),
]

VALUE_RE = re.compile(r"^\s*\d+\s*:\s*([0-9.]+)", re.MULTILINE)

# SDR 输出格式: 传感器名 | 温度值 | 状态 | 范围
SDR_LINE_RE = re.compile(r"^\s*([^|]+)\|\s*([^|]+)\|\s*(\S+)\s*(.*)", re.MULTILINE)
SDR_RANGE_RE = re.compile(r"(\d+)\s*~\s*(\d+)")       # 10~83
SDR_LT_RE = re.compile(r"<\s*(\d+)")                   # < 60


def parse_sdr_output(output):
    """解析 ipmitool sdr | grep Temp 输出，返回 [(传感器名, 温度值, 状态, 下限, 上限), ...]"""
    results = []
    for m in SDR_LINE_RE.finditer(output):
        name = m.group(1).strip()
        val_str = m.group(2).strip()
        status = m.group(3).strip()
        range_str = m.group(4).strip()

        # 跳过无读数的传感器
        if "no reading" in val_str or "ns" in status:
            continue
        try:
            val = float(re.sub(r"[^\d.]", "", val_str))
        except (ValueError, TypeError):
            continue

        lo, hi = None, None
        rm = SDR_RANGE_RE.search(range_str)
        if rm:
            lo, hi = int(rm.group(1)), int(rm.group(2))
        else:
            lm = SDR_LT_RE.search(range_str)
            if lm:
                hi = int(lm.group(1))

        results.append((name, val, status, lo, hi))
    return results


def check_alioem_output(output):
    """校验 alioem getsensorvalue 输出，返回错误信息或 None"""
    missing_sections = []
    out_of_range = []
    details = []

    # 按连续 >=3 个 = 号分段，每段头部匹配段名
    parts = re.split(r"\n={3,}", output)
    section_map = {}
    for part in parts:
        part = part.strip()
        if not part:
            continue
        header = part.split("\n", 1)[0].strip()
        for keyword, _ in SECTIONS:
            if keyword in header:
                values = [float(v) for v in VALUE_RE.findall(part)]
                if values:
                    section_map[keyword] = values
                break

    for keyword, limits in SECTIONS:
        values = section_map.get(keyword)
        if not values:
            missing_sections.append(keyword)
            continue
        if not all(v > 0 for v in values):
            out_of_range.append(f"{keyword} 存在无效数值（<=0）: {values}")
            continue
        if limits is not None:
            lo, hi = limits
            for v in values:
                if (lo is not None and v < lo) or (hi is not None and v > hi):
                    out_of_range.append(
                        f"{keyword} 值 {v} 超出范围 [{'%s' % lo if lo is not None else '-∞'}"
                        f", {'%s' % hi if hi is not None else '+∞'}]: {values}")
        details.append(f"{keyword}: {values}")

    if missing_sections:
        return f"传感器段缺失或无有效数值: {missing_sections}"
    if out_of_range:
        return "传感器值超出范围: " + " | ".join(out_of_range)
    logger.info(f"alioem 校验通过: " + "; ".join(details))
    return None


def check_sdr_output(output):
    """校验 ipmitool sdr | grep Temp 输出，返回错误信息或 None"""
    sdr_results = parse_sdr_output(output)
    if not sdr_results:
        return "sdr 温度传感器无有效数据"

    out_of_range = []
    details = []
    for name, val, status, lo, hi in sdr_results:
        if lo is not None and val < lo:
            out_of_range.append(f"{name}={val}°C < {lo}")
        elif hi is not None and val > hi:
            out_of_range.append(f"{name}={val}°C > {hi}")
        details.append(f"{name}={val}°C")

    if out_of_range:
        return "sdr 温度超范围: " + "; ".join(out_of_range)
    logger.info(f"sdr 校验通过: " + "; ".join(details))
    return None


def run_test():
    """执行传感器温度检查"""
    logger.info("开始执行传感器温度检查")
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
        output = result.stdout or ""
        if result.returncode != 0 or not output.strip():
            ssh.close()
            error_msg = f"命令执行失败 (returncode={result.returncode}): {result.stderr or '无输出'}"
            logger.error(error_msg)
            return Result.FAIL, error_msg

        # 统一清理 \r，避免 SSH 输出干扰正则
        output = output.replace("\r", "")

        # ========== 第二条命令: ipmitool sdr | grep Temp ==========
        result_sdr = ssh.run(CMD_SDR, timeout=cmd_timeout)
        ssh.close()
        sdr_output = (result_sdr.stdout or "").replace("\r", "")
        sdr_failed = result_sdr.returncode != 0 or not sdr_output.strip()

        # ========== 校验 alioem getsensorvalue ==========
        alioem_err = check_alioem_output(output)

        # ========== 校验 sdr grep Temp ==========
        sdr_err = check_sdr_output(sdr_output) if not sdr_failed else "ipmitool sdr | grep Temp 执行失败或无输出"

        # ========== 汇总结果 ==========
        errors = []
        if alioem_err:
            errors.append(f"alioem: {alioem_err}")
        if sdr_err:
            errors.append(f"sdr: {sdr_err}")

        if errors:
            fail_msg = "; ".join(errors)
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        # 两条命令均通过
        success_msg = "传感器温度检查通过（alioem + sdr）"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"传感器温度检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("传感器温度检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)