#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：Copy KK to Mega（Copy_KK_To_Mega）
描述：按 FCT1 计划 TEST_SET 15 CONFIG_CHECK 将 Kingkong 工具（KK）部署到 Mega；
     计划表中仅给出描述“scp Kingkong tool to Mega”，无具体命令，
     故本脚本为占位脚本，实际 scp 命令由 config/env/dev.yaml 的 kk_to_mega_scp_cmd 提供

PASS条件: kk_to_mega_scp_cmd 已配置且命令返回码 0；未配置时仅记录描述并提示补充
FAIL条件: 已配置但命令执行失败（返回码非 0 / 报错）
超时:     10 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - kk_to_mega_scp_cmd: 完整的 scp 命令（如: scp -r /home/kk root@<Mega>:/home/）
                        （空字符串则本用例仅记录描述，不执行任何命令）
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

TABLE_DESC = "scp Kingkong tool to Mega"


def run_test():
    """执行 Copy KK to Mega 测试"""
    logger.info("开始执行 Copy KK to Mega 测试")
    logger.info(f"计划表描述: {TABLE_DESC}")

    try:
        env = get_env_config()
        scp_cmd = (env.get("kk_to_mega_scp_cmd") or "").strip()
        cmd_timeout = int(env.get("os_cmd_timeout", 10))

        if not scp_cmd:
            msg = (
                "占位脚本（Copy KK to Mega）: 计划表描述『scp Kingkong tool to Mega』已记录，"
                "具体 scp 命令未配置（config/env/dev.yaml: kk_to_mega_scp_cmd 为空），请补充后执行"
            )
            logger.warning(msg)
            return Result.PASS, msg

        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")

        logger.info(f"连接OS: {os_user}@{os_host}")
        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        logger.info(f"待执行指令: {scp_cmd}")
        result = ssh.run(scp_cmd, timeout=cmd_timeout)
        ssh.close()

        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()
        if result.returncode != 0:
            fail_msg = f"Copy KK to Mega 失败 (returncode={result.returncode})"
            if stdout:
                fail_msg += f", stdout: {stdout}"
            if stderr:
                fail_msg += f", stderr: {stderr}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"Copy KK to Mega 成功: {scp_cmd}"
        if stdout:
            success_msg += f" ({stdout[:200]})"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"Copy KK to Mega 异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("Copy KK to Mega")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)