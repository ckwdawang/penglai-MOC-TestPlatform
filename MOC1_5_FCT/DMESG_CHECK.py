#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #8: DMESG_CHECK — 检查内核日志黑名单"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result
from tool.blacklist_check import DMESG_BLACKLIST_DEFAULT, check_blacklist, merge_list

def run_test():
    logger.info("DMESG_CHECK: 检查内核日志黑名单")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        blacklist = merge_list(env.get("blacklist_words"), DMESG_BLACKLIST_DEFAULT)
        whitelist = merge_list(env.get("sel_whitelist"), [])
        result = ssh.run("dmesg", timeout=30)
        output = result.stdout or ""
        if result.returncode != 0:
            ssh.close()
            return Result.FAIL, f"dmesg 执行失败: {result.stderr}"
        hits, ignored = check_blacklist(output, blacklist, whitelist)
        if hits:
            ssh.close()
            return Result.FAIL, f"dmesg 黑名单命中 {len(hits)} 行: {hits[:3]}"
        ssh.close()
        return Result.PASS, f"dmesg 检查通过 (白名单忽略 {ignored} 行)"
    except Exception as e:
        msg = f"DMESG_CHECK 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
