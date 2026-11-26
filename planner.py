#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试项规划层：读 testplan 给出可勾选清单，按勾选生成"本轮专属"的临时 plan + suite

为什么要生成临时文件：
  run_test.py / settings.py 只认 `--suite <name>`，没有"指定 plan 文件"的参数。
  而 config/suites/*.yaml 是**目录扫描**的（select_suite_interactive），所以只要
  往目录里放一个临时 suite 文件指向临时 plan，就能实现"web 端勾选测试项"，
  完全不需要改动现有脚本。

临时文件命名：
  config/test_plan__run_<run_id>.yaml
  config/suites/_run_<run_id>.yaml
跑完由 cleanup_temp() 删除；服务启动时也会清理残留（见 cleanup_orphan_temps）。
"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

BASE_DIR = Path(__file__).resolve().parent
SUITE_DIR = BASE_DIR / "config" / "suites"
CONFIG_DIR = BASE_DIR / "config"

#: suite 名白名单校验，防目录穿越
_SUITE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")

TEMP_PLAN_PREFIX = "test_plan__run_"
TEMP_SUITE_PREFIX = "_run_"


class PlanError(ValueError):
    """测试项规划失败（suite 不存在 / 测试项不存在等），由 API 层转 400。"""


def _safe_suite_name(suite: str) -> str:
    if not suite or not _SUITE_RE.match(suite):
        raise PlanError(f"suite 名称非法: {suite!r}")
    return suite


def suite_file(suite: str) -> Path:
    return SUITE_DIR / f"{_safe_suite_name(suite)}.yaml"


def load_suite(suite: str) -> Dict[str, Any]:
    path = suite_file(suite)
    if not path.exists():
        raise PlanError(f"suite 不存在: {suite}")
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def list_suites() -> List[Dict[str, Any]]:
    """列出可选 suite（排除临时 suite）。"""
    out = []
    if not SUITE_DIR.exists():
        return out
    for f in sorted(SUITE_DIR.glob("*.yaml")):
        if f.stem.startswith(TEMP_SUITE_PREFIX):
            continue
        try:
            with open(f, "r", encoding="utf-8") as fh:
                sc = yaml.safe_load(fh) or {}
        except Exception:
            sc = {}
        out.append({
            "suite": f.stem,
            "name": sc.get("name") or f.stem,
            "description": sc.get("description") or "",
            "test_plan": sc.get("test_plan") or "",
            "testcase_dir": sc.get("testcase_dir") or "",
        })
    return out


def resolve_plan_path(suite: str) -> Path:
    """suite → 实际 testplan 文件路径。"""
    sc = load_suite(suite)
    plan_name = sc.get("test_plan") or ""
    if not plan_name:
        raise PlanError(f"suite {suite} 未配置 test_plan 字段")
    path = CONFIG_DIR / plan_name
    if not path.exists():
        raise PlanError(f"testplan 文件不存在: {path}")
    return path


def _load_plan(suite: str) -> Dict[str, Any]:
    path = resolve_plan_path(suite)
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict) or not isinstance(data.get("tests"), list):
        raise PlanError(f"testplan 结构非法（缺少 tests 列表）: {path.name}")
    return data


def list_plan_options(suite: str) -> List[Dict[str, Any]]:
    """列出该 suite 下 testplan 里的全部测试项（供前端勾选）。

    注意：这里列的是 testplan 里**存在的项**，包含 enable=false 的项，
    由前端默认只勾 enable=true 的。
    """
    data = _load_plan(suite)
    out = []
    for item in data["tests"]:
        if not isinstance(item, dict):
            continue
        tid = item.get("id", item.get("module"))
        out.append({
            "test_id": str(tid),
            "module": item.get("module") or "",
            "timeout": item.get("timeout"),
            "retry": item.get("retry", 0),
            "parallel": bool(item.get("parallel", False)),
            "fail_continue": bool(item.get("fail_continue", False)),
            "confirm": bool(item.get("confirm")),
            "enabled": bool(item.get("enable", True)),
        })
    return out


def build_temp_plan(run_id: str, suite: str,
                    test_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    """为这一轮生成临时 plan + suite。

    test_ids 为 None 或空 → 不生成临时文件，直接用原 suite。
    返回 {"suite": 实际使用的 suite 名, "plan_file": 路径或 None, "count": 项数}
    """
    if not test_ids:
        sc = load_suite(suite)
        opts = list_plan_options(suite)
        return {
            "suite": suite,
            "plan_file": None,
            "count": sum(1 for o in opts if o["enabled"]),
            "name": sc.get("name") or suite,
        }

    data = _load_plan(suite)
    sc = load_suite(suite)

    wanted = [str(t) for t in test_ids]
    by_id = {}
    for item in data["tests"]:
        if isinstance(item, dict):
            by_id[str(item.get("id", item.get("module")))] = item

    unknown = [t for t in wanted if t not in by_id]
    if unknown:
        raise PlanError(f"测试项不存在于 {suite} 的 testplan: {', '.join(unknown[:5])}"
                        + (" 等" if len(unknown) > 5 else ""))
    if not wanted:
        raise PlanError("未选择任何测试项")

    # 按原 plan 顺序保留，避免执行顺序被前端勾选顺序打乱
    selected = [item for tid, item in by_id.items() if tid in set(wanted)]
    if not selected:
        raise PlanError("未选择任何有效测试项")

    plan_name = f"{TEMP_PLAN_PREFIX}{run_id}.yaml"
    plan_path = CONFIG_DIR / plan_name
    with open(plan_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(
            {"tests": selected}, f,
            allow_unicode=True, sort_keys=False, default_flow_style=False,
        )

    temp_suite = f"{TEMP_SUITE_PREFIX}{run_id}"
    suite_path = SUITE_DIR / f"{temp_suite}.yaml"
    suite_cfg = {
        "name": f"{sc.get('name') or suite} (run {run_id})",
        "version": sc.get("version", ""),
        "env": sc.get("env", ""),
        "test_plan": plan_name,
        "testcase_dir": sc.get("testcase_dir", ""),
        "description": f"临时 suite：{len(selected)} 项，由 web 平台生成，跑完自动删除",
    }
    with open(suite_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(suite_cfg, f, allow_unicode=True, sort_keys=False)

    return {
        "suite": temp_suite,
        "plan_file": str(plan_path),
        "count": len(selected),
        "name": suite_cfg["name"],
    }


def cleanup_temp(run_id: str) -> None:
    """删除该轮生成的临时 plan + suite（容错）。"""
    for p in (CONFIG_DIR / f"{TEMP_PLAN_PREFIX}{run_id}.yaml",
              SUITE_DIR / f"{TEMP_SUITE_PREFIX}{run_id}.yaml"):
        try:
            p.unlink()
        except OSError:
            pass


def cleanup_orphan_temps(max_age_hours: int = 24) -> int:
    """清理服务启动前遗留的临时文件（按文件年龄）。

    只清理超过 max_age_hours 的，用于"可能有别的实例还在跑"的场景。
    """
    import time
    cutoff = time.time() - max_age_hours * 3600
    removed = 0
    patterns = [(CONFIG_DIR, f"{TEMP_PLAN_PREFIX}*.yaml"),
                (SUITE_DIR, f"{TEMP_SUITE_PREFIX}*.yaml")]
    for base, pat in patterns:
        if not base.exists():
            continue
        for p in base.glob(pat):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
                    removed += 1
            except OSError:
                pass
    return removed


def cleanup_all_temps() -> int:
    """清空所有临时 plan/suite。

    仅可在"确认没有任何 run 在跑"时调用 —— 服务启动恢复阶段符合这个前提
    （先把所有 pending/running 标成 interrupted，再清文件）。
    服务被强杀时会留下这类残留，必须在这里兜底。
    """
    removed = 0
    patterns = [(CONFIG_DIR, f"{TEMP_PLAN_PREFIX}*.yaml"),
                (SUITE_DIR, f"{TEMP_SUITE_PREFIX}*.yaml")]
    for base, pat in patterns:
        if not base.exists():
            continue
        for p in base.glob(pat):
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    return removed


if __name__ == "__main__":
    print("可选 suite:")
    for s in list_suites():
        print("  ", s["suite"], "->", s["test_plan"], "|", s["description"])
    opts = list_plan_options("v2.0")
    print(f"\nv2.0 测试项 {len(opts)} 个，前 3 个:")
    for o in opts[:3]:
        print("  ", o)
    info = build_temp_plan("demo0001", "v2.0", [o["test_id"] for o in opts[:3]])
    print("\n临时 suite:", info)
    cleanup_temp("demo0001")
    print("已清理")
