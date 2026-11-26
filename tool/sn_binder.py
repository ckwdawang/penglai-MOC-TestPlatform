# -*- coding: utf-8 -*-
"""
SN 扫码绑定模块(键盘模拟型扫码枪)
流程: 扫码 → 格式校验 → 唯一性/冲突检查 → 绑定记录(SN <-> DUT) → FRU 字段注入

产物:
    data/sn_bind/sn_bind.csv        绑定总表
    data/sn_bind/binding_<SN>.yaml  单板详情(结果/日志目录回填)
"""
import csv
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config.settings import get_sn_bind_config, get_env_config

CSV_HEADER = [
    "sn", "dut_host", "bmc_host", "suite", "mode", "test_mode",
    "operator", "station", "bind_time", "test_start", "test_end",
    "fct_result", "kk_result", "final_result",
    "fct_log_dir", "kk_log_dir", "note", "update_time",
]


def load_sn_config():
    """加载 SN 绑定配置(config/sn_bind.yaml), 缺失字段给默认值"""
    cfg = dict(get_sn_bind_config() or {})
    cfg.setdefault("enabled", True)
    cfg.setdefault("default_mode", "formal")
    cfg.setdefault("sn_rule", {})
    cfg["sn_rule"].setdefault("pattern", "^[A-Za-z0-9_-]{6,64}$")
    cfg["sn_rule"].setdefault("ignore_case", True)
    cfg.setdefault("binding", {})
    cfg["binding"].setdefault("retest_policy", "block")
    cfg.setdefault("fru_inject", {})
    cfg["fru_inject"].setdefault("enable", True)
    cfg["fru_inject"].setdefault("field", "MOCcard_SN")
    cfg.setdefault("material", {})
    cfg["material"].setdefault("enable", True)
    cfg["material"].setdefault("dir", "data/material")
    cfg.setdefault("bind_dir", "data/sn_bind")
    cfg.setdefault("operator", {})
    return cfg


def resolve_test_mode(cfg, cli_mode=None):
    """确定测试模式: --test-mode 参数 > 配置默认值"""
    mode = (cli_mode or "").strip().lower()
    if mode in ("debug", "formal"):
        return mode
    return (cfg.get("default_mode") or "formal").strip().lower()


def _bind_dir(cfg):
    return BASE_DIR / cfg.get("bind_dir", "data/sn_bind")


def _csv_path(cfg):
    return _bind_dir(cfg) / "sn_bind.csv"


def _binding_yaml_path(sn, cfg):
    return _bind_dir(cfg) / f"binding_{sn}.yaml"


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _read_rows(cfg):
    """读取绑定总表; 文件不存在返回 []"""
    path = _csv_path(cfg)
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _write_rows(cfg, rows):
    path = _csv_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADER)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in CSV_HEADER})


def _sn_equal(a, b, cfg):
    if cfg.get("sn_rule", {}).get("ignore_case", True):
        return (a or "").strip().upper() == (b or "").strip().upper()
    return (a or "").strip() == (b or "").strip()


