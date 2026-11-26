#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：SSD 固件升级（SSD_FW_UPDATE）
描述：通过SSH连接OS，依据当前固件版本与 187 Reported_Uncorrect 自动判断升级路径，
     使用 issdcm 工具刷写固件，并逐步校验固件版本与错误计数
参考：FCT1 测试计划 TEST_SET 9（SSD_FW_UPDATE）

升级路径（自动判断）:
  [Intel 盘 FW=N20xx]
      N2010121 -> 降级为 N2010112（N2010112_signed.bin）
  [XC31x 盘 FW=XC3111xx]
      FW=XC311120 & 187=0  -> 降级序列: XC31111A -> XC311102_XB4B10005
      FW=XC311120 & 187!=0 -> FAIL（计划要求 187=0 才继续）
      FW=XC31111A          -> 降级为 XC311102_XB4B10005
      FW=XC311102 & 187=0  -> 已是目标固件，跳过刷写
      FW=XC311102 & 187!=0 -> rework 序列: XC311120_XB4B10007 -> XC31111A -> XC311102_XB4B10005

PASS条件: 最终固件为 N2010112 / XC311102 且 187 Reported_Uncorrect = 0
FAIL条件: 刷写失败、任一步骤校验不满足、固件版本无法识别
超时:     刷写命令 120 秒，其余命令 30 秒（均可在 env 配置）
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_ssd_dev:       目标SSD设备（默认: /dev/sda）
  - os_ssd_tools_dir: 工具与固件文件目录（默认: /home/emadmin/Documents，文件已存在于OS）
  - os_issdcm_cmd:    issdcm 命令（默认: issdcm）
  - os_cmd_timeout:   普通命令超时秒数（默认: 30）
  - os_flash_timeout: 刷写命令超时秒数（默认: 120）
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

ISS_DCM_RPM = "issdcm-3.0.5-1.x86_64.rpm"

# 固件序列（bin 文件名 -> 期望固件）
FW_BIN_N2010112 = "N2010112_signed.bin"
FW_BIN_120 = "XC311120_XB4B10007_signed.bin"
FW_BIN_11A = "XC31111A_signed.bin"
FW_BIN_102 = "XC311102_XB4B10005_signed.bin"

FW_TARGET_INTEL = "N2010112"
FW_TARGET_XC = "XC311102"
FW_XC_120 = "XC311120"
FW_XC_11A = "XC31111A"
FW_XC_102 = "XC311102"

# smartctl 输出解析
FW_PATTERN = re.compile(r"Firmware Version:\s*([A-Za-z0-9]+)")
ATTR_187_PATTERN = re.compile(r"^\s*187\s+Reported_Uncorrect\s+.*\s(\d+)\s*$", re.MULTILINE)


def normalize_fw(fw):
    """固件版本号规范化：去空格转大写"""
    return "".join(ch for ch in str(fw).upper() if ch.isalnum())


def read_fw_state(ssh, dev, timeout):
    """读取固件版本与 187 Reported_Uncorrect，返回 (fw, count_187)"""
    res = ssh.run(f"smartctl -a {dev}", timeout=timeout)
    output = res.stdout or ""
    fw = FW_PATTERN.search(output)
    fw = normalize_fw(fw.group(1)) if fw else None
    attr187 = ATTR_187_PATTERN.search(output)
    count_187 = int(attr187.group(1)) if attr187 else 0
    return fw, count_187


def ensure_issdcm(ssh, tools_dir, cmd_timeout, issdcm_cmd):
    """检查 issdcm 是否已安装，未安装则执行 rpm -ivh"""
    logger.info("检查 issdcm 是否已安装")
    res = ssh.run(f"rpm -qa | grep issdcm", timeout=cmd_timeout)
    if (res.stdout or "").strip():
        logger.info(f"issdcm 已安装: {res.stdout.strip()}")
        return True, None

    logger.info("issdcm 未安装，开始安装")
    rpm_path = f"{tools_dir}/{ISS_DCM_RPM}"
    res = ssh.run(f"rpm -ivh {rpm_path}", timeout=cmd_timeout * 2)
    if res.returncode != 0:
        return False, f"rpm 安装失败 (returncode={res.returncode}): {res.stderr or '无输出'}"
    logger.info(f"issdcm 安装完成: {res.stdout.strip()[:200]}")
    return True, None


def flash_fw(ssh, tools_dir, bin_file, expected_fw, flash_timeout, cmd_timeout):
    """刷写固件并校验版本，返回 (ok, detail)"""
    logger.info(f"刷写固件: {bin_file} (期望: {expected_fw})")
    res = ssh.run(f"issdcm -drive_index 0 -firmware_update {tools_dir}/{bin_file}",
                  timeout=flash_timeout)
    if res.returncode != 0:
        return False, f"刷写命令失败 (returncode={res.returncode}): {(res.stderr or res.stdout or '无输出').strip()[:200]}"

    fw, _ = read_fw_state(ssh, DEV, cmd_timeout)
    if fw != expected_fw:
        return False, f"刷写后固件版本 {fw} != 期望 {expected_fw}"
    return True, f"固件已更新为 {fw}"


