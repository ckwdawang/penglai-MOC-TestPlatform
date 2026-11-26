#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1: UPDATE_MAC_FOR_RJ45_AND_SFP_25G — 更新 MAC 地址"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result


def run_test():
    logger.info("UPDATE_MAC_FOR_RJ45_AND_SFP_25G: 更新 MAC 地址")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        eeupdate_path = env.get("eeupdate64e_path", "/usr/bin/eeupdate64e")
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        check = ssh.run(f"test -x {eeupdate_path} && echo OK || echo NOT_FOUND", timeout=timeout)
        if "NOT_FOUND" in (check.stdout or "") or check.returncode != 0:
            ssh.close()
            return Result.SKIP, f"eeupdate64e 不存在或不可执行: {eeupdate_path}"
        result = ssh.run(f"{eeupdate_path} /nic=1 /mac=00E0EC888B4E 2>&1", timeout=timeout)
        ssh.close()
        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode == 0 and ("done" in output.lower() or "success" in output.lower() or "ok" in output.lower()):
            return Result.PASS, f"MAC 地址更新成功: {output[:200]}"
        if result.returncode != 0:
            return Result.FAIL, f"MAC 更新失败 (returncode={result.returncode}): {output[:300]}"
        return Result.PASS, f"MAC 更新执行完成: {output[:200]}"
    except Exception as e:
        msg = f"UPDATE_MAC_FOR_RJ45_AND_SFP_25G 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg


if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
