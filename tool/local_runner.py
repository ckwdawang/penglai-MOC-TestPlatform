import subprocess
import time
from util.common import get_case_logger


class LocalResult:
    """本地命令执行结果, 与 SSHResult 接口一致。"""
    def __init__(self, returncode, stdout, stderr):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class LocalRunner:
    """本地命令执行器, 接口兼容 SSHRunner。

    用于测试主机(PC)端的本地命令执行, 避免 SSH 回连本机。
    用法与 SSHRunner 一致:
        runner = LocalRunner()
        runner.connect()   # no-op
        result = runner.run("iperf3 --version")
        runner.close()     # no-op
    """
    def __init__(self):
        pass

    def connect(self):
        pass

    def run(self, command, timeout=None, detach=False, settle=1.0):
        timeout = timeout or 10
        log = get_case_logger()
        log.info(f"[LOCAL] 执行: {command}")
        try:
            proc = subprocess.run(
                command, shell=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                universal_newlines=True, timeout=timeout
            )
            if detach:
                time.sleep(settle)
                log.info(f"[LOCAL] detach 模式: 已启动后台进程")
                return LocalResult(0, "", "")
            log.info(f"返回码: {proc.returncode}")
            log.info(f"stdout: {proc.stdout.strip()}")
            if proc.stderr.strip():
                log.info(f"stderr: {proc.stderr.strip()}")
            return LocalResult(proc.returncode, proc.stdout, proc.stderr)
        except subprocess.TimeoutExpired:
            log.error(f"命令超时({timeout}s): {command}")
            return LocalResult(-1, "", f"Timeout after {timeout}s")
        except Exception as e:
            log.error(f"命令执行异常: {e}")
            return LocalResult(-1, "", str(e))

    def close(self):
        pass

    def hard_close(self):
        pass
