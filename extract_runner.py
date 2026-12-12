#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""变量采集执行器（通用产测平台 P3）

把 `variable_store.collect_extract()` 生成的步骤真正跑一遍，结果并入变量最高层。

语义（用户确认）：**全量前置**。
    一轮开跑前把所有 extract 步骤跑完；任一步失败 → 整轮不启动。
    理由：变量是后续用例的输入，缺一个就等于跑了个假测试。

产物：一个 JSON（`{"station":..., "variables":{...}, "extract":[...]}`），
子进程通过 `MOC_VARS_FILE` 读取（见 `config/vars.py`）。

用法：
    py -3.9 extract_runner.py run --station config/stations/st-j43-01.yaml \\
        --out data/vars/st-j43.json

    py -3.9 extract_runner.py run --station config/stations/st-demo.yaml \\
        --out data/vars/demo.json --set demo_sn=TD1 --set demo_limit=750

    py -3.9 extract_runner.py plan --station config/stations/st-j44-01.yaml   # 只看步骤

`--dry-run` 只打印步骤不连设备；`--mock` 用假连接（无硬件演示/自测）。
"""

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import variable_store
from variable_store import VarError, VarSet
from transport import (MockTransport, Transport, TransportError, TransportPool,
                       open_transport)

BASE_DIR = Path(__file__).resolve().parent


class ExtractError(RuntimeError):
    """采集失败。带上步骤名，便于在日志里一眼定位。"""


def _logger_default(msg: str) -> None:
    print(f"[extract] {msg}")


def _find_target(station: Dict[str, Any], name: str) -> Dict[str, Any]:
    for t in station.get("targets") or []:
        if isinstance(t, dict) and str(t.get("name") or "").strip() == name:
            if not t.get("enabled", True):
                raise ExtractError(f"目标 {name} 在配置里是 enabled: false，不能采集")
            return t
    raise ExtractError(f"找不到目标 {name!r}（机台里没有这个 target）")


def run_extract(station: Dict[str, Any], varset: VarSet,
                pool: TransportPool,
                log=_logger_default) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """按序执行全部采集步骤。返回 (值字典, 执行明细)。"""
    steps = variable_store.collect_extract(station, varset)
    values: Dict[str, Any] = {}
    details: List[Dict[str, Any]] = []

    for step in steps:
        name = step["name"]
        method = step["method"]
        target = _find_target(station, step["from"])
        timeout = int(target.get("timeout") or 30)
        try:
            if method == "const":
                value = step.get("value")
            elif method == "cmd":
                value = (pool.get(target).exec(step["cmd"], timeout=timeout) or "").strip()
            elif method == "regex":
                raw = pool.get(target).exec(step["cmd"], timeout=timeout) or ""
                m = re.search(step.get("pattern") or "", raw, re.MULTILINE)
                if not m:
                    raise ExtractError(
                        f"正则未匹配（{name}）：pattern={step.get('pattern')!r} "
                        f"输出前 200 字: {raw.strip()[:200]!r}")
                value = (m.group(1) if m.groups() else m.group(0)).strip()
            elif method == "file":
                tmp = Path(tempfile.mkdtemp(prefix="moc_var_")) / Path(step["path"]).name
                pool.get(target).get(step["path"], str(tmp))
                value = tmp.read_text(encoding="utf-8", errors="ignore").strip()
            elif method == "serial_read":
                t = pool.get(target)
                value = t.read_until(step.get("until") or "\n").strip()
            else:
                raise ExtractError(f"未知采集方式: {method}")
        except (TransportError, ExtractError) as exc:
            raise ExtractError(f"采集 {name} 失败（来源 {step['from']}）: {exc}") from exc

        if value is None:
            value = ""
        values[name] = value
        details.append({"name": name, "method": method, "from": step["from"],
                        "value": value})
        log(f"采集 {name} = {value!r}（{method} @ {step['from']}）")

    return values, details


def build_vars(station_path: Path, out_path: Optional[Path] = None,
               sets: Optional[Dict[str, str]] = None,
               factory=None, dry_run: bool = False,
               log=_logger_default) -> Dict[str, Any]:
    """加载机台 → 采集 → 并入 → 写 JSON。返回 payload。"""
    station = variable_store.load_station(Path(station_path))
    varset = variable_store.build(station, variable_store.load_globals())

    if dry_run:
        steps = variable_store.collect_extract(station, varset)
        log(f"[dry-run] {len(steps)} 个采集步骤，不连接任何设备")
        for s in steps:
            log(f"  {s['index'] + 1}. {s['name']} <- {s['from']}({s['transport']}) "
                f"{s['method']}: {s.get('cmd') or s.get('value') or s.get('path') or ''}")
        return {"station": station.get("id"), "dry_run": True, "steps": steps}

    values: Dict[str, Any] = {}
    details: List[Dict[str, Any]] = []
    if variable_store.collect_extract(station, varset):
        with TransportPool(factory or open_transport) as pool:
            values, details = run_extract(station, varset, pool, log=log)

    # 手工/演示注入（优先级同样最高），用于没有硬件的场景验证链路
    if sets:
        values.update(sets)
        details.extend({"name": k, "method": "set", "from": "-", "value": v}
                       for k, v in sets.items())

    overridden = varset.apply_extract(values) if values else []
    if overridden:
        log(f"采集值覆盖了配置值: {', '.join(overridden)}")

    payload = {
        "station": station.get("id"),
        "station_name": station.get("name"),
        "variables": varset.as_dict(),
        "extract": details,
    }
    if out_path:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"已写出 {out}（{len(payload['variables'])} 个变量）")
    return payload


def _parse_sets(items: List[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"--set 需要 name=value，收到 {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = v
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="变量采集执行器（全量前置）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="执行采集并写出变量 JSON")
    p.add_argument("--station", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--set", action="append", default=[], metavar="name=value")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--mock", action="store_true", help="用假连接，不碰硬件")

    p = sub.add_parser("plan", help="只列出采集步骤，不执行")
    p.add_argument("--station", required=True)

    args = ap.parse_args(argv)
    station_path = Path(args.station)

    if args.cmd == "plan":
        payload = build_vars(station_path, dry_run=True)
        return 0 if payload else 1

    factory = None
    if args.mock:
        # 假连接：任何命令返回固定串，正则类采集会因此"未匹配"而失败——
        # 这正是要暴露的：演示只用 --set 注入，不假装采到了真值
        factory = lambda target: MockTransport(target, handler=lambda cmd: "MOCK-OK")
    try:
        build_vars(station_path, Path(args.out), _parse_sets(args.set), factory=factory)
    except (VarError, ExtractError, TransportError) as exc:
        print(f"[ERR ] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
