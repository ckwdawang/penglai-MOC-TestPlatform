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
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import env_factory
import planner
import profiles
import runs
from db import now_str

BASE_DIR = Path(__file__).resolve().parent
PYTHON = sys.executable or "python"


def _safe_step(label: str, fn) -> None:
    """执行一个收尾步骤，任何异常都只记日志，不往上抛。

    为什么连 SystemExit / KeyboardInterrupt 一起吞：外部安全钩子（例如运行环境
    注入的删除拦截器）会在 os.remove 里直接 `raise SystemExit(1)`，它不属于
    Exception；如果任其逃逸，run 的最终状态就写不进库，用户会看到
    "调度线程异常" 而不是真实的 fail/exit code。
    """
    try:
        fn()
    except BaseException as exc:  # noqa: BLE001 - 收尾失败不能影响结论落库
        print(f"[run_runner] {label} 失败（不影响结果落库）: "
              f"{type(exc).__name__}: {exc}")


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
    # 断点续跑：接管 DUT 上已有的 KK 进程，不重新部署也不重新启动
    if run.get("resume") and stage == "kk":
        cmd.append("--kk-resume")
    return cmd


def make_round_stamps(run_id: str) -> Dict[str, str]:
    """为一轮测试生成各阶段的轮次目录标识。

    尾部带完整 run_id，**唯一性由 run_id 保证**而不是靠时间戳：
    老化架 40 槽位同时启动时，`%H-%M-%S` 完全可能落在同一秒，
    而 debug 模式没有 SN 前缀，目录名会直接撞成同一个，报告互相覆盖。
    也不用截断的 run_id 前缀 —— 12 位十六进制截成 6 位后，
    40 个样本撞车的概率虽小但非零，产线上不能接受这种"概率上没问题"。
    """
    now = datetime.now()
    return {
        "fct": f"{now.strftime('%Y-%m-%d_%H-%M-%S')}_{run_id}",
        "kk": f"{now.strftime('%Y%m%d_%H%M%S')}_{run_id}",
    }


#: 报告可能落在这四类目录（FCT 轮次 / KK 轮次，各按 MOC 版本分）
_REPORT_TAGS = ("MOC2_0_kk_run", "MOC1_5_kk_run", "MOC2_0_runs", "MOC1_5_runs")


def _collect_station_vars(run_id: str, station_id: str,
                          run_dir: Path) -> Path:
    """全量前置采集：把机台配置里的变量（含运行时从设备导出的）采集并落 JSON。

    用户确认的规则是"全量前置"：任何一步采集失败就**整轮不启动**，
    而不是带着半套变量去跑 —— 后者最危险，用例会拿上一次的残留值判定，
    表现为"过了但其实是假的"。

    产物放 `logs/runs/<run_id>/vars.json`：
    - 跟日志一起被 30 天保留策略回收，不留野文件
    - 本轮实际用了什么变量，事后能从这里复盘
    """
    import extract_runner

    station_path = BASE_DIR / "config" / "stations" / f"{station_id}.yaml"
    if not station_path.exists():
        raise RuntimeError(
            f"机位绑定的机台配置「{station_id}」不存在（期望 {station_path}）")
    out_path = run_dir / "vars.json"

    def _log(msg: str) -> None:
        try:
            with open(run_dir / "runner.log", "a", encoding="utf-8") as f:
                f.write(f"[{now_str()}] [vars] {msg}\n")
        except Exception:
            pass

    _log(f"开始采集机台变量 station={station_id}（配置文件 {station_path.name}）")
    try:
        payload = extract_runner.build_vars(station_path, out_path, log=_log)
    except Exception as exc:
        raise RuntimeError(
            f"机台变量采集失败（{station_id}）：{type(exc).__name__}: {exc}") from exc
    _log(f"变量采集完成，共 {len(payload.get('variables') or {})} 个，"
         f"其中运行时采集 {len(payload.get('extract') or [])} 个")
    return out_path


