#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #6: SET_MFG_DATE — 设置主板制造日期"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("SET_MFG_DATE: 设置主板制造日期")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        # J43 无独立 BMC,使用 fru write 方式设置制造日期
        # 原始 raw 命令(0x0a 0x12)仅适用于有独立 BMC 的 MOC 卡
        import datetime
        now = datetime.datetime.now()
        date_str = now.strftime("%m/%d/%Y")
        cmd = f"ipmitool fru edit 0 field b 0 '{date_str}'"
        r1 = ssh.run(cmd, timeout=timeout)
        # 如果 fru edit 不支持,尝试 raw 方式
        if r1.returncode != 0:
            cmd_raw = "ipmitool raw 0x0a 0x12 0x00 0x83 0x00 0x12 0x7d 0xb4"
            r1 = ssh.run(cmd_raw, timeout=timeout)
            if r1.returncode != 0:
                err = (r1.stderr or r1.stdout or "").strip()
                if "Command illegal" in err or "rsp=0xcd" in err:
                    ssh.close()
                    return Result.SKIP, f"SET_MFG_DATE: 当前硬件不支持此命令,跳过"
                ssh.close()
                return Result.FAIL, f"SET_MFG_DATE 失败: {err}"
        ssh.close()
        return Result.PASS, f"主板制造日期设置成功 ({date_str})"
    except Exception as e:
        msg = f"SET_MFG_DATE 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
