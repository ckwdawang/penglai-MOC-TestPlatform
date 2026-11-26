#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SQLite 数据访问层

职责：建表 + tasks 表的四个 CRUD 函数（create_task / update_task / get_task / list_tasks）

设计要点：
  - DB 路径来自环境变量 DB_PATH，默认 <项目根>/data/test.db；相对路径按项目根解析，
    避免不同工作目录下跑到两个库。
  - 连接按线程复用（threading.local），不做"每次操作开关连接"——在 Windows 上频繁
    开关同一个库、WAL 的 -wal/-shm 被反复创建回收，会偶发 SQLITE_READONLY
    ("attempt to write a readonly database")。
  - 写操作加进程内锁串行化，配合 busy_timeout 抵御跨进程并发；本服务的写都是
    毫秒级小事务，串行化代价可以忽略。
  - 所有 SQL 使用参数绑定，不做字符串拼接。
"""

import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from models import Task

BASE_DIR = Path(__file__).resolve().parent


def _resolve_db_path() -> Path:
    raw = (os.environ.get("DB_PATH") or "").strip() or "./data/test.db"
    p = Path(raw)
    if not p.is_absolute():
        p = BASE_DIR / p
    return p


DB_PATH = _resolve_db_path()

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
    id          TEXT PRIMARY KEY,
    test_id     TEXT,
    dut_ip      TEXT,
    status      TEXT,
    result      TEXT,
    message     TEXT,
    created_at  TEXT,
    started_at  TEXT,
    finished_at TEXT
)
"""

INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_tasks_test_id    ON tasks(test_id)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_status     ON tasks(status)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at DESC)",
)

#: 每线程一条长连接（不共享 cursor，线程安全）
_local = threading.local()
#: 写操作串行锁（进程内）
_write_lock = threading.Lock()
#: 写失败重试次数
_RETRY = 3


def now_str() -> str:
    """统一时间格式：本地时间 ISO8601（秒级），可直接按字符串排序。"""
    return datetime.now().isoformat(timespec="seconds")


def _thread_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=8000")
        _local.conn = conn
    return conn


@contextmanager
def get_conn(write: bool = False):
    """取当前线程连接；write=True 时先拿进程内写锁。

    退出时提交（异常则回滚）。连接本身不在退出时关闭，留给线程复用。
    """
    conn = _thread_conn()
    lock = _write_lock if write else None
    if lock is not None:
        lock.acquire()
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        if lock is not None:
            lock.release()


def init_db() -> Path:
    """建表 + 索引 + 一次性切 WAL。幂等，可重复调用。返回实际使用的 DB 路径。"""
    with get_conn(write=True) as conn:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            # 抢不到锁不致命，退回默认 journal 模式即可
            pass
        conn.execute(CREATE_SQL)
        for sql in INDEX_SQL:
            conn.execute(sql)
    return DB_PATH


def create_task(task_id: str, test_id: str, dut_ip: str,
                status: str = "pending") -> Task:
    """插入一条 pending 任务（带重试）。"""
    created = now_str()
    last_exc: Optional[Exception] = None
    for attempt in range(_RETRY):
        try:
            with get_conn(write=True) as conn:
                conn.execute(
                    "INSERT INTO tasks (id, test_id, dut_ip, status, result, message,"
                    " created_at, started_at, finished_at)"
                    " VALUES (?, ?, ?, ?, NULL, NULL, ?, NULL, NULL)",
                    (task_id, test_id, dut_ip, status, created),
                )
            return Task(id=task_id, test_id=test_id, dut_ip=dut_ip,
                        status=status, created_at=created)
        except sqlite3.OperationalError as exc:
            last_exc = exc
            time.sleep(0.15 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def update_task(task_id: str, **fields: Any) -> Optional[Task]:
    """按字段更新任务（带重试）；返回更新后的 Task，任务不存在返回 None。

    仅允许更新白名单列，防止外部传入任意列名。
    """
    allowed = {"status", "result", "message", "started_at", "finished_at"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return get_task(task_id)

    sql = "UPDATE tasks SET " + ", ".join(f"{k} = ?" for k in sets) + " WHERE id = ?"
    args = list(sets.values()) + [task_id]

    last_exc: Optional[Exception] = None
    for attempt in range(_RETRY):
        try:
            with get_conn(write=True) as conn:
                cur = conn.execute(sql, args)
                if cur.rowcount == 0:
                    return None
            return get_task(task_id)
        except sqlite3.OperationalError as exc:
            last_exc = exc
            time.sleep(0.15 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def get_task(task_id: str) -> Optional[Task]:
    """按 id 查询单条任务。"""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return Task.from_row(row) if row else None


def list_tasks(test_id: Optional[str] = None, status: Optional[str] = None,
               limit: int = 20, offset: int = 0) -> List[Task]:
    """历史任务列表，按创建时间倒序。

    test_id / status 为空表示不过滤；limit 做上下限保护（1~200）。
    """
    limit = max(1, min(int(limit or 20), 200))
    offset = max(0, int(offset or 0))

    where, args = [], []
    if test_id:
        where.append("test_id = ?")
        args.append(test_id)
    if status:
        where.append("status = ?")
        args.append(status)
    sql = "SELECT * FROM tasks"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
    args.extend([limit, offset])

    with get_conn() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [Task.from_row(r) for r in rows]


def count_tasks(test_id: Optional[str] = None, status: Optional[str] = None) -> int:
    """与 list_tasks 相同过滤条件下的总数（供分页使用）。"""
    where, args = [], []
    if test_id:
        where.append("test_id = ?")
        args.append(test_id)
    if status:
        where.append("status = ?")
        args.append(status)
    sql = "SELECT COUNT(1) AS c FROM tasks"
    if where:
        sql += " WHERE " + " AND ".join(where)
    with get_conn() as conn:
        row = conn.execute(sql, args).fetchone()
    return int(row["c"]) if row else 0


def reset_incomplete_tasks() -> int:
    """服务重启时纠正遗留的未完成任务。返回受影响行数。

    - running：进程被杀时任务永远停在 running，重启后必须纠正，否则前端一直显示"运行中"。
    - pending：线程池里的任务随进程消失，永远不会被执行，同样置为 error。
    """
    total = 0
    with get_conn(write=True) as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = 'error', result = 'error',"
            " message = COALESCE(message,'') || ' [服务重启，任务中断]',"
            " finished_at = ? WHERE status = 'running'",
            (now_str(),),
        )
        total += cur.rowcount
        cur = conn.execute(
            "UPDATE tasks SET status = 'error', result = 'error',"
            " message = COALESCE(message,'') || ' [服务重启，任务未执行]',"
            " finished_at = ? WHERE status = 'pending'",
            (now_str(),),
        )
        total += cur.rowcount
    return total


if __name__ == "__main__":
    path = init_db()
    print(f"DB 已初始化: {path}")
    print("任务数:", count_tasks())
