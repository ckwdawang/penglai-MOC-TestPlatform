import subprocess
from util.common import get_case_logger

class CommandRunner:
    def __init__(self, default_timeout=30):
        self.default_timeout = default_timeout

    def run(self, command, timeout=None):
        timeout = timeout or self.default_timeout
        log = get_case_logger()
        log.info(f"执行本地命令: {command}")
        try:
            result = subprocess.run(command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    universal_newlines=True, timeout=timeout)
            log.info(f"返回码: {result.returncode}")
            log.info(f"stdout: {result.stdout.strip()}")
            if result.stderr.strip():
                log.info(f"stderr: {result.stderr.strip()}")
            return result
        except subprocess.TimeoutExpired as e:
            log.error(f"命令超时: {e}"); raise
        except Exception as e:
            log.error(f"命令执行异常: {e}"); raise

runner = CommandRunner()