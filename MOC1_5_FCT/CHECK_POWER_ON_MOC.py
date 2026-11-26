#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #3: CHECK_POWER_OFF_MOC — 确认 DUT 已上电且可访问

MOC1.5(J43) 形态说明:
    J43 为 Atom C3958 一体机, DUT 即 MOC 本体, 无独立 BMC / 无独立 MOC 卡 IE 口,
    因此本项不做"下电"验证, 而是确认 DUT 已完成上电、OS 与 SSH 可访问。
    例程沿用原 module 名, 兼容 config/test_plan_v1.5.yaml 中 id=3 的配置与历史报告映射。

判定:
    PASS  SSH 建链成功且远端命令返回 0 (DUT 已上电在线)
    FAIL  未配置 DUT 地址 / DUT 不可达 / 网络可达但 SSH 未就绪 / SSH 认证失败

配置(config/env/j43.yaml, 由 `--suite v1.5` 加载):
    devices.os.host / user / pass, baseline.os_cmd_timeout
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Log.logger import logger
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config
from config.result import Result

MODULE = "CHECK_POWER_OFF_MOC"
PROBE_MARK = "DUT_ONLINE"


def _ping_alive(ip, count=2, wait=1):
    """本机 ping 探测, 仅用于失败时补充诊断信息, 不参与 PASS/FAIL 判定。"""
    cmd = ["ping", "-n" if sys.platform == "win32" else "-c", str(count), ip]
    cmd += ["-w", str(wait * 1000)] if sys.platform == "win32" else ["-W", str(wait)]
    try:
        return subprocess.run(cmd, capture_output=True,
                              timeout=count * wait + 5).returncode == 0
    except Exception:
        return False


def run_test():
    logger.info(f"{MODULE}: 确认 DUT 已上电并在线")
    try:
        env = get_env_config()
        host = (env.get("ssh_oshost") or "").strip()
        user = env.get("ssh_osuser") or ""
        pwd = env.get("ssh_ospass") or ""
        cmd_timeout = int(env.get("os_cmd_timeout", 10) or 10)

        if not host:
            msg = "未配置 DUT 地址: 请检查 config/env/j43.yaml 的 devices.os.host"
            logger.error(msg)
            return Result.FAIL, msg

        # 建链超时受控, 保证整体不超出 testplan 中 id=3 的 timeout(20s)
        conn_timeout = max(3, min(cmd_timeout, 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd, timeout=conn_timeout)
        try:
            ssh.connect()
            r = ssh.run(f"echo {PROBE_MARK}", timeout=cmd_timeout)
            if r.returncode == 0 and PROBE_MARK in (r.stdout or ""):
                msg = f"DUT 已上电在线: host={host}, SSH 与命令执行正常"
                logger.info(msg)
                return Result.PASS, msg
            msg = ("DUT SSH 已连接但命令执行异常: host=%s, rc=%s, stderr=%s"
                   % (host, r.returncode, ((r.stderr or "").strip() or "无")[:100]))
            logger.error(msg)
            return Result.FAIL, msg
        except Exception as e:
            detail = str(e)
            low = detail.lower()
            if "authentication" in low or "auth failed" in low or "password" in low:
                reason = "DUT SSH 认证失败(检查 config/env/j43.yaml 的 devices.os.user/pass)"
            else:
                reason = "DUT 不在线(未上电 / 网络中断 / SSH 未就绪)"
            alive = _ping_alive(host)
            msg = ("%s: host=%s, ping=%s, 详情=%s"
                   % (reason, host, "可达" if alive else "不可达", detail[:110]))
            logger.error(msg)
            return Result.FAIL, msg
        finally:
            try:
                ssh.close()
            except Exception:
                pass
    except Exception as e:
        msg = f"{MODULE} 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg


if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
