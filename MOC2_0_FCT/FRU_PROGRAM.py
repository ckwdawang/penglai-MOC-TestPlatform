#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：FRU 信息编程（FRU_PROGRAM）
描述：通过SSH连接OS，将 VPD 信息写入 CPU(FRU 0) 与 FPGA(FRU 1) 板卡
     的 FRU 各字段（参考 FCT1 计划 TEST_SET 14）
指令：ipmitool fru edit <fruid> field <section> <index> "<value>"

变量来源: $CPU_SN / $Board_PN / $Prod_PN / $Prod_asset_tag_num / $FPGA_SN /
         $FPGA_BPN / $FPGA_PPN 从 config/env/dev.yaml 读取（前段流程录入后填入）
         未配置的字段跳过并记录；定义字段执行失败则判 FAIL

PASS条件: 所有已配置字段的 fru edit 命令返回码 0 且输出不含 "Field not found"
FAIL条件: 任一已配置字段的执行结果失败（返回码非0 或 Field not found）
超时:     单条命令 10 秒（可用 os_cmd_timeout 覆盖）
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
  - cpu_sn:            CPU 板序列号（$CPU_SN）
  - board_pn:          CPU 板料号（$Board_PN）
  - prod_pn:           产品料号（$Prod_PN）
  - prod_asset_tag:    产品资产标签号（$Prod_asset_tag_num）
  - fpga_sn:           FPGA 板序列号（$FPGA_SN）
  - fpga_bpn:          FPGA 板料号（$FPGA_BPN）
  - fpga_ppn:          FPGA 产品料号（$FPGA_PPN）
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

# FRU 字段定义: (fru_id, section, index, value_key)
# value_key 为 None 表示固定值文本，否则为 dev.yaml 配置键名
FRU_FIELDS = [
    # CPU Board (FRU 0)
    (0, "c", 0, "J44"),
    (0, "c", 1, "cpu_sn"),
    (0, "b", 0, "Huaqin"),
    (0, "b", 1, "CPU Board"),
    (0, "b", 2, "cpu_sn"),
    (0, "b", 3, "board_pn"),
    (0, "p", 0, "Huaqin"),
    (0, "p", 1, "CustomMoC-MD2-42-25G"),
    (0, "p", 2, "prod_pn"),
    (0, "p", 3, "EVT"),
    (0, "p", 4, "cpu_sn"),
    (0, "p", 5, "prod_asset_tag"),
    # FPGA Board (FRU 1)
    (1, "c", 0, "J44"),
    (1, "c", 1, "fpga_sn"),
    (1, "b", 0, "Huaqin"),
    (1, "b", 1, "FPGA Board"),
    (1, "b", 2, "fpga_sn"),
    (1, "b", 3, "fpga_bpn"),
    (1, "p", 0, "Huaqin"),
    (1, "p", 1, "CustomMoC-MD2-42-25G"),
    (1, "p", 2, "fpga_ppn"),
    (1, "p", 3, "EVT"),
    (1, "p", 4, "fpga_sn"),
    (1, "p", 5, "PPGA_prod_asset_tag"),
]


def run_test():
    """执行 FRU 信息编程测试"""
    logger.info("开始执行 FRU 信息编程测试")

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
        details = []
        skipped = []

        for fru_id, section, index, value_key in FRU_FIELDS:
            # 取值：固定文本或从 env 配置读取
            if value_key in env:
                value_raw = str(env.get(value_key, "")).strip()
                if not value_raw:
                    skipped.append(f"fru{fru_id}.{section}{index} ({value_key})")
                    continue
                value = value_raw
            else:
                value = value_key

            cmd = f'ipmitool fru edit {fru_id} field {section} {index} "{value}"'
            logger.info(f"执行: {cmd}")
            try:
                res = ssh.run(cmd, timeout=cmd_timeout)
                output = (res.stdout or "") + "\n" + (res.stderr or "")
                if res.returncode != 0 or "Field not found" in output:
                    detail = f"{cmd}: 失败 (returncode={res.returncode}, Field not found={('Field not found' in output)})"
                    logger.error(detail)
                    all_pass = False
                else:
                    detail = f"{cmd}: 成功"
                    logger.info(detail)
                details.append(detail)
            except Exception as e:
                detail = f"{cmd}: 执行异常 {str(e)}"
                logger.error(detail)
                all_pass = False
                details.append(detail)

        ssh.close()

        if skipped:
            logger.warning(f"以下字段未配置已跳过: {skipped}")

        if all_pass:
            success_msg = f"FRU 信息编程完成: {len(FRU_FIELDS) - len(skipped)} 个字段写入成功"
            if skipped:
                success_msg += f", 跳过未配置字段 {len(skipped)} 个"
            logger.info(success_msg)
            return Result.PASS, success_msg

        fail_msg = f"FRU 信息编程未通过: {'; '.join(d for d in details if '失败' in d or '异常' in d)}"
        logger.error(fail_msg)
        return Result.FAIL, fail_msg

    except Exception as e:
        error_msg = f"FRU 信息编程异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("FRU 信息编程测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)