#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单轮测试执行体：按 stage 串行调用 run_test.py（fct 段 / kk 段）

核心约束与对策：
  1. run_test.py 是唯一的完整编排入口 → 这里只做"调用"，不复制它的逻辑。
  2. 它有 3 个 stdin 阻塞点 → 用 MOC_SN 绕过扫码；不用 --mode both 绕过"是否续跑 KK"；
     永远传 --mode 绕过菜单。
  3. ENV_CONFIG 是进程级全局 → 每个 run 生成独立临时 env，通过 MOC_ENV_FILE 传给子进程。
  4. 长任务要能中止 → 用 Popen + 进程树强杀（Windows taskkill /T，POSIX killpg）。

产物：
  logs/runs/<run_id>/fct.log / kk.log   每阶段 stdout+stderr 合并
  报告目录由 run_test.py 自己创建，本模块跑完扫描 logs/MOC*_runs 反查
"""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import env_factory
import planner
import profiles
import runs
from db import now_str

BASE_DIR = Path(__file__).resolve().parent
PYTHON = sys.executable or "python"


class RunControl:
    """一轮流控句柄：持有当前子进程，供外部 stop。"""

    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self.stop_requested = False

    def register(self, proc: subprocess.Popen) -> None:
        self.proc = proc
        if self.stop_requested:
            # 极端时序：注册前就已被要求停止
            _kill_tree(proc)

    def request_stop(self) -> None:
        self.stop_requested = True
        if self.proc and self.proc.poll() is None:
            _kill_tree(self.proc)

    def should_stop(self) -> bool:
        return self.stop_requested


def _kill_tree(proc: subprocess.Popen) -> None:
    """强杀子进程**及其后代**。

    run_test.py 会再拉起 TestRunner.py，TestRunner 再为每个用例 spawn 子进程，
    只 kill 直接子进程会留下孤儿占着 SSH 连接。
    """
    if proc.poll() is not None:
        return
    pid = proc.pid
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True, timeout=15)
        else:
            import signal
            os.killpg(os.getpgid(pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass


def _stage_cmd(stage: str, suite: str, run: Dict[str, Any]) -> List[str]:
    cmd = [PYTHON, "run_test.py", "--mode", stage, "--suite", suite,
           "--test-mode", run.get("test_mode") or "debug"]
    if stage == "kk":
        cmd += ["--kk-version", run.get("kk_version") or "moc20"]
    # 演示 / 调试场景：跳过 FCT 前置环境检查（run 记录里已登记，便于事后追溯）
    if run.get("skip_env_check") and stage == "fct":
        cmd.append("--skip-env-check")
    return cmd


def _detect_report_dir(started_at: str, sn: str) -> str:
    """跑完反查本次的报告目录。

    run_test.py 内部自己生成轮次时间戳，外部无法预知目录名，只能扫最新目录。
    优先匹配带 SN 前缀的目录（formal 模式下目录名是 <SN>_<时间戳>）。
    """
    logs = BASE_DIR / "logs"
    best: Optional[Path] = None
    best_mtime = 0.0
    for tag in ("MOC1_5_runs", "MOC2_0_runs"):
        base = logs / tag
        if not base.exists():
            continue
        for d in base.iterdir():
            if not d.is_dir():
                continue
            try:
                mtime = d.stat().st_mtime
            except OSError:
                continue
            if sn and not d.name.startswith(sn):
                continue
            if mtime >= best_mtime:
                best, best_mtime = d, mtime
    if best is None:
        return ""
    try:
        return str(best.relative_to(BASE_DIR)).replace("\\", "/")
    except ValueError:
        return str(best)


def execute_run(run_id: str, control: RunControl) -> None:
    """执行一轮测试。任何路径都必须把 run 落到终态。"""
    run = runs.get_run(run_id)
    if run is None:
        return
    if run["status"] != runs.RunStatus.PENDING:
        return

    run_dir = BASE_DIR / "logs" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    stages: List[str] = run.get("stages") or ["fct"]
    suite = run.get("plan_suite") or run["suite"]
    sn = (run.get("sn") or "").strip()
    env_path: Optional[Path] = None
    final_status = runs.RunStatus.ERROR
    final_exit: Optional[int] = None
    err_msg = ""

    runs.update_run(run_id, status=runs.RunStatus.RUNNING, started_at=now_str())

    try:
        prof = profiles.get_profile(run["dut_id"])
        params = profiles.build_env_params(prof)
        env_path = env_factory.build_env_file(
            run_id, prof["os_ip"], (prof.get("env") or "dev").strip(), params
        )

        child_env = os.environ.copy()
        child_env["MOC_ENV_FILE"] = str(env_path)
        child_env["PYTHONUNBUFFERED"] = "1"
        # 强制子进程（及孙进程 TestRunner/用例）的标准流用 UTF-8。
        # 不设这一项时，Windows 下 sys.stdout 的编码取决于"服务是从哪个终端启动的"：
        # 普通 cmd/终端是 cp936(GBK)，带 PYTHONUTF8=1 的环境是 UTF-8 —— 日志文件编码
        # 因此在两次启动之间会飘，web 端按 UTF-8 读就出现整段中文变 �。
        child_env["PYTHONIOENCODING"] = "utf-8"
        # 屏蔽 paramiko 的三重 DES 弃用告警。paramiko 在 import 时会把
        # CryptographyDeprecationWarning 打到 stderr，而本模块把 stdout/stderr
        # 合流写同一个日志文件，于是多行告警会插在测试汇总横幅后面，
        # 看起来像汇总输出被写坏了。
        # 注意：该异常类继承自 UserWarning 而非 DeprecationWarning，
        # 所以 ignore::DeprecationWarning 对它无效（实测确认），只能按消息匹配。
        child_env["PYTHONWARNINGS"] = "ignore:TripleDES,ignore:Blowfish"
        # 不沿用父进程残留的轮次标识，让 run_test.py 自己生成
        child_env.pop("MOC_RUN_ID", None)
        if sn:
            child_env["MOC_SN"] = sn
            child_env["MOC_FRU_SN"] = sn

        overall_ok = True
        stopped = False

        for idx, stage in enumerate(stages):
            if control.should_stop():
                stopped = True
                runs.update_stage(run_id, stage, status=runs.StageStatus.STOPPED,
                                  finished_at=now_str())
                for rest in stages[idx + 1:]:
                    runs.update_stage(run_id, rest, status=runs.StageStatus.SKIPPED,
                                      finished_at=now_str())
                break

            log_path = run_dir / f"{stage}.log"
            cmd = _stage_cmd(stage, suite, run)
            runs.update_stage(run_id, stage, status=runs.StageStatus.RUNNING,
                              started_at=now_str(), log_path=f"logs/runs/{run_id}/{stage}.log")

            with open(log_path, "ab", buffering=0) as logf:
                header = (f"\n{'=' * 70}\n[{now_str()}] stage={stage} suite={suite}\n"
                          f"[cmd] {' '.join(cmd)}\n"
                          f"[env] MOC_ENV_FILE={env_path}\n"
                          f"[env] MOC_SN={sn or '(空)'}\n{'=' * 70}\n")
                logf.write(header.encode("utf-8", errors="replace"))

                popen_kwargs: Dict[str, Any] = dict(
                    cwd=str(BASE_DIR), env=child_env,
                    stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                )
                if os.name != "nt":
                    popen_kwargs["start_new_session"] = True

                proc = subprocess.Popen(cmd, **popen_kwargs)
                control.register(proc)
                rc = proc.wait()
                control.proc = None

            st = runs.StageStatus.PASS if rc == 0 else runs.StageStatus.FAIL
            if control.should_stop():
                st = runs.StageStatus.STOPPED
            runs.update_stage(run_id, stage, status=st, exit_code=rc, finished_at=now_str())

            if rc != 0:
                overall_ok = False
                final_exit = rc
                if control.should_stop():
                    err_msg = f"{stage} 阶段已被人工停止（子进程强制终止）"
                else:
                    err_msg = (f"{stage} 阶段失败，退出码 {rc}"
                               f"（详见 logs/runs/{run_id}/{stage}.log）")
                for rest in stages[idx + 1:]:
                    runs.update_stage(run_id, rest, status=runs.StageStatus.SKIPPED,
                                      finished_at=now_str())
                break

        if control.should_stop():
            final_status = runs.RunStatus.STOPPED
            err_msg = err_msg or "已被人工停止"
        elif overall_ok:
            final_status = runs.RunStatus.PASS
            final_exit = 0
        else:
            final_status = runs.RunStatus.FAIL

    except Exception as exc:
        final_status = runs.RunStatus.ERROR
        err_msg = f"编排异常: {type(exc).__name__}: {exc}"
        try:
            with open(run_dir / "runner.log", "a", encoding="utf-8") as f:
                import traceback
                f.write(f"[{now_str()}] {err_msg}\n{traceback.format_exc()}\n")
        except Exception:
            pass
    finally:
        env_factory.cleanup_env_file(env_path)
        planner.cleanup_temp(run_id)

        # 解析每阶段日志，落测试项级结果（供统计/对比/只重跑失败项）
        try:
            import run_items
            for stage in stages:
                run_items.parse_and_save_log(run_id, stage, run_dir / f"{stage}.log")
        except Exception as exc:
            # 统计失败绝不影响主流程
            print(f"[run_runner] 解析测试项结果失败 {run_id}: {type(exc).__name__}: {exc}")

        report_dir = ""
        if final_status in (runs.RunStatus.PASS, runs.RunStatus.FAIL):
            try:
                report_dir = _detect_report_dir(run.get("started_at") or "", sn)
            except Exception:
                report_dir = ""

        runs.update_run(
            run_id,
            status=final_status,
            exit_code=final_exit,
            error_msg=err_msg[:2000],
            report_dir=report_dir,
            finished_at=now_str(),
        )


if __name__ == "__main__":
    print("该模块由 run_manager 调用，不单独运行。")
