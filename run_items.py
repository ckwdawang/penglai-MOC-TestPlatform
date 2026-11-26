#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试项级结果表（run_items）

为什么要这张表：
  runs / run_stages 只记录"这一轮整体 pass/fail"，抓不到"哪一项挂了"。
  19 轮历史里 FAIL 明细只存在于文本日志中，导致无法做失败率统计、无法只重跑失败项。
  本模块负责：从阶段日志解析每项结果 → 落库 → 供统计/对比/重跑使用。

解析来源（按优先级）：
  1) 汇总行：`\t(7-1) CHECK_SSD_Power_On_Hours_750 ==> FAIL    [耗时: 7.22s]`
  2) 结果行：`[结果] [7-1] CHECK_SSD_Power_On_Hours_750 -> FAIL, fail_msg: ... (耗时 7.22s)`
汇总行有干净的耗时；结果行带 fail_msg，两者按 (test_id) 合并。

幂等：同一 (run_id, stage, test_id) 覆盖写，可反复解析同一份日志。
"""

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

import log_decode
from db import get_conn

#: 汇总行：(id) Module ==> STATUS    [耗时: 1.23s]
_RE_SUMMARY = re.compile(
    r"\(([^)]+)\)\s+(\S+)\s+==>\s+(PASS|FAIL|SKIP|ERROR)\s*\[耗时:\s*([\d.]+)\s*s\]"
)
#: 结果行：[结果] [id] Module -> STATUS, fail_msg: ....(耗时 1.23s)
_RE_RESULT = re.compile(
    r"\[结果\]\s*\[([^\]]+)\]\s+(\S+)\s*->\s*(PASS|FAIL|SKIP|ERROR)\s*,\s*fail_msg:\s*(.*)$"
)
#: 结果行末尾的耗时
_RE_DURATION_TAIL = re.compile(r"\s*\(耗时\s*([\d.]+)\s*s\)\s*$")

_VALID = ("PASS", "FAIL", "SKIP", "ERROR")


CREATE_SQL = """
CREATE TABLE IF NOT EXISTS run_items (
    run_id      TEXT NOT NULL,
    stage       TEXT NOT NULL,
    test_id     TEXT NOT NULL,
    module      TEXT,
    status      TEXT,
    duration_ms INTEGER,
    message     TEXT,
    PRIMARY KEY (run_id, stage, test_id)
)
"""

INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_run_items_test_id ON run_items(test_id)",
    "CREATE INDEX IF NOT EXISTS idx_run_items_status  ON run_items(status)",
    "CREATE INDEX IF NOT EXISTS idx_run_items_run_id  ON run_items(run_id)",
)


def init_run_items_db() -> None:
    with get_conn(write=True) as conn:
        conn.execute(CREATE_SQL)
        for sql in INDEX_SQL:
            conn.execute(sql)


# ============================ 解析 ============================

def parse_stage_log(text: str) -> List[Dict[str, Any]]:
    """从一份阶段日志里解析出每项结果。

    返回 [{'test_id','module','status','duration_ms','message'}]，按首次出现顺序。
    同一项若在汇总行和结果行都出现，以汇总行的状态/耗时为准、结果行的 message 补齐。
    """
    found: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []

    for line in text.splitlines():
        m = _RE_SUMMARY.search(line)
        if m:
            tid, module, status, dur = m.group(1).strip(), m.group(2), m.group(3), m.group(4)
            item = found.get(tid)
            if item is None:
                item = {"test_id": tid, "module": module, "status": status,
                        "duration_ms": None, "message": ""}
                found[tid] = item
                order.append(tid)
            item["status"] = status
            try:
                item["duration_ms"] = int(float(dur) * 1000)
            except (TypeError, ValueError):
                pass
            continue

        m = _RE_RESULT.search(line)
        if m:
            tid, module, status, rest = (m.group(1).strip(), m.group(2),
                                         m.group(3), m.group(4))
            msg = rest or ""
            dm = _RE_DURATION_TAIL.search(msg)
            dur_ms = None
            if dm:
                try:
                    dur_ms = int(float(dm.group(1)) * 1000)
                except (TypeError, ValueError):
                    dur_ms = None
                msg = _RE_DURATION_TAIL.sub("", msg)
            item = found.get(tid)
            if item is None:
                item = {"test_id": tid, "module": module, "status": status,
                        "duration_ms": dur_ms, "message": msg.strip()[:500]}
                found[tid] = item
                order.append(tid)
            else:
                # 汇总行已给出状态/耗时，这里只补 message 与缺失字段
                if not item.get("message"):
                    item["message"] = msg.strip()[:500]
                if item.get("duration_ms") is None:
                    item["duration_ms"] = dur_ms
                if not item.get("module"):
                    item["module"] = module

    return [found[t] for t in order if found[t]["status"] in _VALID]


def save_run_items(run_id: str, stage: str,
                   items: Iterable[Dict[str, Any]]) -> int:
    """覆盖写入某轮某阶段的结果（幂等）。返回写入条数。"""
    rows = list(items)
    if not rows:
        return 0
    with get_conn(write=True) as conn:
        conn.execute("DELETE FROM run_items WHERE run_id = ? AND stage = ?",
                     (run_id, stage))
        conn.executemany(
            "INSERT OR REPLACE INTO run_items"
            " (run_id, stage, test_id, module, status, duration_ms, message)"
            " VALUES (?,?,?,?,?,?,?)",
            [(run_id, stage, it["test_id"], it.get("module") or "",
              it.get("status"), it.get("duration_ms"), it.get("message") or "")
             for it in rows],
        )
    return len(rows)


def parse_and_save_log(run_id: str, stage: str, log_path) -> int:
    """读日志 → 解析 → 落库（文件不存在返回 0）。"""
    text = log_decode.decode_file(log_path)
    if not text:
        return 0
    return save_run_items(run_id, stage, parse_stage_log(text))


# ============================ 查询 ============================

def get_run_items(run_id: str) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM run_items WHERE run_id = ? ORDER BY stage, test_id",
            (run_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def stats_by_item(dut_id: Optional[str] = None, days: int = 90) -> List[Dict[str, Any]]:
    """按 (测试项, 套件) 聚合：跑过几次、PASS/FAIL/SKIP 各几次、失败率、最近一次结论。

    必须带 suite 分组：v1.5 与 v2.0 的 test_id 体系不同（"17" vs "17-2"），
    但同一 id 在两套 testplan 里含义可能不同，混在一起统计会误导。
    """
    where = ["1=1"]
    args: List[Any] = []
    if dut_id:
        where.append("r.dut_id = ?")
        args.append(dut_id)
    if days and days > 0:
        where.append("r.created_at >= date('now', ?)")
        args.append(f"-{int(days)} day")

    sql = f"""
        SELECT i.test_id,
               r.suite                AS suite,
               MAX(i.module)          AS module,
               COUNT(1)               AS runs,
               SUM(i.status='PASS')   AS pass_n,
               SUM(i.status='FAIL')   AS fail_n,
               SUM(i.status='SKIP')   AS skip_n,
               SUM(i.status='ERROR')  AS error_n,
               MAX(r.created_at)      AS last_at
        FROM run_items i
        JOIN runs r ON r.id = i.run_id
        WHERE {' AND '.join(where)}
        GROUP BY i.test_id, r.suite
    """
    with get_conn() as conn:
        rows = conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            runs_n = d["runs"] or 0
            fail_n = d["fail_n"] or 0
            d["fail_rate"] = round(fail_n / runs_n * 100, 1) if runs_n else 0.0
            # 该项最近一次的结论（同套件内）
            q = ("SELECT i.status, i.run_id, r.created_at FROM run_items i"
                 " JOIN runs r ON r.id = i.run_id"
                 " WHERE i.test_id = ? AND r.suite = ?")
            p: List[Any] = [d["test_id"], d["suite"]]
            if dut_id:
                q += " AND r.dut_id = ?"
                p.append(dut_id)
            q += " ORDER BY r.created_at DESC LIMIT 1"
            last = conn.execute(q, p).fetchone()
            d["last_status"] = last["status"] if last else None
            d["last_run"] = last["run_id"] if last else None
            out.append(d)
    out.sort(key=lambda x: (-(x["fail_n"] or 0), -(x["runs"] or 0), x["suite"] or "", x["test_id"]))
    return out


def count_items_for_runs(run_ids: Iterable[str]) -> Dict[str, int]:
    """批量取每轮已解析的测试项条数（供列表页判断"这轮有没有可分析的数据"）。"""
    ids = [i for i in run_ids if i]
    if not ids:
        return {}
    placeholders = ",".join("?" * len(ids))
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT run_id, COUNT(1) AS c FROM run_items"
            f" WHERE run_id IN ({placeholders}) GROUP BY run_id",
            ids,
        ).fetchall()
    return {r["run_id"]: int(r["c"]) for r in rows}


def compare_runs(run_a: str, run_b: str) -> Dict[str, Any]:
    """对比两轮的测试项结果，用于"修完之后有没有变好"。"""
    with get_conn() as conn:
        a = {r["test_id"]: dict(r) for r in conn.execute(
            "SELECT test_id, module, status, duration_ms, message"
            " FROM run_items WHERE run_id = ?", (run_a,)).fetchall()}
        b = {r["test_id"]: dict(r) for r in conn.execute(
            "SELECT test_id, module, status, duration_ms, message"
            " FROM run_items WHERE run_id = ?", (run_b,)).fetchall()}

    rows = []
    for tid in sorted(set(a) | set(b)):
        ia, ib = a.get(tid), b.get(tid)
        sa = ia["status"] if ia else None
        sb = ib["status"] if ib else None
        if sa == sb:
            change = "same"
        elif sa is None:
            change = "added"
        elif sb is None:
            change = "removed"
        elif sa == "FAIL" and sb == "PASS":
            change = "fixed"
        elif sa == "PASS" and sb == "FAIL":
            change = "broke"
        else:
            change = "changed"
        rows.append({
            "test_id": tid,
            "module": (ia or ib or {}).get("module") or "",
            "status_a": sa, "status_b": sb, "change": change,
            "message_b": (ib or {}).get("message") or "",
        })

    # 变化优先展示：fixed/broke 在最前，same 殿后
    weight = {"fixed": 0, "broke": 1, "added": 2, "removed": 3, "changed": 4, "same": 5}
    rows.sort(key=lambda r: (weight[r["change"]], r["test_id"]))
    summary = {
        "total": len(rows),
        "fixed": sum(1 for r in rows if r["change"] == "fixed"),
        "broke": sum(1 for r in rows if r["change"] == "broke"),
        "added": sum(1 for r in rows if r["change"] == "added"),
        "removed": sum(1 for r in rows if r["change"] == "removed"),
        "changed": sum(1 for r in rows if r["change"] == "changed"),
        "same": sum(1 for r in rows if r["change"] == "same"),
    }
    return {"run_a": run_a, "run_b": run_b, "summary": summary, "items": rows}


def failed_items_of_run(run_id: str) -> List[str]:
    """该轮 FAIL/ERROR 的测试项 id（供"只重跑失败项"使用）。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT test_id FROM run_items"
            " WHERE run_id = ? AND status IN ('FAIL','ERROR') ORDER BY test_id",
            (run_id,),
        ).fetchall()
    return [r["test_id"] for r in rows]


def backfill() -> Tuple[int, int]:
    """把历史轮次的阶段日志补解析进表。返回 (处理轮次数, 写入条目数)。"""
    import os
    import runs as runs_mod

    init_run_items_db()
    handled = written = 0
    for r in runs_mod.list_runs(limit=1000):
        got = 0
        for stage in r.get("stages") or ["fct"]:
            log = os.path.join("logs", "runs", r["id"], f"{stage}.log")
            got += parse_and_save_log(r["id"], stage, log)
        if got:
            handled += 1
            written += got
    return handled, written


if __name__ == "__main__":
    h, w = backfill()
    print(f"回填完成: {h} 轮, {w} 条测试项记录")
    print("\n按项聚合（前 10）:")
    for row in stats_by_item()[:10]:
        print(f"  {row['test_id']:<8} {row['module'][:34]:<34} "
              f"跑{row['runs']}次 FAIL{row['fail_n']} 失败率{row['fail_rate']}% "
              f"最近={row['last_status']}")