def _detect_report_dir(started_at: str, sn: str,
                       stamps: Sequence[str] = ()) -> str:
    """定位本轮的报告目录。

    **优先按轮次标识精确匹配目录名**：该标识由编排层生成、经环境变量传给
    run_test.py，尾部含 run_id 前 6 位，因此多 DUT 并发时天然不重。
    匹配不到才退回"按 mtime 扫最新目录"（兼容手工 CLI 跑出来的历史轮次）。

    目录名形如 `<SN>_<stamp>` 或 `<stamp>`，所以用子串匹配而非 startswith。
    传了标识却没匹配到，说明本轮没产出报告（如环境检查提前失败），
    此时返回空串 —— **宁可显示"无报告"，也不能把别人的报告挂到本轮上**。
    """
    logs = BASE_DIR / "logs"

    for stamp in stamps:
        if not stamp:
            continue
        for tag in _REPORT_TAGS:
            base = logs / tag
            if not base.exists():
                continue
            for d in base.glob(f"*{stamp}*"):
                if d.is_dir():
                    try:
                        return str(d.relative_to(BASE_DIR)).replace("\\", "/")
                    except ValueError:
                        return str(d)

    if any(stamps):
        # 给了标识却一个目录都没匹配上：本轮没产出报告（如环境检查提前失败）。
        # 此时返回空，绝不下探到"扫最新目录"，否则会挂上别人的报告。
        return ""

    # 兜底（仅手工 CLI 场景，无标识可用）
    best: Optional[Path] = None
    best_mtime = 0.0
    for tag in _REPORT_TAGS:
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

    # 轮次目录标识：由本层生成并传给子进程，尾部带 run_id 前 6 位。
    # 这是多 DUT 并发下"报告不串台"的唯一依据，务必在子进程启动前确定。
    stamps = make_round_stamps(run_id)
    try:
        runs.update_run(run_id, round_stamp=stamps["fct"])
    except Exception:
        pass          # 字段缺失（老库未迁移）不应阻断执行

    try:
        prof = profiles.get_profile(run["dut_id"])
        params = profiles.build_env_params(prof)
        env_path = env_factory.build_env_file(
            run_id, prof["os_ip"], (prof.get("env") or "dev").strip(), params
        )

        # ---- 机台配置变量采集（P4-B）----
        # 只有机位显式绑定了 station 才走这条路；**没绑定 = 完全走旧的 env 路径**，
        # 现有 MOC1.5/2.0 机位一行不改也照旧。
        station_id = (prof.get("station") or "").strip()
        vars_path: Optional[Path] = None
        if station_id:
            vars_path = _collect_station_vars(run_id, station_id, run_dir)

        child_env = os.environ.copy()
        child_env["MOC_ENV_FILE"] = str(env_path)
        if vars_path is not None:
            # 用例侧用 config/vars.py 的 var() 读这个文件
            child_env["MOC_VARS_FILE"] = str(vars_path)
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
            # 每个阶段各自的轮次标识，子进程据此生成目录名
            if stage == "kk":
                child_env["MOC_KK_STAMP"] = stamps["kk"]
                child_env.pop("MOC_ROUND_STAMP", None)
            else:
                child_env["MOC_ROUND_STAMP"] = stamps["fct"]
                child_env.pop("MOC_KK_STAMP", None)
            runs.update_stage(run_id, stage, status=runs.StageStatus.RUNNING,
                              started_at=now_str(), log_path=f"logs/runs/{run_id}/{stage}.log")

            with open(log_path, "ab", buffering=0) as logf:
                header = (f"\n{'=' * 70}\n[{now_str()}] stage={stage} suite={suite}\n"
                          f"[cmd] {' '.join(cmd)}\n"
                          f"[env] MOC_ENV_FILE={env_path}\n"
                          f"[env] MOC_SN={sn or '(空)'}\n"
                          f"[env] round_stamp={stamps.get(stage) or stamps['fct']}\n"
                          f"{'=' * 70}\n")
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
        # 收尾步骤一律用 _safe_step 包起来。
        # 原因（2026-11-30 线上实际踩到）：删除操作可能被外部安全钩子打断并抛
        # SystemExit —— 它继承 BaseException 而不是 Exception，`except Exception`
        # 抓不住；一旦逃逸，下面的 runs.update_run 就不会执行，run 永远停在
        # running，最后被 _on_done 标成"调度线程异常"，真实的 fail/exit code 丢失。
        _safe_step("清理临时 env", lambda: env_factory.cleanup_env_file(env_path))
        _safe_step("清理临时 plan/suite", lambda: planner.cleanup_temp(run_id))

        def _parse_items() -> None:
            """解析每阶段日志，落测试项级结果（供统计/对比/只重跑失败项）。"""
            import run_items
            for stg in stages:
                run_items.parse_and_save_log(run_id, stg, run_dir / f"{stg}.log")

        _safe_step("解析测试项结果", _parse_items)

        report_dir = ""

        def _detect_report() -> None:
            nonlocal report_dir
            if final_status in (runs.RunStatus.PASS, runs.RunStatus.FAIL):
                # KK 优先：若两段都跑了，用户最关心最终的 KK 报告
                report_dir = _detect_report_dir(
                    run.get("started_at") or "", sn,
                    stamps=[stamps["kk"], stamps["fct"]],
                )

        _safe_step("定位报告目录", _detect_report)

        # 这一句必须无条件执行：它是这轮测试唯一的结论来源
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
