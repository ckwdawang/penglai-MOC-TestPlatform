#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
子进程执行体（multiprocessing spawn 的 target）

为什么必须用子进程：
  config.settings.ENV_CONFIG 是模块级全局（import 期按 MOC_ENV_FILE 定型），
  Log.logger 的 logger 是单例且 FileHandler 挂在全局 logger 上。
  若在线程里并发跑不同 DUT，这两个全局量会互相污染 —— 结果是三个任务连到同一台机器、
  日志写进同一个文件。放进独立子进程后，每个任务拥有自己的 ENV_CONFIG、自己的
  SessionManager（=独立的 SSH 连接池）、自己的日志文件，天然隔离。

本模块顶层只做轻量 import，绝不 import config.settings / Log.logger / 用例模块，
否则会在设置 MOC_ENV_FILE 之前就把 env 定死。
"""

import importlib
import logging
import os
import sys
import traceback
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

#: 平台日志格式，与 Log/logger.py 保持一致
_LOG_FMT = logging.Formatter(
    "[%(asctime)s][%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
)

#: message 落库上限，避免异常堆栈把 DB 撑大（完整堆栈在日志文件里）
_MSG_LIMIT = 4000


def _attach_file_log(log_path: str) -> logging.Handler:
    """把根 logger 的输出同时写到 logs/<task_id>.log。

    只挂根 logger：平台自己的 logger("AutoTest") 默认 propagate=True，其记录会冒泡到
    根 handler，因此用例日志只写一次（不会重复行）；同时第三方库(paramiko 等)的
    warning 也能一并收进来。平台原有的 test.log handler 不动 —— 即"保留原 logger 输出"。
    """
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_path, encoding="utf-8", mode="a")
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(_LOG_FMT)

    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > logging.INFO:
        root.setLevel(logging.INFO)

    # 平台 logger 若被调高到 WARNING 会丢掉 info，这里压回 INFO
    auto = logging.getLogger("AutoTest")
    if auto.level > logging.INFO:
        auto.setLevel(logging.INFO)
    return handler


def _shutdown_ssh() -> None:
    """任务结束关闭本进程内所有 SSH 长连接（不跨进程共享，安全）。"""
    try:
        from tool.session_manager import SessionManager
        SessionManager.close_all()
    except Exception:
        pass


def run_case(task_id: str, test_id: str, target: str, env_file: str,
             log_path: str, result_queue) -> None:
    """子进程入口：加载该任务的 env → 执行用例 → 结果放回队列。

    target 形如 "MOC2_0_FCT.FRU_CHECK:run_test"。
    任何异常（含 SystemExit/KeyboardInterrupt）都统一记为 error，由父进程落库。
    """
    status = "ERROR"
    message = "子进程异常退出"
    handler = None

    try:
        # ① 先定 env，再 import 任何会读 settings 的模块
        os.environ["MOC_ENV_FILE"] = env_file
        os.environ["MOC_TASK_ID"] = task_id

        handler = _attach_file_log(log_path)
        log = logging.getLogger("AutoTest")
        log.info("=" * 70)
        log.info(f"[task {task_id}] 开始执行 {test_id}  子进程 pid={os.getpid()}")
        log.info(f"[task {task_id}] env 文件: {env_file}")

        # ② 解析用例入口
        module_path, _, attr = target.partition(":")
        attr = attr or "run_test"
        log.info(f"[task {task_id}] import {module_path}")
        module = importlib.import_module(module_path)
        fn = getattr(module, attr, None)
        if not callable(fn):
            raise RuntimeError(f"用例模块 {module_path} 未定义可调用的 {attr}()")

        # ③ 执行
        ret = fn()
        if isinstance(ret, (tuple, list)) and len(ret) == 2:
            raw_status, msg = ret
        else:
            raw_status, msg = "ERROR", f"run_test() 返回值异常: {ret!r}"

        from models import normalize_result
        status = normalize_result(raw_status)
        message = str(msg).strip() if msg else ""

        log.info(f"[task {task_id}] 执行结束: status={raw_status} -> {status}")
        log.info(f"[task {task_id}] message: {message}")

    except BaseException:                      # noqa: BLE001 - 兜底所有异常
        status = "ERROR"
        message = f"执行异常: {traceback.format_exc()}"
        try:
            logging.getLogger("AutoTest").error(f"[task {task_id}] {message}")
        except Exception:
            pass
        try:
            sys.stderr.write(message + "\n")
        except Exception:
            pass

    finally:
        _shutdown_ssh()

        # 把异常堆栈完整写进日志，但落库只保留尾部摘要
        short_msg = message
        if len(short_msg) > _MSG_LIMIT:
            short_msg = "..." + short_msg[-_MSG_LIMIT:]

        # 先把结果写进队列并等 feeder 线程刷新完，再退出进程。
        # multiprocessing.Queue 的 put 是靠后台线程刷出的，进程若立刻退出会丢数据。
        try:
            result_queue.put((status, short_msg, os.getpid()))
            result_queue.close()
            result_queue.join_thread()
        except Exception:
            pass

        try:
            if handler is not None:
                handler.flush()
        except Exception:
            pass
        try:
            logging.shutdown()
        except Exception:
            pass