def run_test():
    """执行 SSD 固件升级测试"""
    logger.info("开始执行 SSD 固件升级测试")

    try:
        env = get_env_config()
        os_host = env.get("ssh_oshost", "192.168.1.110")
        os_user = env.get("ssh_osuser", "root")
        os_pass = env.get("ssh_ospass", "${ssh_ospass}")
        global DEV
        DEV = env.get("os_ssd_dev", "/dev/sda")
        tools_dir = env.get("os_ssd_tools_dir", "/home/emadmin/Documents")
        issdcm_cmd = env.get("os_issdcm_cmd", "issdcm")
        cmd_timeout = int(env.get("os_cmd_timeout", 30))
        flash_timeout = int(env.get("os_flash_timeout", 120))

        logger.info(f"连接OS: {os_user}@{os_host}")
        logger.info(f"目标设备: {DEV}, 工具目录: {tools_dir}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # ========== 1. 读取当前固件状态 ==========
        fw, count_187 = read_fw_state(ssh, DEV, cmd_timeout)
        if not fw:
            error_msg = f"无法从 smartctl 输出解析固件版本"
            logger.error(error_msg)
            ssh.close()
            return Result.ERROR, error_msg
        logger.info(f"当前固件: {fw}, 187 Reported_Uncorrect: {count_187}")

        # ========== 2. 安装/确认 issdcm ==========
        ok, msg = ensure_issdcm(ssh, tools_dir, cmd_timeout, issdcm_cmd)
        if not ok:
            logger.error(msg)
            ssh.close()
            return Result.FAIL, msg

        # 确认盘 Index（记录用，不判定）
        try:
            list_res = ssh.run(f"{issdcm_cmd} -drive_list", timeout=cmd_timeout)
            logger.info(f"issdcm drive_list: {(list_res.stdout or '').strip()[:300]}")
        except Exception as e:
            logger.warning(f"drive_list 执行失败（忽略）: {str(e)}")

        # ========== 3. 依据固件版本自动选择升级路径 ==========
        steps = []  # (ok, detail)

        if fw.startswith("N"):  # Intel 盘路径
            if fw == FW_TARGET_INTEL:
                steps.append((True, f"固件已是目标版本 {FW_TARGET_INTEL}，跳过刷写"))
            else:
                ok, detail = flash_fw(ssh, tools_dir, FW_BIN_N2010112, FW_TARGET_INTEL,
                                      flash_timeout, cmd_timeout)
                steps.append((ok, detail))
        elif fw.startswith("XC"):
            if fw == FW_XC_120:
                if count_187 != 0:
                    steps.append((False, f"FW={FW_XC_120} 但 187={count_187} != 0，按计划直接 FAIL"))
                else:
                    ok, detail = flash_fw(ssh, tools_dir, FW_BIN_11A, FW_XC_11A,
                                          flash_timeout, cmd_timeout)
                    steps.append((ok, detail))
                    ok, detail = flash_fw(ssh, tools_dir, FW_BIN_102, FW_TARGET_XC,
                                          flash_timeout, cmd_timeout)
                    steps.append((ok, detail))
            elif fw == FW_XC_11A:
                ok, detail = flash_fw(ssh, tools_dir, FW_BIN_102, FW_TARGET_XC,
                                      flash_timeout, cmd_timeout)
                steps.append((ok, detail))
            elif fw == FW_XC_102:
                if count_187 == 0:
                    steps.append((True, f"固件已是目标版本 {FW_TARGET_XC} 且 187=0，跳过刷写"))
                else:
                    ok, detail = flash_fw(ssh, tools_dir, FW_BIN_120, FW_XC_120,
                                          flash_timeout, cmd_timeout)
                    steps.append((ok, detail))
                    ok, detail = flash_fw(ssh, tools_dir, FW_BIN_11A, FW_XC_11A,
                                          flash_timeout, cmd_timeout)
                    steps.append((ok, detail))
                    ok, detail = flash_fw(ssh, tools_dir, FW_BIN_102, FW_TARGET_XC,
                                          flash_timeout, cmd_timeout)
                    steps.append((ok, detail))
            else:
                steps.append((False, f"无法识别的 XC 固件版本: {fw}"))
        else:
            steps.append((False, f"无法识别的固件版本: {fw}"))

        # ========== 4. 最终校验 ==========
        final_fw, final_187 = read_fw_state(ssh, DEV, cmd_timeout)
        ssh.close()

        expected_target = FW_TARGET_INTEL if final_fw and final_fw.startswith("N") else FW_TARGET_XC
        final_ok = (final_fw == expected_target and final_187 == 0)
        final_detail = f"最终固件: {final_fw}, 187 Reported_Uncorrect: {final_187}"
        steps.append((final_ok, final_detail))

        for ok, detail in steps:
            log = logger.info if ok else logger.error
            log(f"[步骤] {'PASS' if ok else 'FAIL'} | {detail}")

        if all(ok for ok, _ in steps):
            success_msg = f"SSD 固件升级全部通过: {final_detail}"
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = "SSD 固件升级未通过: " + "; ".join(
            f"{'OK' if ok else 'NG'}: {detail}" for ok, detail in steps
        )
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"SSD 固件升级测试异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("SSD 固件升级测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)