#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试用例：USB 3.0 性能测试（USB3.0_TEST）
描述：通过SSH连接OS，查找 SanDisk Extreme USB3.0 设备，执行 fio 随机读/写
      各 10 秒，校验 IOPS（4k 队列深度 32）
指令：
  1. lsscsi | grep 'SanDisk  Extreme '
  2. fio -filename=<dev> -direct=1 -iodepth 32 -thread -rw=randread -rwmixread=0 -ioengine=libaio -bs=4k -numjobs=1 -runtime=10 -group_reporting -name=mytest
  3. fio -filename=<dev> -direct=1 -iodepth 32 -rw=randwrite -ioengine=libaio -bs=4k -runtime=10 -rwmixread=0 -numjobs=1 -name=mytest

PASS条件: 找到 USB3.0 设备，且随机读 IOPS > 900、随机写 IOPS > 15
FAIL条件: 未找到设备、fio 执行失败、任一 IOPS 低于阈值
超时:     25 秒（覆盖两条 fio 各 10s，可用 os_cmd_timeout 单独覆盖）
重试:     0次

【配置说明】
此测试用例的OS连接配置位于: config/env/dev.yaml
需要修改的配置项:
  - ssh_oshost: OS设备IP地址（如: 192.168.1.110）
  - ssh_osuser: SSH用户名（如: root）
  - ssh_ospass: SSH密码（建议使用环境变量: ${SSH_OSPASS}）
可选配置项:
  - os_usb3_read_iops_min: USB3.0 随机读 IOPS 下限（默认: 900）
  - os_usb3_write_iops_min: USB3.0 随机写 IOPS 下限（默认: 15）
  - os_cmd_timeout: 单条命令超时秒数（默认: 10）
"""

import re
import sys
from pathlib import Path
from Log.logger import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.ssh_runner import SSHRunner
from tool.blacklist_check import parse_fio_result
from config.settings import get_env_config, env_require
from config.result import Result

CMD_RETRY = 0  # 重试 0 次

DEV_RE = re.compile(r"SanDisk\s+Extreme\s+\S+\s+/dev/([A-Za-z0-9]+)")
FIO_TEMPLATE = (
    "fio -filename=/{dev} -direct=1 -iodepth 32 {thread} "
    "-rw={rw} -rwmixread=0 -ioengine=libaio -bs=4k -numjobs=1 "
    "-size=256M -runtime=10 {group} -name=mytest"
)


def run_test():
    """执行 USB 3.0 性能测试"""
    logger.info("开始执行 USB 3.0 性能测试")

    try:
        env = get_env_config()
        os_host = env_require("ssh_oshost", "devices.os.host")
        os_user = env_require("ssh_osuser", "devices.os.user")
        os_pass = env.get("ssh_ospass", "")
        cmd_timeout = int(env.get("os_cmd_timeout", 25))
        min_read = int(env.get("os_usb3_rea"
                               "d_iops_min", 900))
        min_write = int(env.get("os_usb3_write_iops_min", 15))

        logger.info(f"连接OS: {os_user}@{os_host}")

        ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
        ssh.connect()
        logger.info("OS SSH连接成功")

        # 1. 查找 USB3.0 设备
        res = ssh.run("lsscsi | grep 'SanDisk  Extreme '", timeout=cmd_timeout)
        out = (res.stdout or "").replace("\r", "")
        m = DEV_RE.search(out)
        if res.returncode != 0 or not m:
            fail_msg = f"未找到 SanDisk Extreme USB3.0 设备: {(out or res.stderr or '无输出')[:400]}"
            logger.error(fail_msg)
            ssh.close()
            return Result.FAIL, fail_msg
        dev = m.group(1)
        logger.info(f"找到 USB3.0 设备: /dev/{dev}")

        # 2. 随机读 / 随机写（按计划表命令）
        results = {}
        cmds = {
            "read": FIO_TEMPLATE.format(dev=dev, thread="-thread", rw="randread",
                                        group="-group_reporting"),
            "write": FIO_TEMPLATE.format(dev=dev, thread="", rw="randwrite", group=""),
        }
        for rw, cmd in cmds.items():
            logger.info(f"待执行指令: {cmd}")
            r = ssh.run(cmd, timeout=cmd_timeout)
            iops = parse_fio_result(r.stdout or "", rw)
            if r.returncode != 0 or iops is None:
                fail_msg = f"fio {rw} 执行失败或无 IOPS 输出: {(r.stderr or r.stdout or '无输出')[:400]}"
                logger.error(fail_msg)
                ssh.close()
                return Result.FAIL, fail_msg
            results[rw] = iops
            logger.info(f"fio {rw} IOPS: {iops}")

        ssh.close()

        if results["read"] <= min_read or results["write"] <= min_write:
            fail_msg = ("USB3.0 IOPS 不达标: "
                        f"read {results['read']:.0f} <= {min_read}, "
                        f"write {results['write']:.0f} <= {min_write}")
            logger.error(fail_msg)
            return Result.FAIL, fail_msg

        success_msg = (f"USB 3.0 性能测试通过: /dev/{dev} read IOPS={results['read']:.0f} "
                       f"> {min_read}, write IOPS={results['write']:.0f} > {min_write}")
        logger.info(success_msg)
        return Result.PASS, success_msg

    except Exception as e:
        error_msg = f"USB 3.0 性能测试异常: {str(e)}"
        logger.error(error_msg)
        return Result.ERROR, error_msg


if __name__ == '__main__':
    status, message = run_test()
    print("=" * 60)
    print("USB 3.0 性能测试")
    print(f"测试结果: {status}")
    print(f"详细信息: {message}")
    print("=" * 60)
    sys.exit(0 if status == Result.PASS else 1)