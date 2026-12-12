#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run 调度层：提交 / 并发控制 / 停止 / 启动恢复

为什么用线程池而不是每个 run 一个常驻进程：
  每个 run 的实际工作就是"顺序 wait 两个子进程"，线程本身几乎不占 CPU；
  真正需要隔离的是子进程（env / SSH / 日志）。线程 + Popen 的组合最省事，
  且能拿到 exit code 与 PID 用于强制中止。
"""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

import env_factory
import planner
import profiles
import runs
from db import now_str
from run_runner import RunControl, execute_run

VALID_STAGES = ("fct", "kk")


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


#: 同时允许几轮测试并行（每轮占一台 DUT）
MAX_CONCURRENT_RUNS = _env_int("MAX_CONCURRENT_RUNS", 2)

_pool: Optional[ThreadPoolExecutor] = None
_pool_lock = threading.Lock()
_controls: Dict[str, RunControl] = {}
_controls_lock = threading.Lock()


def get_pool() -> ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(
                max_workers=MAX_CONCURRENT_RUNS, thread_name_prefix="run"
            )
        return _pool


class RunRequestError(ValueError):
    """入参非法（由 API 层转 400）。"""


def submit_run(dut_id: str, suite: str = "", sn: str = "",
               test_mode: str = "formal", stages: Optional[List[str]] = None,
               kk_version: str = "", test_ids: Optional[List[str]] = None,
               operator: str = "", skip_env_check: bool = False,
               lot_id: str = "") -> Dict[str, Any]:
    """提交一轮测试，立即返回 run 记录（status=pending）。

    lot_id 不为空时，该 run 归属某个批次（老化架整批上架场景），
    run 结束时由 _on_done 触发批次状态重算。
    """
    dut_id = (dut_id or "").strip()
    if not dut_id:
        raise RunRequestError("dut_id 不能为空")

    try:
        prof = profiles.get_profile(dut_id)
        os_ip = profiles.validate_for_run(dut_id, prof)
    except profiles.ProfileError as exc:
        raise RunRequestError(str(exc))

    suite = (suite or prof.get("suite") or "").strip()
    if not suite:
        raise RunRequestError(f"{dut_id} 未指定 suite，且 profile 里也没有默认 suite")

    stages = [s for s in (stages or ["fct"]) if s]
    bad = [s for s in stages if s not in VALID_STAGES]
    if bad or not stages:
        raise RunRequestError(f"stages 非法: {bad or stages}，可选 {VALID_STAGES}")
    if "kk" in stages and not kk_version:
        kk_version = "moc20"

    test_mode = (test_mode or "formal").strip().lower()
    if test_mode not in ("formal", "debug"):
        raise RunRequestError("test_mode 只能是 formal 或 debug")
    sn = (sn or "").strip()
    if test_mode == "formal" and not sn:
        # formal 模式没有 SN 会走扫码流程，后台进程无 stdin 会直接中止
        raise RunRequestError("formal 模式必须提供 SN（否则子进程会卡在扫码等待）")

    # 先生成临时 plan（失败就快速报错，不留脏数据）
    run_id = runs.new_run_id()
    plan_info = planner.build_temp_plan(run_id, suite, test_ids)

    try:
        run = runs.create_run(
            dut_id=dut_id, suite=suite, plan_suite=plan_info["suite"],
            sn=sn, test_mode=test_mode, stages=stages,
            kk_version=kk_version, operator=operator,
            os_ip=os_ip, run_id=run_id,
            skip_env_check=bool(skip_env_check),
            lot_id=lot_id,
            # 槽位快照：下发这一刻的物理位置。之后机位换了位置或退役，
            # 历史 run 仍然指得回当初那一格。
            slot_code=(prof.get("slot_code") or ""),
            # 机台配置快照：这轮按哪套 station 采集变量。空 = 走旧的 env 路径
            station=(prof.get("station") or ""),
        )
    except Exception:
        planner.cleanup_temp(run_id)   # 建表失败要回滚临时文件
        raise

    control = RunControl()
    with _controls_lock:
        _controls[run["id"]] = control

    fut = get_pool().submit(execute_run, run["id"], control)
    fut.add_done_callback(lambda f: _on_done(run["id"], f))
    return run


def _on_done(run_id: str, fut: Any) -> None:
    with _controls_lock:
        _controls.pop(run_id, None)
    try:
        exc = fut.exception()
    except Exception:
        exc = None
    if exc is not None:
        print(f"[run_manager] run {run_id} 线程异常: {type(exc).__name__}: {exc}")
        # SystemExit / KeyboardInterrupt 不属于 Exception，说明是外部环境打断的
        # （例如运行环境的删除拦截器 raise SystemExit(1)），把调用栈打出来便于定位
        if not isinstance(exc, Exception):
            import traceback
            print("".join(traceback.format_exception(
                type(exc), exc, exc.__traceback__)))
        # 线程异常时 run 很可能停在 running，兜底改状态，别让 DUT 被永久占用
        try:
            cur = runs.get_run(run_id)
            if cur and cur["status"] in runs.RunStatus.ACTIVE:
                runs.update_run(run_id, status=runs.RunStatus.ERROR,
                                error_msg=f"调度线程异常: {type(exc).__name__}: {exc}",
                                finished_at=now_str())
        except Exception:
            pass

    # 归属批次的 run 结束后重算批次状态（失败不影响主流程）
    try:
        cur = runs.get_run(run_id)
        lot_id = (cur or {}).get("lot_id")
        if lot_id:
            import lots
            lots.refresh_lot(lot_id)
    except Exception as e:
        print(f"[run_manager] 刷新批次状态失败 {run_id}: {type(e).__name__}: {e}")


def resume_run(run_id: str) -> Dict[str, Any]:
    """续跑一个被中断的 run（目前只用于 KK 断点续跑）。

    为什么需要：MOC2.0 的 KK 要 9~10 小时，平台重启后 DUT 上的 kk.py
    其实还在跑（setsid nohup），只是这边丢了轮询。重新跑一轮等于白等 9 小时。

    做法：
      1. 把 run 状态从 interrupted 改回 pending，打上 resume=1
      2. 清掉 plan_suite（临时 suite 文件在上一轮结束时已删除，
         留着会让 run_test.py 加载一个不存在的套件），回落到原始 suite
      3. 阶段状态重置为 pending，重新提交到线程池

    安全性：只允许 interrupted 且含 kk 阶段的 run，其他状态一律拒绝，
    避免把已成功的轮次重跑一遍。
    """
    run = runs.get_run(run_id)
    if run is None:
        raise RunRequestError(f"run 不存在: {run_id}")

    status = run.get("status")
    if status != runs.RunStatus.INTERRUPTED:
        raise RunRequestError(
            f"只有被中断的 run 才能续跑，当前状态: {status}"
        )
    stages = run.get("stages") or []
    if isinstance(stages, str):          # DB 里存的是逗号串，读出来已转成 list
        stages = [s for s in stages.split(",") if s]
    if "kk" not in stages:
        raise RunRequestError("该 run 不含 KK 阶段，无需续跑")

    runs.update_run(
        run_id,
        status=runs.RunStatus.PENDING,
        plan_suite="",          # 回落用原始 suite
        resume=1,
        error_msg="",
        finished_at=None,
        report_dir="",
    )
    for st in runs.list_stages(run_id):
        runs.update_stage(
            run_id, st["stage"],
            status=runs.StageStatus.PENDING,
            exit_code=None, started_at=None, finished_at=None,
        )

    control = RunControl()
    with _controls_lock:
        _controls[run_id] = control
    fut = get_pool().submit(execute_run, run_id, control)
    fut.add_done_callback(lambda f: _on_done(run_id, f))

    got = runs.get_run(run_id)
    assert got is not None
    return got


def stop_run(run_id: str) -> bool:
    """请求停止。返回 False 表示该 run 不在运行中（可能已结束）。"""
    with _controls_lock:
        control = _controls.get(run_id)
    if control is None:
        run = runs.get_run(run_id)
        return bool(run and run["status"] in runs.RunStatus.ACTIVE)
    control.request_stop()
    return True


def is_active(run_id: str) -> bool:
    with _controls_lock:
        return run_id in _controls


def recover() -> Dict[str, int]:
    """服务启动时调用：纠正遗留的中间态 + 清理残留临时文件。

    顺序很重要：必须先把所有 pending/running 标成 interrupted，确认"没有任何
    run 在跑"之后，才能无差别清空临时 plan/suite/env —— 否则可能删掉正在跑的轮次。
    """
    recovered = runs.recover_incomplete_runs()
    cleaned = planner.cleanup_all_temps()
    cleaned_env = env_factory.cleanup_all_env_files()
    if recovered or cleaned or cleaned_env:
        print(f"[run_manager] 恢复遗留 run {recovered} 条，"
              f"清理临时 plan/suite {cleaned} 个、临时 env {cleaned_env} 个")
    return {"recovered": recovered, "temp_cleaned": cleaned, "env_cleaned": cleaned_env}


def shutdown(wait: bool = False) -> None:
    global _pool
    with _controls_lock:
        for control in _controls.values():
            try:
                control.request_stop()
            except Exception:
                pass
    with _pool_lock:
        if _pool is not None:
            _pool.shutdown(wait=wait, cancel_futures=True)
            _pool = None


def stats() -> Dict[str, int]:
    with _controls_lock:
        n = len(_controls)
    return {"max_concurrent_runs": MAX_CONCURRENT_RUNS, "in_flight": n}
