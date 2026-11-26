import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tool.command_runner import runner
from config.result import Result

def run_test():
    try:
        r = runner.run("hostname")
        logger.info(f"stdout: {r.stdout}")
        logger.info(f"stderr: {r.stderr}")
        assert r.returncode == 0 and r.stdout.strip() == "DESKTOP-F2DNK0N"
        return Result.PASS, "NA"
    except Exception as e:
        return Result.FAIL, str(e)

if __name__ == '__main__':
    status, msg = run_test()
    print(f'Result: {status}, Message: {msg}')