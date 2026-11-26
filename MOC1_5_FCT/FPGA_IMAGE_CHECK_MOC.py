#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #14: FPGA_IMAGE_CHECK_MOC — FPGA 镜像版本检查"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from tool.i2c_utils import detect_fpga_i2c_bus, ensure_i2c_modules
from config.settings import get_env_config, env_require
from config.result import Result

ISC_TOOL = "/home/tool/isc_ipmitool"

RAW_HEAD = [
    "0x06 0x52 0x01 0xc0 0x00 0x08 0x03",
    "0x06 0x52 0x01 0xc0 0x00 0x0B 0x89",
    "0x06 0x52 0x01 0xc0 0x00 0x0B 0xa9",
    "0x06 0x52 0x01 0xc0 0x01 0x0A",
]
RAW_TAIL = [
    "0x06 0x52 0x01 0xc0 0x00 0x08 0x02",
    "0x06 0x52 0x01 0xc0 0x01 0x08",
]
I2C_SETS = [
    ("0x1", "0x01"), ("0x2", "0x02"), ("0x3", "0x00"),
    ("0x4", "0x00"), ("0x5", "0x00"), ("0x6", "0x00"),
]
I2C_GETS = ["0x11", "0x12", "0x13", "0x14"]


def _pick_raw_tool(ssh, timeout):
    """优先 isc_ipmitool(HECI), 缺失时回退 DUT 自带 ipmitool"""
    r = ssh.run(f"test -x {ISC_TOOL} && echo HAS_ISC || echo NO_ISC", timeout=timeout)
    if "HAS_ISC" in (r.stdout or ""):
        return f"{ISC_TOOL} -I heci"
    logger.info("FPGA_IMAGE_CHECK: /home/tool/isc_ipmitool 缺失, 回退 ipmitool")
    return "ipmitool"


def _run_raw(ssh, tool, args, timeout):
    cmd = f"{tool} raw {args}"
    r = ssh.run(cmd, timeout=timeout)
    out = (r.stdout or "").strip()
    if r.returncode != 0:
        err = (r.stderr or out or f"rc={r.returncode}").strip()
        logger.warning(f"FPGA_IMAGE_CHECK: {cmd} 读取失败: {err[:160]}")
        return "<ERR>"
    value = out or "<empty>"
    logger.info(f"FPGA_IMAGE_CHECK: {cmd} -> {value}")
    return value


def run_test():
    logger.info("FPGA_IMAGE_CHECK_MOC: 读取 FPGA 镜像版本")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        tool = _pick_raw_tool(ssh, timeout)
        logger.info(f"FPGA_IMAGE_CHECK: 使用工具 {tool}")

        raw_head_values = [_run_raw(ssh, tool, args, timeout) for args in RAW_HEAD]

        for error in ensure_i2c_modules(ssh, timeout=30):
            logger.warning(f"FPGA_IMAGE_CHECK: {error}")

        bus, raw, detail = detect_fpga_i2c_bus(ssh, timeout=timeout)
        if bus is None:
            logger.error("FPGA_IMAGE_CHECK: i2cdetect -l:\n" + (raw or "<empty>"))
            ssh.close()
            return Result.FAIL, f"未找到 FPGA i2c 适配器 ({detail}); i2cdetect -l: {raw or '<empty>'}"
        logger.info(f"FPGA_IMAGE_CHECK: FPGA i2c 总线 = i2c-{bus} ({detail})")

        setup_errors = []
        for reg, val in I2C_SETS:
            r = ssh.run(f"i2cset -f -y {bus} 0x60 {reg} {val}", timeout=timeout)
            if r.returncode != 0:
                error = f"i2cset {reg}={val}: {(r.stderr or '').strip()[:80]}"
                setup_errors.append(error)
                logger.warning(f"FPGA_IMAGE_CHECK: {error}")

        i2c_values = []
        for reg in I2C_GETS:
            r = ssh.run(f"i2cget -f -y {bus} 0x60 {reg}", timeout=timeout)
            out = (r.stdout or "").strip()
            if r.returncode != 0:
                value = "<ERR>"
                logger.warning(f"FPGA_IMAGE_CHECK: i2cget 0x60 {reg} 读取失败: {(r.stderr or out).strip()[:120]}")
            else:
                value = out or "<empty>"
                logger.info(f"FPGA_IMAGE_CHECK: i2cget 0x60 {reg} -> {value}")
            i2c_values.append(f"{reg}={value}")

        raw_tail_values = [_run_raw(ssh, tool, args, timeout) for args in RAW_TAIL]

        version_raw = raw_head_values[-1] if raw_head_values else "<ERR>"
        logger.info(f"FPGA_IMAGE_CHECK: raw 0x01 0x0A 版本值 = {version_raw}")
        logger.info("FPGA_IMAGE_CHECK: i2c 版本寄存器 = " + ", ".join(i2c_values))

        values = raw_head_values + raw_tail_values + i2c_values
        has_value = any(v not in ("<empty>", "<ERR>") and not v.endswith("=<ERR>") and not v.endswith("=<empty>") for v in values)
        if not has_value:
            ssh.close()
            return Result.FAIL, "FPGA 镜像读取失败：未获得任何有效值"

        message = (
            f"FPGA 镜像读取: raw_head={raw_head_values}; "
            f"raw_tail={raw_tail_values}; i2c={i2c_values}; "
            f"setup_errors={setup_errors[:3]}"
        )
        ssh.close()
        return Result.PASS, message
    except Exception as e:
        msg = f"FPGA_IMAGE_CHECK_MOC 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg


if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
