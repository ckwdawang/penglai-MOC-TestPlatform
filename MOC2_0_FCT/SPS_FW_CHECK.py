#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：SPS 固件版本检查（SPS_FW_CHECK）
描述：通过SSH连接OS，从服务器拉取 SPS 工具包并执行 spsInfoLinux64，
     检查 ME 信息中 SPS Image FW 版本（参考 FCT1 计划 TEST_SET 13）
指令：
  1. scp emadmin@192.168.1.254:/home/tools/sps_e5_03.01.03.023.0_wbg_rel.zip .
  2. unzip -o sps_e5_03.01.03.023.0_wbg_rel.zip
  3. ./spsInfoLinux64

PASS条件: 输出中包含 "SPS Image FW version: 3.0.3.59 (Recovery)" 与
          "3.0.3.59 (Operational)"（期望版本可配置）
FAIL条件: 拉取/解压/执行失败、输出中无 SPS Image FW version 或版本不匹配
超时:     拉取/解压 30 秒，执行 11 秒
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - sps_scp_host: 工具服务器IP（默认: 192.168.1.254）
  - sps_scp_user: 工具服务器账号（默认: emadmin）
  - sps_scp_pass: 工具服务器密码（暂留空，填入后脚本用 sshpass 自动认证；
                  留空时请保证 OS 与服务器已配置免密）
  - sps_zip_name: 工具包文件名（默认: sps_e5_03.01.03.023.0_wbg_rel.zip）
  - sps_expected_fw: 期望 SPS 固件版本（默认: 3.0.3.59）
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from config.settings import get_env_config
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

SPS_PATTERN = re.compile(r"SPS Image FW version:\s*([\d.]+)\s*\(Recovery\)\s*,\s*([\d.]+)\s*\(Operational\)")


def run_test():
    """执行 SPS 固件版本检查测试"""
    logger.info("开始执行 SPS 固件版本检查测试")

    try:
        env = get_env_config()
        os_host = env.get("ssh_oshost", "192.168.1.110")
        os_user = env.get("ssh_osuser", "root")
        os_pass = env.get("ssh_ospass", "${ssh_ospass}")
        sps_host = env.get("sps_scp_host", "192.168.1.254")
        sps_user = env.get("sps_scp_user", "emadmin")
        sps_pwd = env.get("sps_scp_pass", "")
        zip_name = env.get("sps_zip_name", "sps_e5_03.01.03.023.0_wbg_rel.zip")
        expected_fw = env.get("sps_expected_fw", "3.0.3.59")

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # 1. 拉取工具包（有密码则用 sshpass，无密码则依赖免密）
        scp_auth = f"sshpass -p '{sps_pwd}' " if sps_pwd else ""
        scp_cmd = (f"cd ~ && {scp_auth}scp {sps_user}@{sps_host}:/home/tools/{zip_name} .")
        logger.info(f"执行: {scp_cmd}")
        res = ssh.run(scp_cmd, timeout=30)
        if res.returncode != 0:
            hint = "（如服务器需密码认证，请在 dev.yaml 配置 sps_scp_pass，并要求 OS 已安装 sshpass）"
            fail_msg = f"scp 拉取失败 (returncode={res.returncode}): {(res.stderr or res.stdout or '无输出')[:200]} {hint}"
            logger.error(fail_msg)
            ssh.close()
            return Result.FAIL, fail_msg
        logger.info(f"scp 拉取成功: {zip_name}")

        # 2. 解压
        res = ssh.run(f"cd ~ && unzip -o {zip_name}", timeout=30)
        if res.returncode != 0:
            fail_msg = f"unzip 失败 (returncode={res.returncode}): {(res.stderr or res.stdout or '无输出')[:200]}"
            logger.error(fail_msg)
            ssh.close()
            return Result.FAIL, fail_msg
        logger.info("解压完成")

        # 3. 执行 spsInfoLinux64
        res = ssh.run("cd ~ && ./spsInfoLinux64", timeout=11)
        ssh.close()

        output = res.stdout or ""
        if res.returncode != 0 or not output.strip():
            fail_msg = f"spsInfoLinux64 执行失败 (returncode={res.returncode}): {(res.stderr or '无输出')[:200]}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        match = SPS_PATTERN.search(output)
        if not match:
            fail_msg = f"输出中未找到 SPS Image FW version: {output[:400]}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        recovery, operational = match.group(1), match.group(2)
        if recovery != expected_fw or operational != expected_fw:
            fail_msg = f"SPS 固件版本不匹配: Recovery={recovery}, Operational={operational}, 期望 {expected_fw}"
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = f"SPS 固件检查通过: SPS Image FW version {expected_fw} (Recovery), {expected_fw} (Operational)"
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"SPS 固件版本检查异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("SPS 固件版本检查测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)