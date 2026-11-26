#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：FPGA Chip ID 检查（FPGA_Chip_ID_Check）
描述：通过SSH连接OS，使用 DUT 上的 moc_i2c_st.sh 读取 Mega 卡 FPGA Chip ID 信息
指令（来自计划表）:
  1. /home/kk/kingkong_3.6.34-48/tools/Moc2/mocv2et_new/test_script/moc_i2c_st.sh r 0 244  （读 Chip ID 63:32）
  2. /home/kk/kingkong_3.6.34-48/tools/Moc2/mocv2et_new/test_script/moc_i2c_st.sh r 0 240  （读 Chip ID 31:0）

输出格式: val=0x01    deaddead
其中 val= 后的 hex bytes 为 Chip ID 的一部分。

PASS条件: 两条命令均执行成功（返回码 0）且输出中包含有效数据
FAIL条件: 任一命令失败、输出为空、无有效数据返回
超时:     10 秒（可用 os_cmd_timeout 覆盖）
重试:     0次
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

I2C_ST_DIR = "/home/kk/kingkong_3.6.34-48/tools/Moc2/mocv2et_new/test_script"
I2C_ST_SH = f"{I2C_ST_DIR}/moc_i2c_st.sh"

READ_CMDS = [
    ("r 0 244", "63:32"),
    ("r 0 240", "31:0"),
]

# 匹配 val= 后面的 hex 数据（如 val=0x01    deaddead 中的 deaddead）
DATA_RE = re.compile(r"val=\S+\s+(\S+)")


def run_test():
    """执行 FPGA Chip ID 检查"""
    logger.info("开始执行 FPGA Chip ID 检查")
    logger.info(f"脚本路径: {I2C_ST_SH}")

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

        chip_id_parts = []
        failures = []

        for args, label in READ_CMDS:
            cmd = f"cd {I2C_ST_DIR} && ./moc_i2c_st.sh {args}"
            logger.info(f"待执行指令: {cmd}（读 Chip ID {label}）")

            result = ssh.run(cmd, timeout=cmd_timeout)
            stdout = result.stdout or ""
            stderr = result.stderr or ""
            logger.info(f"返回: rc={result.returncode}, stdout={stdout[:200]}")

            if result.returncode != 0:
                failures.append(
                    f"命令失败 (returncode={result.returncode}), "
                    f"读 {label}: {(stderr or stdout or '无输出')[:300]}"
                )
                continue

            m = DATA_RE.search(stdout)
            hex_data = m.group(1) if m else ""
            if not hex_data:
                failures.append(
                    f"读 {label} 无有效数据: stdout={stdout[:200]}"
                )
                continue

            chip_id_parts.append(hex_data)

        ssh.close()

        if failures:
            fail_msg = "FPGA Chip ID 读取失败: " + " | ".join(failures)
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        chip_id = "".join(chip_id_parts)
        success_msg = f"FPGA Chip ID 检查通过: Chip ID = {chip_id}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"FPGA Chip ID 检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("FPGA Chip ID 检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)
