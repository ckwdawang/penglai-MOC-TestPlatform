#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #9: SEL_INFO_CHECK_MOC — 检查 SEL 日志"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("SEL_INFO_CHECK_MOC: 检查 SEL 日志")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        from tool.blacklist_check import check_blacklist, merge_list
        whitelist = merge_list(env.get("sel_whitelist"), [])
        result = ssh.run("ipmitool sel list", timeout=timeout)
        output = result.stdout or ""
        if result.returncode != 0:
            ssh.close()
            return Result.FAIL, f"ipmitool sel list 失败: {result.stderr}"
        if "no entries" in output.lower() or not output.strip():
            ssh.close()
            return Result.PASS, "SEL 为空,无异常事件"
        blacklist = ["error", "critical", "panic", "fatal"]
        hits, ignored = check_blacklist(output, blacklist, whitelist)
        if hits:
            ssh.close()
            return Result.FAIL, f"SEL 异常事件 {len(hits)} 条: {hits[:3]}"
        ssh.close()
        ssh.close()
        return Result.PASS, f"SEL 检查通过 (忽略 {ignored} 条白名单事件)"
    except Exception as e:
        msg = f"SEL_INFO_CHECK_MOC 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
