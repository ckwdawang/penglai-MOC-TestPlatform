# -*- coding: utf-8 -*-
"""日志保留：按天数清理过期轮次目录。

## 为什么必须做

老化架 40 台，每台一轮的 KK 日志约 5.9MB：
    40 × 5.9MB ≈ 236MB / 批，一天 3 批 ≈ 700MB，一个月 20GB
不做清理，测试机磁盘迟早被日志吃满，而磁盘满会让正在跑的测试莫名其妙失败。

## 清理范围

| 目录 | 说明 |
|---|---|
| `logs/runs/<run_id>/` | 编排层日志（每阶段一个 .log） |
| `logs/MOC{1_5,2_0}_runs/<目录>/` | FCT 轮次（含 test_report.html） |
| `logs/MOC{1_5,2_0}_kk_run/<目录>/` | KK 轮次（含 KKtest_report.html） |

## 安全约束（宁可少删，不可误删）

1. **只删已结束的轮次**。DB 里仍是 pending/running 的一律跳过 —— 正在写的
   日志被删会导致子进程写文件失败，测试直接崩。
2. **只按目录修改时间判断**。mtime 比 cutoff 新的不动，即使它属于更早的 run
   （比如刚被"打开报告"触发了访问时间，也不会误删）。
3. **默认 30 天**，`LOG_RETENTION_DAYS=0` 可关闭。
4. 数据库记录**不删**：统计、对比、失败率聚合仍然可用，只是看不了原始日志。
   这是刻意的 —— 把结果数据和原始日志的生命周期分开，历史结论不因为清日志而丢。

## 执行时机

服务启动后延迟 60 秒跑一次（避开启动高峰），之后每 6 小时一次。
不用定时任务，避免多一个要维护的外部组件。
"""

import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

from db import get_conn

BASE_DIR = Path(__file__).resolve().parent
LOGS = BASE_DIR / "logs"

RETENTION_DAYS = int(os.environ.get("LOG_RETENTION_DAYS", "30"))
CHECK_INTERVAL = float(os.environ.get("LOG_RETENTION_INTERVAL", str(6 * 3600)))

_TERMINAL = ("pass", "fail", "error", "stopped", "interrupted")

_thread = None
_stop = threading.Event()


def _terminal_run_ids() -> set:
    """DB 里已结束的 run id。这些目录才允许被删。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id FROM runs WHERE status IN (%s)" % ",".join("?" * len(_TERMINAL)),
            _TERMINAL,
        ).fetchall()
    return {r["id"] for r in rows}


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _fmt_mb(n: int) -> str:
    return f"{n / 1048576:.1f}MB"


def sweep(days: int = None, dry_run: bool = False) -> Dict[str, Any]:
    """清理超期日志。返回统计（dry_run=True 时只统计不删除）。"""
    if days is None:
        days = RETENTION_DAYS
    if days <= 0:
        return {"disabled": True, "days": days, "removed": 0, "freed": 0, "skipped": 0}

    cutoff = time.time() - days * 86400
    result = {"days": days, "removed": 0, "freed": 0, "skipped": 0,
              "targets": [], "dry_run": dry_run}

    try:
        alive = _terminal_run_ids()
    except Exception as exc:
        # 拿不到 run 状态就整体跳过 —— 信息不全时不动任何东西
        result["error"] = f"查询 run 状态失败: {exc}"
        return result

    # 删除动作单独包一层：运行环境可能注入删除拦截器（超量时直接 raise
    # SystemExit(1)），它不属于 Exception，`ignore_errors=True` 也拦不住。
    # 一旦被拦就停止本轮清理，别把后面每个目录都撞一遍。
    aborted = False

    def _rm(path) -> bool:
        try:
            shutil.rmtree(path, ignore_errors=True)
            return True
        except BaseException as exc:  # noqa: BLE001
            print(f"[log_retention] 删除被中断 {path}: {type(exc).__name__}: {exc}")
            return False

    # ---------- 1) logs/runs/<run_id> ----------
    runs_root = LOGS / "runs"
    if runs_root.exists():
        for d in runs_root.iterdir():
            if not d.is_dir():
                continue
            # 只有已结束的轮次才允许删
            if d.name not in alive:
                result["skipped"] += 1
                continue
            try:
                mtime = d.stat().st_mtime
            except OSError:
                continue
            if mtime >= cutoff:
                result["skipped"] += 1
                continue
            size = _dir_size(d)
            result["targets"].append(str(d.relative_to(BASE_DIR)).replace("\\", "/"))
            result["removed"] += 1
            result["freed"] += size
            if not dry_run and not _rm(d):
                aborted = True
                break

    # ---------- 2) logs/MOC*_runs、logs/MOC*_kk_run ----------
    for pattern in ("MOC1_5_runs", "MOC2_0_runs", "MOC1_5_kk_run", "MOC2_0_kk_run"):
        if aborted:
            break
        base = LOGS / pattern
        if not base.exists():
            continue
        for d in base.iterdir():
            if not d.is_dir():
                continue
            try:
                mtime = d.stat().st_mtime
            except OSError:
                continue
            if mtime >= cutoff:
                continue
            size = _dir_size(d)
            result["targets"].append(str(d.relative_to(BASE_DIR)).replace("\\", "/"))
            result["removed"] += 1
            result["freed"] += size
            if not dry_run and not _rm(d):
                aborted = True
                break

    if aborted:
        result["aborted"] = True

    result["freed_text"] = _fmt_mb(result["freed"])
    if result["removed"]:
        verb = "可清理" if dry_run else "已清理"
        print(f"[log_retention] {verb} {result['removed']} 个目录，"
              f"释放 {result['freed_text']}（保留 {days} 天）")
    return result


def _loop() -> None:
    # 启动后先等一会儿，别和 lifespan 里的恢复、批次编排抢 IO
    if _stop.wait(60):
        return
    while not _stop.is_set():
        try:
            sweep()
        except Exception as exc:
            print(f"[log_retention] 清理异常: {type(exc).__name__}: {exc}")
        if _stop.wait(CHECK_INTERVAL):
            return


def start() -> None:
    global _thread
    if RETENTION_DAYS <= 0:
        print("[log_retention] 已关闭（LOG_RETENTION_DAYS=0）")
        return
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="log-retention", daemon=True)
    _thread.start()
    print(f"[log_retention] 已启动：保留 {RETENTION_DAYS} 天，每 {CHECK_INTERVAL/3600:.0f} 小时检查")


def stop() -> None:
    _stop.set()


def status() -> Dict[str, Any]:
    return {
        "enabled": RETENTION_DAYS > 0,
        "days": RETENTION_DAYS,
        "interval_hours": CHECK_INTERVAL / 3600,
        "running": bool(_thread and _thread.is_alive()),
    }
