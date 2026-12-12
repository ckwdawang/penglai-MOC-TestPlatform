#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
runs 存储层：一轮测试（run）与其阶段（stage）的持久化 + DUT 独占锁

与 db.py 的关系：
  db.py 管"单个测试项任务"（tasks 表，昨天那套 API 用）；
  本模块管"整轮测试"（runs / run_stages 表，web 平台用）。两者互不干扰，
  共用 db.get_conn() 提供的线程内复用连接与写锁。

状态机：
  run:    pending -> running -> pass | fail | error | stopped | interrupted
  stage:  pending -> running -> pass | fail | error | skipped | stopped

DUT 独占：
  同一台 DUT 同时只允许一个未结束的 run。用**部分唯一索引**兜底，
  同时在代码里先查一次给出友好报错（索引冲突时抛 IntegrityError）。
"""

import sqlite3
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from db import get_conn, now_str


class DutBusyError(ValueError):
    """DUT 已被一个未结束的 run 占用。

    为什么单独定义：批次提交时，"这台正在跑"和"这台配置错了"是两种完全不同的
    情况 —— 前者应当**跳过并继续其他机位**，后者是真错误需要人工修配置。
    两者都退化成 ValueError 的话，调用方只能靠匹配错误文案来区分，太脆。

    仍继承 ValueError，保持既有 `except ValueError` 调用方不受影响。
    """

    def __init__(self, message: str, dut_id: str = "", holder_run: str = ""):
        super().__init__(message)
        self.dut_id = dut_id
        self.holder_run = holder_run


class RunStatus:
    PENDING = "pending"
    RUNNING = "running"
    PASS = "pass"
    FAIL = "fail"
    ERROR = "error"
    STOPPED = "stopped"
    INTERRUPTED = "interrupted"

    TERMINAL = (PASS, FAIL, ERROR, STOPPED, INTERRUPTED)
    ACTIVE = (PENDING, RUNNING)
    ALL = ACTIVE + TERMINAL


class StageStatus:
    PENDING = "pending"
    RUNNING = "running"
    PASS = "pass"
    FAIL = "fail"
    ERROR = "error"
    SKIPPED = "skipped"
    STOPPED = "stopped"

    TERMINAL = (PASS, FAIL, ERROR, SKIPPED, STOPPED)


#: run 表允许被外部更新的列
RUN_UPDATABLE = {
    "status", "exit_code", "log_dir", "report_dir", "error_msg",
    "started_at", "finished_at", "stages", "sn", "test_mode", "kk_version",
    "plan_suite", "round_stamp", "lot_id", "resume",
}
#: run_stages 表允许被更新的列
STAGE_UPDATABLE = {"status", "exit_code", "log_path", "started_at", "finished_at"}


CREATE_RUNS = """
CREATE TABLE IF NOT EXISTS runs (
    id          TEXT PRIMARY KEY,
    dut_id      TEXT NOT NULL,
    os_ip       TEXT,
    slot_code   TEXT,
    station     TEXT,
    suite       TEXT,
    plan_suite  TEXT,
    sn          TEXT,
    test_mode   TEXT,
    stages      TEXT,
    kk_version  TEXT,
    status      TEXT,
    exit_code   INTEGER,
    log_dir     TEXT,
    report_dir  TEXT,
    operator    TEXT,
    error_msg   TEXT,
    skip_env_check INTEGER DEFAULT 0,
    round_stamp TEXT,
    lot_id      TEXT,
    resume      INTEGER DEFAULT 0,
    created_at  TEXT,
    started_at  TEXT,
    finished_at TEXT
)
"""

CREATE_STAGES = """
CREATE TABLE IF NOT EXISTS run_stages (
    run_id      TEXT NOT NULL,
    stage       TEXT NOT NULL,
    status      TEXT,
    exit_code   INTEGER,
    log_path    TEXT,
    started_at  TEXT,
    finished_at TEXT,
    PRIMARY KEY (run_id, stage)
)
"""

INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_runs_created_at ON runs(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_runs_dut_id ON runs(dut_id)",
    "CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status)",
)

#: 部分唯一索引：同一台 DUT（按 OS IP 判定）同时只能有一个未结束的 run
#: 用 IP 而不是 dut_id 做锁键，因为同一台机器可能挂多个 profile（MOC2.0 / MOC1.5）
#: SQLite 3.8+ 支持部分索引；老版本不支持时退回纯代码校验
ACTIVE_UNIQUE_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_runs_active "
    "ON runs(os_ip) WHERE status IN ('pending','running')"
)


def init_runs_db() -> None:
    """建表 + 索引 + 轻量迁移。幂等。"""
    with get_conn(write=True) as conn:
        conn.execute(CREATE_RUNS)
        conn.execute(CREATE_STAGES)
        for sql in INDEXES:
            conn.execute(sql)
        try:
            conn.execute(ACTIVE_UNIQUE_INDEX)
        except sqlite3.OperationalError:
            # 老版本 SQLite 不支持部分索引，仅靠代码层校验
            pass
        # 轻量迁移：老库没有 skip_env_check / round_stamp 列时补上
        # （SQLite 不支持 IF NOT EXISTS 加列，只能用 table_info 判断）
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
        if "skip_env_check" not in cols:
            conn.execute("ALTER TABLE runs ADD COLUMN skip_env_check INTEGER DEFAULT 0")
        if "round_stamp" not in cols:
            # 本轮实际使用的轮次目录标识（logs/MOC*_runs/<SN>_<round_stamp>/）
            # 多 DUT 并发时靠它定位报告，事后排查也靠它对上目录
            conn.execute("ALTER TABLE runs ADD COLUMN round_stamp TEXT")
        if "lot_id" not in cols:
            # 所属批次（老化架整批上架时，一次提交的 N 台属于同一 lot）
            conn.execute("ALTER TABLE runs ADD COLUMN lot_id TEXT")
        if "resume" not in cols:
            # KK 断点续跑标记：为 1 时 KK 阶段加 --kk-resume，
            # 接管 DUT 上已在跑的进程，不重新开始一轮 9 小时的老化
            conn.execute("ALTER TABLE runs ADD COLUMN resume INTEGER DEFAULT 0")
        if "slot_code" not in cols:
            # 下发那一刻的物理槽位快照（R2-S3）。机位档案可能被退役/删除/
            # 换位置，槽位号只存在于 dut_profiles 一张表里；不快照的话，
            # 事后查"这台机器当时在第几排第几个"就永久丢失了。
            conn.execute("ALTER TABLE runs ADD COLUMN slot_code TEXT")
        if "station" not in cols:
            # 本轮实际使用的机台配置 id（config/stations/<id>.yaml）。
            # 与 slot_code 同理：机位改绑/删除后，历史仍能查到"当时按哪套
            # 机台配置采集的变量"。为空表示这轮走的是旧的 env 路径。
            conn.execute("ALTER TABLE runs ADD COLUMN station TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_runs_lot ON runs(lot_id)")


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


def _row_to_run(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    if d.get("stages"):
        d["stages"] = [s for s in str(d["stages"]).split(",") if s]
    else:
        d["stages"] = []
    d["finished"] = d.get("status") in RunStatus.TERMINAL
    return d


# ============================ run ============================

def create_run(dut_id: str, suite: str, sn: str = "", test_mode: str = "formal",
               stages: Optional[List[str]] = None, kk_version: str = "",
               operator: str = "", os_ip: str = "",
               plan_suite: str = "", run_id: str = "",
               skip_env_check: bool = False,
               lot_id: str = "", slot_code: str = "",
               station: str = "") -> Dict[str, Any]:
    """创建一轮测试（pending）。该 OS IP 已被占用时抛 ValueError。

    suite      : 用户选择的原始 suite（写进历史，便于阅读）
    plan_suite : 实际执行的 suite（勾选测试项时为临时 suite 名）
    run_id     : 允许外部预生成 id（便于先生成临时 plan 文件名）
    lot_id     : 所属批次；为空表示单台提交
    slot_code  : 下发那一刻的物理槽位快照，由 run_manager 从 profile 拷过来。
                 刻意做成快照而不是关联查询：槽位会变（换板、退役、复用），
                 历史必须保留"当时在哪"，否则排查老化架问题时对不上位置。
    """
    run_id = run_id or new_run_id()
    stage_list = stages or ["fct"]
    created = now_str()

    occupied = get_active_run(os_ip=os_ip) if os_ip else get_active_run(dut_id=dut_id)
    if occupied:
        raise DutBusyError(
            f"{os_ip or dut_id} 正在执行 run {occupied['id']}"
            f"（{occupied['dut_id']}，{occupied['status']}，"
            f"开始于 {occupied.get('started_at') or occupied['created_at']}）",
            dut_id=dut_id, holder_run=occupied["id"],
        )

    try:
        with get_conn(write=True) as conn:
            conn.execute(
                "INSERT INTO runs (id, dut_id, os_ip, slot_code, station, suite, plan_suite,"
                " sn, test_mode, stages, kk_version, status, exit_code, log_dir,"
                " report_dir, operator, error_msg, skip_env_check, lot_id,"
                " created_at, started_at, finished_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,NULL,?,NULL,?,?,?,NULL,NULL)",
                (run_id, dut_id, os_ip or None, slot_code or None, station or None, suite,
                 plan_suite or suite, sn, test_mode,
                 ",".join(stage_list), kk_version, RunStatus.PENDING,
                 f"logs/runs/{run_id}", operator, 1 if skip_env_check else 0,
                 lot_id or None, created),
            )
            for st in stage_list:
                conn.execute(
                    "INSERT INTO run_stages (run_id, stage, status, exit_code,"
                    " log_path, started_at, finished_at) VALUES (?,?,?,NULL,?,NULL,NULL)",
                    (run_id, st, StageStatus.PENDING, f"logs/runs/{run_id}/{st}.log"),
                )
    except sqlite3.IntegrityError:
        # 并发下单时由部分唯一索引兜住
        raise DutBusyError(f"{os_ip or dut_id} 已有未结束的测试在运行", dut_id=dut_id)

    run = get_run(run_id)
    assert run is not None
    return run


def update_run(run_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    sets = {k: v for k, v in fields.items() if k in RUN_UPDATABLE}
    if not sets:
        return get_run(run_id)
    sql = "UPDATE runs SET " + ", ".join(f"{k} = ?" for k in sets) + " WHERE id = ?"
    with get_conn(write=True) as conn:
        conn.execute(sql, list(sets.values()) + [run_id])
    return get_run(run_id)


def get_run(run_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    return _row_to_run(row) if row else None


def get_active_run(dut_id: Optional[str] = None,
                   os_ip: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """当前未结束的 run（用于占用提示）。按 os_ip 或 dut_id 查。"""
    where, args = [], []
    if os_ip:
        where.append("os_ip = ?")
        args.append(os_ip)
    elif dut_id:
        where.append("dut_id = ?")
        args.append(dut_id)
    else:
        return None
    sql = ("SELECT * FROM runs WHERE " + " AND ".join(where)
           + " AND status IN ('pending','running') ORDER BY created_at DESC LIMIT 1")
    with get_conn() as conn:
        row = conn.execute(sql, args).fetchone()
    return _row_to_run(row) if row else None


def list_runs(dut_id: Optional[str] = None, status: Optional[str] = None,
              limit: int = 20, offset: int = 0) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit or 20), 200))
    offset = max(0, int(offset or 0))
    where, args = [], []
    if dut_id:
        where.append("dut_id = ?")
        args.append(dut_id)
    if status:
        where.append("status = ?")
        args.append(status)
    sql = "SELECT * FROM runs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
    args.extend([limit, offset])
    with get_conn() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [_row_to_run(r) for r in rows]


def count_runs(dut_id: Optional[str] = None, status: Optional[str] = None) -> int:
    where, args = [], []
    if dut_id:
        where.append("dut_id = ?")
        args.append(dut_id)
    if status:
        where.append("status = ?")
        args.append(status)
    sql = "SELECT COUNT(1) AS c FROM runs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    with get_conn() as conn:
        row = conn.execute(sql, args).fetchone()
    return int(row["c"]) if row else 0


# ============================ stage ============================

def update_stage(run_id: str, stage: str, **fields: Any) -> None:
    sets = {k: v for k, v in fields.items() if k in STAGE_UPDATABLE}
    if not sets:
        return
    sql = ("UPDATE run_stages SET " + ", ".join(f"{k} = ?" for k in sets)
           + " WHERE run_id = ? AND stage = ?")
    with get_conn(write=True) as conn:
        conn.execute(sql, list(sets.values()) + [run_id, stage])


def list_stages(run_id: str) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM run_stages WHERE run_id = ?"
            " ORDER BY CASE stage WHEN 'fct' THEN 0 WHEN 'kk' THEN 1 ELSE 2 END",
            (run_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_run_with_stages(run_id: str) -> Optional[Dict[str, Any]]:
    run = get_run(run_id)
    if run is None:
        return None
    run["stages_detail"] = list_stages(run_id)
    return run


# ============================ 恢复 ============================

def recover_incomplete_runs() -> int:
    """服务重启：把遗留的 pending/running 的 run 与 stage 标为 interrupted。

    进程被杀时任务永远停在 running，必须纠正，否则页面一直显示"运行中"，
    而且 DUT 会被这条幽灵记录**永久占用**（部分唯一索引挡住后续提交）。
    """
    ts = now_str()
    total = 0
    with get_conn(write=True) as conn:
        cur = conn.execute(
            "UPDATE runs SET status = 'interrupted',"
            " error_msg = COALESCE(error_msg,'') || ' [服务重启，执行中断]',"
            " finished_at = ? WHERE status IN ('pending','running')",
            (ts,),
        )
        total += cur.rowcount
        conn.execute(
            "UPDATE run_stages SET status = 'stopped', finished_at = ?"
            " WHERE status IN ('pending','running')",
            (ts,),
        )
    return total


if __name__ == "__main__":
    from db import init_db
    init_db()
    init_runs_db()
    print("runs 表已就绪；恢复遗留:", recover_incomplete_runs())
    r = create_run("dut-demo", "v2.0", sn="SN123456", stages=["fct", "kk"])
    print("创建:", r["id"], r["status"], r["stages"])
    update_run(r["id"], status="pass", exit_code=0, finished_at=now_str())
    print("查询:", get_run_with_stages(r["id"]))
