# -*- coding: utf-8 -*-
"""
物料记录生成模块
测试完成后生成: data/material/material_<SN>_<时间戳>.json + material_log.csv 追加
debug 模式(无 SN)文件名记为 material_DEBUG_<时间戳>.json
"""
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from tool.sn_binder import load_sn_config

CSV_HEADER = [
    "generated_at", "sn", "test_mode", "suite", "mode",
    "dut_host", "bmc_host", "operator", "station",
    "test_start", "test_end", "fct_result", "kk_result", "final_result",
    "fct_log_dir", "kk_log_dir",
]


def _overall_times(session):
    starts = [t for t in (session.get("fct_start"), session.get("kk_start")) if t]
    ends = [t for t in (session.get("fct_end"), session.get("kk_end")) if t]
    return (min(starts) if starts else ""), (max(ends) if ends else "")


def generate_material(session):
    """基于 SESSION 上下文生成物料记录, 返回 (json路径, csv路径) 或 None"""
    cfg = load_sn_config()
    mat = cfg.get("material") or {}
    if not mat.get("enable", True):
        return None

    sn = (session.get("sn") or "").strip()
    tag = sn or "DEBUG"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = BASE_DIR / mat.get("dir", "data/material")
    out_dir.mkdir(parents=True, exist_ok=True)

    test_start, test_end = _overall_times(session)
    fct_result = session.get("fct_result", "")
    kk_result = session.get("kk_result", "")
    results = [r for r in (fct_result, kk_result) if r]
    final_result = ("FAIL" if "FAIL" in results else "PASS") if results else ""

    record = {
        "sn": sn,
        "test_mode": session.get("test_mode", ""),
        "suite": session.get("suite", ""),
        "mode": session.get("mode", ""),
        "dut_host": session.get("dut_host", ""),
        "bmc_host": session.get("bmc_host", ""),
        "operator": session.get("operator", ""),
        "station": session.get("station", ""),
        "bind_time": session.get("bind_time", ""),
        "test_start": test_start,
        "test_end": test_end,
        "fct_result": fct_result,
        "kk_result": kk_result,
        "final_result": final_result,
        "fct_log_dir": session.get("fct_log_dir", ""),
        "kk_log_dir": session.get("kk_log_dir", ""),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    json_path = out_dir / f"material_{tag}_{ts}.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)

    csv_path = out_dir / "material_log.csv"
    new_file = not csv_path.exists()
    with open(csv_path, "a", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADER)
        if new_file:
            writer.writeheader()
        writer.writerow({k: record.get(k, "") for k in CSV_HEADER})
    return json_path, csv_path