def _write_binding_yaml(sn, row, cfg):
    path = _binding_yaml_path(sn, cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(row, f, allow_unicode=True, sort_keys=False)


def validate_sn(sn, cfg):
    """校验 SN 格式, 返回 (ok, 错误信息)"""
    sn = (sn or "").strip()
    if not sn:
        return False, "SN 不能为空"
    pattern = cfg.get("sn_rule", {}).get("pattern") or "^[A-Za-z0-9_-]{6,64}$"
    if not re.match(pattern, sn):
        return False, f"SN 格式不合法(要求 {pattern})"
    return True, ""


def check_reusable(sn, cfg):
    """检查 SN 是否可绑定, 返回 (ok, 提示信息)
    - 同一 SN 存在未完成绑定 → 阻断
    - 同一 SN 已测完(final_result 非空且非 ABORTED) → 按 retest_policy 处理
    """
    rows = _read_rows(cfg)
    for row in rows:
        if not _sn_equal(row.get("sn"), sn, cfg):
            continue
        final = (row.get("final_result") or "").strip()
        if not final:
            return False, (f"SN {sn} 存在未完成的绑定记录"
                           f"(绑定时间 {row.get('bind_time', '?')}), 请先完成或清理该记录")
        if final == "ABORTED":
            continue
        if cfg.get("binding", {}).get("retest_policy", "block") == "block":
            return False, (f"SN {sn} 已完成测试(结果 {final}, 时间 {row.get('test_end', '?')}), "
                           f"复测被阻断(可在 config/sn_bind.yaml 调整 retest_policy)")
    return True, ""


def _warn_dut_conflict(sn, ctx, cfg):
    """同一 DUT 上存在其它 SN 的未完成绑定 → 警告(不阻断)"""
    rows = _read_rows(cfg)
    for row in rows:
        if _sn_equal(row.get("sn"), sn, cfg):
            continue
        if (row.get("dut_host") or "") == (ctx.get("dut_host") or "") \
                and not (row.get("final_result") or "").strip():
            print(f"[SN] 警告: DUT {ctx.get('dut_host')} 上存在未完成的绑定 "
                  f"SN={row.get('sn')}(绑定时间 {row.get('bind_time', '?')})")


def bind_sn(sn, ctx):
    """写入绑定记录(总表 + 单板 yaml), 返回 (ok, 信息)"""
    cfg = load_sn_config()
    ok, msg = check_reusable(sn, cfg)
    if not ok:
        return False, msg
    _warn_dut_conflict(sn, ctx, cfg)

    record = {
        "sn": sn,
        "dut_host": ctx.get("dut_host", ""),
        "bmc_host": ctx.get("bmc_host", ""),
        "suite": ctx.get("suite", ""),
        "mode": ctx.get("mode", ""),
        "test_mode": ctx.get("test_mode", "formal"),
        "operator": ctx.get("operator", ""),
        "station": ctx.get("station", ""),
        "bind_time": _now(),
        "test_start": "",
        "test_end": "",
        "fct_result": "",
        "kk_result": "",
        "final_result": "",
        "fct_log_dir": "",
        "kk_log_dir": "",
        "note": "",
        "update_time": _now(),
    }
    _write_binding_yaml(sn, record, cfg)
    rows = _read_rows(cfg)
    rows.append(record)
    _write_rows(cfg, rows)
    return True, f"绑定成功: {sn} <-> {record['dut_host'] or '未配置DUT'}"


def run_scan_flow(cfg, ctx):
    """扫码流程: 提示扫码 → 校验 → 冲突检查 → 绑定。成功返回 SN, 放弃/失败返回 None"""
    max_attempts = 3
    print()
    print("=" * 60)
    print(" [扫码绑定] formal 模式: 请扫描测试板 SN 条码")
    print(" 说明: 键盘模拟型扫码枪扫描后自动输入; 也可手动键入后回车")
    print(" 输入 q 放弃本次测试")
    print("=" * 60)
    for attempt in range(1, max_attempts + 1):
        try:
            raw = input("SN > ").strip()
        except EOFError:
            print("[SN] 无输入(非交互环境), 放弃扫码绑定")
            return None
        if raw.lower() in ("q", "quit", "exit"):
            print("[SN] 已放弃扫码绑定")
            return None
        ok, err = validate_sn(raw, cfg)
        if not ok:
            print(f"[SN] {err} (第 {attempt}/{max_attempts} 次)")
            continue
        ok, msg = bind_sn(raw, ctx)
        if not ok:
            print(f"[SN] {msg} (第 {attempt}/{max_attempts} 次)")
            continue
        print(f"[SN] {msg}")
        return raw
    print("[SN] 扫码尝试次数耗尽, 放弃扫码绑定")
    return None


def set_sn_env(sn):
    """设置当前进程 SN 环境变量(子进程继承: 日志目录命名 / FRU 注入)"""
    os.environ["MOC_SN"] = sn
    os.environ["MOC_FRU_SN"] = sn


def get_sn_env():
    return os.environ.get("MOC_SN", "").strip()


def inject_fru(sn, cfg=None):
    """将 SN 注入 FRU 字段: 当前进程 env 配置(内存) + 子进程(MOC_FRU_SN 环境变量)"""
    cfg = cfg or load_sn_config()
    fru = cfg.get("fru_inject") or {}
    if not fru.get("enable", True) or not sn:
        return False
    field = (fru.get("field") or "MOCcard_SN").strip()
    try:
        env_config = get_env_config()
        if isinstance(env_config, dict):
            env_config[field] = sn
    except Exception:
        pass
    return True


def _next_pending_row(rows, sn, cfg):
    """找到该 SN 最近一条未完成(final_result 为空)的记录行"""
    for row in reversed(rows):
        if _sn_equal(row.get("sn"), sn, cfg) and not (row.get("final_result") or "").strip():
            return row
    return None


def update_binding_result(sn, stage, result, log_dir="", start="", end="", finalize=True, cfg=None):
    """回填测试结果与日志目录(stage: 'fct' | 'kk')
    finalize=True 时按 fct/kk 结果计算最终结果; both 模式下 FCT 完成阶段传 False
    """
    cfg = cfg or load_sn_config()
    if not sn:
        return
    rows = _read_rows(cfg)
    row = _next_pending_row(rows, sn, cfg)
    if row is None:
        return
    row[f"{stage}_result"] = result or ""
    if log_dir:
        row[f"{stage}_log_dir"] = str(log_dir)
    if start:
        row["test_start"] = row.get("test_start") or start
    if end:
        row["test_end"] = end
    if finalize:
        fct = (row.get("fct_result") or "").strip()
        kk = (row.get("kk_result") or "").strip()
        row["final_result"] = "FAIL" if "FAIL" in (fct, kk) else "PASS"
    row["update_time"] = _now()
    _write_rows(cfg, rows)
    _write_binding_yaml(sn, row, cfg)


def finalize_binding(sn, cfg=None):
    """按已回填的 fct/kk 结果补充最终结果(both 模式未执行 KK 等场景)"""
    cfg = cfg or load_sn_config()
    if not sn:
        return
    rows = _read_rows(cfg)
    row = _next_pending_row(rows, sn, cfg)
    if row is None:
        return
    fct = (row.get("fct_result") or "").strip()
    kk = (row.get("kk_result") or "").strip()
    if not fct and not kk:
        return
    row["final_result"] = "FAIL" if "FAIL" in (fct, kk) else "PASS"
    row["update_time"] = _now()
    _write_rows(cfg, rows)
    _write_binding_yaml(sn, row, cfg)


def release_binding(sn, reason=""):
    """测试未实际执行(如环境检查未通过)时释放绑定, 该 SN 可重新扫码绑定"""
    if not sn:
        return
    cfg = load_sn_config()
    rows = _read_rows(cfg)
    row = _next_pending_row(rows, sn, cfg)
    if row is None:
        return
    row["final_result"] = "ABORTED"
    row["note"] = reason or ""
    row["update_time"] = _now()
    _write_rows(cfg, rows)
    _write_binding_yaml(sn, row, cfg)
    print(f"[SN] 绑定已释放(ABORTED){': ' + reason if reason else ''}")
