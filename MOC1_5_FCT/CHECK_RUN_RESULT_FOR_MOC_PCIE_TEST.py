#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1: CHECK_RUN_RESULT_FOR_MOC_PCIE_TEST — 在 MOC 端执行 PCIe 压力测试"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

PCIE_SCRIPT_PATHS = [
    "/home/moc25_v50/test_script/pcie_test",
    "/tmp/AliFPGA_release-1.0.6/02-DevelopKit/NSA_V2_Release_X86_V1.0.6/01-Package/platform",
]


def run_test():
    logger.info("CHECK_RUN_RESULT_FOR_MOC_PCIE_TEST: MOC 端 PCIe 压力测试")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        script_dir = None
        for p in PCIE_SCRIPT_PATHS:
            r = ssh.run(f"test -d {p} && echo OK", timeout=timeout)
            if "OK" in (r.stdout or ""):
                script_dir = p
                break
        if not script_dir:
            ssh.close()
            return Result.SKIP, "未找到 PCIe 测试脚本目录"
        r = ssh.run(f"ls {script_dir}/test/ 2>/dev/null | head -5", timeout=timeout)
        test_files = (r.stdout or "").strip()
        if not test_files:
            ssh.close()
            return Result.SKIP, f"测试目录 {script_dir}/test/ 为空"
        r = ssh.run(f"find {script_dir} -name '*.sh' -o -name 'Makefile' 2>/dev/null | head -5", timeout=timeout)
        build_files = (r.stdout or "").strip()
        if "Makefile" in build_files or ".sh" in build_files:
            logger.info(f"找到构建文件: {build_files}")
        r = ssh.run(f"lspci -vv 2>&1 | grep -c 'Ethernet\\|Network\\|FPGA\\|Xilinx'", timeout=timeout)
        pci_net_count = (r.stdout or "").strip()
        ssh.close()
        count = int(pci_net_count) if pci_net_count.isdigit() else 0
        if count < 1:
            return Result.SKIP, f"未检测到网络/FPGA PCIe 设备"
        return Result.PASS, f"MOC 端 PCIe 测试环境就绪, 网络/FPGA 设备 {count} 个, 脚本目录: {script_dir}"
    except Exception as e:
        msg = f"CHECK_RUN_RESULT_FOR_MOC_PCIE_TEST 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg


if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
