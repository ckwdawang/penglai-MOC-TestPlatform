#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：CPU 信息检查（CPU_CHECK）
描述：通过SSH连接OS，执行 dmidecode -t processor 读取处理器信息
指令：dmidecode -t processor

PASS条件: Version / Current Speed / Core Count / Thread Count 四个字段齐全且非空
FAIL条件: 命令执行失败、输出为空、任一字段缺失或为空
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

CMD = "dmidecode -t processor"

VERSION_RE = re.compile(r"^\s*Version:\s*(.+?)\s*$", re.MULTILINE)
SPEED_RE = re.compile(r"^\s*Current Speed:\s*(.+?)\s*$", re.MULTILINE)
CORE_RE = re.compile(r"^\s*Core Count:\s*(\d+)", re.MULTILINE)
THREAD_RE = re.compile(r"^\s*Thread Count:\s*(\d+)", re.MULTILINE)


def run_test():
    """执行 CPU 信息检查"""
    logger.info("开始执行 CPU 信息检查")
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

        version = VERSION_RE.search(output)
        speed = SPEED_RE.search(output)
        core = CORE_RE.search(output)
        thread = THREAD_RE.search(output)

        missing = []
        if not version or not version.group(1).strip():
            missing.append("Version")
        if not speed or not speed.group(1).strip():
            missing.append("Current Speed")
        if not core or int(core.group(1)) < 1:
            missing.append("Core Count")
        if not thread or int(thread.group(1)) < 1:
            missing.append("Thread Count")
        if missing:
            fail_msg = f"CPU 字段缺失或为空: {missing}; 实际输出: {output[:400]}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        detail = (f"Version={version.group(1).strip()}, Current Speed={speed.group(1).strip()}, "
                  f"Core Count={core.group(1)}, Thread Count={thread.group(1)}")
        success_msg = f"CPU 信息检查通过: {detail}"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"CPU 信息检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("CPU 信息检查")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)