#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #17: IPERF_TEST_MOC — iperf3 带宽测试"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("IPERF_TEST_MOC: iperf3 带宽测试")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        server = env_require("iperf_server_ip", "baseline.iperf_server_ip")
        min_mbps = float(env.get("iperf_min_mbps", 900))
        cmd = f"iperf3 -c {server} -t 10 -i 2"
        result = ssh.run(cmd, timeout=30)
        output = result.stdout or ""
        if result.returncode != 0:
            err = (result.stderr or output or "").strip()
            # 治具 PC 不可达时标记 SKIP
            if "No route to host" in err or "Connection refused" in err:
                ssh.close()
                return Result.SKIP, f"iperf3 服务端 {server} 不可达, 跳过"
            ssh.close()
            return Result.FAIL, f"iperf3 执行失败: {err[:300]}"
        import re
        m = re.search(r"([\d.]+)\s+Gbits/sec", output)
        if not m:
            m = re.search(r"([\d.]+)\s+Mbits/sec", output)
            if m:
                mbps = float(m.group(1))
            else:
                ssh.close()
                return Result.FAIL, f"未解析出带宽: {output[:300]}"
        else:
            mbps = float(m.group(1)) * 1000
        if mbps < min_mbps:
            ssh.close()
            return Result.FAIL, f"带宽不足: {mbps:.1f} Mbit/s < {min_mbps} Mbit/s"
        ssh.close()
        return Result.PASS, f"iperf3 带宽 {mbps:.1f} Mbit/s >= {min_mbps} Mbit/s"
    except Exception as e:
        msg = f"IPERF_TEST_MOC 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
