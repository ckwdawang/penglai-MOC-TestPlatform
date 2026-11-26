#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #17: IE_SEND_TEMP_TO_CPLD — 检查温度传感器信息"""
import re
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

# 传感器名 → (yaml 基线 key 前缀, 是否必须校验)
# 基线 key: xxx_temp_max / xxx_temp_min
SENSOR_MAP = {
    "CPU0 Temp":      ("cpu",    True),
    "FPGA Temp":      ("fpga",   True),
    "CPU0 DIMM0 Temp": ("dimm0", True),
    "CPU0 DIMM1 Temp": ("dimm1", True),
    "MELX Temp":      ("melx",   False),
    "CPU0 Margin":    (None,     False),
}


def _parse_sdr_temp(output):
    """解析 ipmitool sdr type Temperature 输出, 返回 {sensor_name: temp_int}"""
    temps = {}
    for line in output.strip().splitlines():
        # 格式: "CPU0 Temp        | 74h | ok  |  3.1 | 34 degrees C"
        m = re.match(r"^(.+?)\s*\|.+\|\s*ok\s*\|.+\|\s*(-?\d+)\s*degrees C", line)
        if m:
            name = m.group(1).strip()
            temp = int(m.group(2))
            temps[name] = temp
    return temps


def run_test():
    logger.info("IE_SEND_TEMP_TO_CPLD: 检查温度传感器信息")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()

        result = ssh.run("ipmitool sdr type Temperature", timeout=timeout)
        output = result.stdout or ""
        if result.returncode != 0 or not output.strip():
            ssh.close()
            return Result.FAIL, f"ipmitool 温度读取失败: {result.stderr or '无输出'}"
        ssh.close()

        temps = _parse_sdr_temp(output)
        if not temps:
            return Result.FAIL, f"未解析到温度数据: {output.strip()[:200]}"

        lines = []
        fail_count = 0
        for sensor, (prefix, required) in SENSOR_MAP.items():
            if sensor not in temps:
                if required:
                    lines.append(f"  {sensor}: 未检测到 (必需)")
                    fail_count += 1
                continue
            temp = temps[sensor]
            if prefix:
                t_max = int(env.get(f"{prefix}_temp_max", 90))
                t_min = int(env.get(f"{prefix}_temp_min", 10))
                ok = t_min <= temp <= t_max
                status = "PASS" if ok else "FAIL"
                if not ok:
                    fail_count += 1
                lines.append(f"  {sensor}: {temp}°C  (期望: {t_min}-{t_max}°C) → {status}")
            else:
                lines.append(f"  {sensor}: {temp}°C  (参考值)")

        summary = "\n".join(lines)
        logger.info(f"温度传感器检查:\n{summary}")

        if fail_count > 0:
            return Result.FAIL, f"温度检查异常 {fail_count} 项:\n{summary}"
        return Result.PASS, f"温度检查通过:\n{summary}"
    except Exception as e:
        msg = f"IE_SEND_TEMP_TO_CPLD 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg


if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
