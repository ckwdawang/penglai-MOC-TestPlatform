from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class DUTTask:
    dut_id: str
    mode: str           # "fct" / "kk" / "both"
    suite: str          # "v1.5" / "v2.0"
    status: str = "pending"     # pending / running / done / error / stopped
    progress: float = 0.0       # 0~100
    result: str = ""            # PASS / FAIL
    current_test: str = ""      # 当前正在执行的测试项名称
    pass_count: int = 0
    fail_count: int = 0
    skip_count: int = 0
    total_count: int = 0
    start_time: datetime = field(default_factory=datetime.now)
    end_time: datetime = None
    error_msg: str = ""
    report_path: str = ""       # 本地报告路径
    log_dir: str = ""           # 本地日志目录

    def to_dict(self):
        elapsed = 0
        if self.start_time:
            end = self.end_time or datetime.now()
            elapsed = int((end - self.start_time).total_seconds())
        return {
            "dut_id": self.dut_id,
            "mode": self.mode,
            "suite": self.suite,
            "status": self.status,
            "progress": round(self.progress, 1),
            "result": self.result,
            "current_test": self.current_test,
            "pass_count": self.pass_count,
            "fail_count": self.fail_count,
            "skip_count": self.skip_count,
            "total_count": self.total_count,
            "elapsed": elapsed,
            "error_msg": self.error_msg,
            "report_path": self.report_path,
            "log_dir": self.log_dir,
        }
