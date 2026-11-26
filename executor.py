#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
任务并发调度器（ThreadPoolExecutor + 子进程隔离）

分层：
  submit_task()  —— 线程池只是"并发闸门"，负责占用一个 worker 名额后立即返回
  _run_task()    —— 在池线程里：置 running → 起子进程 → 等结果/超时强杀 → 落库

状态流转：pending -> running -> pass|fail|error|skip

⚠ Windows/macOS 使用 spawn 启动子进程，调用 submit_task() 的入口脚本**必须**带
  `if __name__ == "__main__":` 保护（app.py 已满足）。否则 spawn 会重新导入入口模块，
  导致递归提交任务甚至 RuntimeError("An attempt has been made to start a new process
  before the current process has finished its bootstrapping phase")。
"""

import multiprocessing as mp
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional

from db import create_task, now_str, update_task
from env_factory import build_env_file, cleanup_env_file
from models import TaskStatus, normalize_result
from tests_registry import get_test
from worker import run_case

BASE_DIR = Path(__file__).resolve().parent


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _log_dir() -> Path:
    raw = (os.environ.get("LOG_DIR") or "").strip() or "./logs"
    p = Path(raw)
    return p if p.is_absolute() else BASE_DIR / p


#: 线程池并发上限
MAX_WORKERS = _env_int("MAX_WORKERS", 4)
#: 单任务硬超时上限（秒），0 表示不限制
TASK_TIMEOUT_DEFAULT = _env_int("TASK_TIMEOUT_DEFAULT", 600)
#: 用例自身 timeout 之上给的宽限（秒），用于 SSH 建连/日志落盘
TASK_TIMEOUT_GRACE = _env_int("TASK_TIMEOUT_GRACE", 30)
#: 未指定 env 时的默认基础 env
DEFAULT_ENV = (os.environ.get("DEFAULT_ENV") or "dev").strip()

_pool: Optional[ThreadPoolExecutor] = None
_pool_lock = threading.Lock()
_futures: Dict[str, Any] = {}
_futures_lock = threading.Lock()


def task_log_path(task_id: str) -> Path:
    """该任务的日志文件路径：<LOG_DIR>/<task_id>.log"""
    return _log_dir() / f"{task_id}.log"


def get_executor() -> ThreadPoolExecutor:
    """惰性创建全局线程池（单例）。"""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(
                max_workers=MAX_WORKERS, thread_name_prefix="task"
            )
        return _pool


def _effective_timeout(case_timeout: Optional[int]) -> Optional[int]:
    """任务级超时：用例 timeout + 宽限，再受 TASK_TIMEOUT_DEFAULT 硬上限约束。"""
    try:
        case_to = int(case_timeout) if case_timeout else 0
    except (TypeError, ValueError):
        case_to = 0

    eff = case_to + TASK_TIMEOUT_GRACE if case_to > 0 else None
    hard = TASK_TIMEOUT_DEFAULT
    if hard and hard > 0:
        eff = hard if eff is None else min(eff, hard)
    return eff


def submit_task(test_id: str, dut_ip: str,
                params: Optional[Dict[str, Any]] = None) -> str:
    """提交任务并立即返回 task_id（不等待执行）。

    抛出的异常由 app 层转成 HTTP 4xx/5xx：
      - KeyError      : test_id 未注册
      - ValueError    : 入参非法
    """
    spec = get_test(test_id)
    if spec is None:
        raise KeyError(f"测试项未注册: {test_id}")

    dut_ip = (dut_ip or "").strip()
    if not dut_ip:
        raise ValueError("dut_ip 不能为空")

    task_id = uuid.uuid4().hex[:16]
    # 先落 pending 再提交，保证 /api/tasks/{id} 立刻可查
    create_task(task_id, test_id, dut_ip, status=TaskStatus.PENDING)

    # 日志文件提前建好，日志接口在任务刚提交时也能立即返回空内容而不是 404
    lp = task_log_path(task_id)
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.touch(exist_ok=True)

    fut = get_executor().submit(_run_task, task_id, spec, dut_ip, dict(params or {}))
    with _futures_lock:
        _futures[task_id] = fut
    fut.add_done_callback(lambda f: _on_done(task_id, f))
    return task_id


def _on_done(task_id: str, fut: Any) -> None:
    """任务线程结束回调：把线程里逃逸的异常打出来，并释放登记。"""
    with _futures_lock:
        _futures.pop(task_id, None)
    try:
        exc = fut.exception()
    except Exception:
        exc = None
    if exc is not None:
        print(f"[executor] 任务 {task_id} 线程异常: {type(exc).__name__}: {exc}")


def _safe_update(task_id: str, **fields: Any) -> bool:
    """落库重试包装。

    任务落终态是整个链路的最后一环，必须尽最大努力成功：DB 短暂 busy 时重试，
    彻底失败也要在服务端打印出来（否则任务会一直挂在 running，前端无感知）。
    """
    for attempt in range(3):
        try:
            update_task(task_id, **fields)
            return True
        except Exception as exc:
            print(f"[executor] 更新任务 {task_id} 失败(第{attempt + 1}次): "
                  f"{type(exc).__name__}: {exc}")
            time.sleep(0.2 * (attempt + 1))
    return False


def _run_task(task_id: str, spec: Dict[str, Any], dut_ip: str,
              params: Dict[str, Any]) -> None:
    """池线程内的实际执行体。任何路径都必须把任务落到终态。"""
    status = TaskStatus.ERROR
    message = "任务异常中止"
    env_path: Optional[Path] = None

    _safe_update(task_id, status=TaskStatus.RUNNING, started_at=now_str())

    try:
        base_env = (spec.get("env") or DEFAULT_ENV).strip() or DEFAULT_ENV
        env_path = build_env_file(task_id, dut_ip, base_env, params)

        target = spec["func"].target
        log_path = task_log_path(task_id)
        timeout = _effective_timeout(spec.get("timeout"))

        ctx = mp.get_context("spawn")
        q = ctx.Queue()
        proc = ctx.Process(
            target=run_case,
            args=(task_id, spec["test_id"], target, str(env_path),
                  str(log_path), q),
            name=f"task-{task_id}",
        )
        proc.start()
        proc.join(timeout)

        if proc.is_alive():
            # 超时：terminate 是给子进程（含其 SSH 连接与用例线程）统一收尸
            proc.terminate()
            proc.join(5)
            if proc.is_alive():
                try:
                    proc.kill()
                except Exception:
                    pass
                proc.join(3)
            status = TaskStatus.ERROR
            message = f"任务超时（{timeout}s），用例子进程已强制终止"
        else:
            try:
                raw_status, raw_msg, child_pid = q.get(timeout=10)
                status = normalize_result(raw_status)
                message = raw_msg or ""
            except Exception:
                status = TaskStatus.ERROR
                message = f"未取到用例结果（子进程 exitcode={proc.exitcode}）"

    except Exception as exc:                       # 环境构造/进程创建失败
        status = TaskStatus.ERROR
        message = f"调度失败: {type(exc).__name__}: {exc}"
    finally:
        cleanup_env_file(env_path)
        ok = _safe_update(
            task_id,
            status=status,
            result=status,
            message=message,
            finished_at=now_str(),
        )
        if not ok:
            print(f"[executor] 严重: 任务 {task_id} 落库失败，DB 中仍为中间态")


def shutdown_executor(wait: bool = False) -> None:
    """优雅停机：不再接新任务，按需等待在跑任务。"""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.shutdown(wait=wait, cancel_futures=True)
            _pool = None


def pool_stats() -> Dict[str, int]:
    """供 /health 观察线程池占用。"""
    with _futures_lock:
        running = len(_futures)
    return {"max_workers": MAX_WORKERS, "in_flight": running}


if __name__ == "__main__":
    import time
    from db import init_db, get_task

    init_db()
    tid = submit_task("FRU_CHECK", "192.168.1.110")
    print("task_id:", tid)
    for _ in range(30):
        t = get_task(tid)
        print(t.status, t.result, (t.message or "")[:80])
        if t.status in TaskStatus.TERMINAL:
            break
        time.sleep(1)
    print("log:", task_log_path(tid))
    shutdown_executor()
