#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""变量系统（通用产测平台 P2）

把"机台上配的东西"整理成用例能直接取用的四层变量：

    优先级（高 → 低）：extract > station > global > constants
      extract   ：运行时从设备采集出来的值（SN、固件版本…），本轮有效
      station   ：本机台私有（IP 前缀、治具编号…）
      global    ：平台全局 + 机台对该层的覆盖（config/globals.yaml ← station.variables.global）
      constants ：机型内部常量（阈值、寄存器地址…），可随需求自增

引用语法：`${name}`。字符串里可以嵌引用（`"${sn_prefix}-0001"`），
解析是递归的，且**检测循环引用**——配置写错在启动期就报错，不要等到跑测。

设计约束（与 P1 决策一致）：
  - extract **全量前置**：一轮开跑前统一采集，collect_extract() 返回有序步骤，
    由执行层（P3）按序跑完，再用 apply_extract() 一次性并入。
  - 变量值必须是标量；嵌套字典（如寄存器表）原样保留，但内部不做引用解析。
  - 拒绝明文密码：本模块不读也不存密码，凭据只认 password_env / credential_ref。

用法：
    py -3.9 variable_store.py check config/stations/st-j44-01.yaml
    py -3.9 variable_store.py show  config/stations/st-j44-01.yaml --json
    py -3.9 variable_store.py dump  config/stations/st-j44-01.yaml --out data/_vars.json
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

import station_schema

BASE_DIR = Path(__file__).resolve().parent
GLOBALS_FILE = BASE_DIR / "config" / "globals.yaml"

#: 解析优先级（高 → 低）
PRIORITY = ("extract", "station", "global", "constant")
LAYER_LABEL = {
    "extract": "运行时采集",
    "station": "机台私有",
    "global": "平台全局",
    "constant": "机型常量",
}

_REF_RE = re.compile(r"\$\{([^}]+)\}")
_ESC = "\x00ESC\x00"          # $${ 的占位，避免被正则误匹配


class VarError(ValueError):
    """变量配置错误（未定义、循环、类型非法）。"""


# ---------------------------------------------------------------- 载入

def load_globals(path: Path = None) -> Dict[str, Any]:
    """平台级全局变量。文件不存在就返回空字典（不强制要求）。"""
    p = path or GLOBALS_FILE
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise VarError(f"{p.name} 顶层必须是字典")
    block = data.get("variables") or data
    if not isinstance(block, dict):
        raise VarError(f"{p.name} 的 variables 必须是字典")
    bad = [k for k, v in block.items() if not _scalar(v)]
    if bad:
        raise VarError(f"{p.name} 中这些变量不是标量: {', '.join(bad)}")
    return dict(block)


def load_station(path: Path) -> Dict[str, Any]:
    """读机台文件并做 schema 校验（错误直接抛，不做半吊子加载）。

    校验时会一并加载 config/plans/*.yaml —— 否则"机台引用的方案"必然报
    PLAN_REF_UNKNOWN，等于每次都假报警。跨机台的槽位/主机冲突仍由
    `station_schema.py check-all` 统一负责，这里只管单站自洽。
    """
    path = Path(path)
    if not path.exists():
        raise VarError(f"机台文件不存在: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    plan_files = sorted(station_schema.PLAN_DIR.glob("*.yaml"))
    rep, _ = station_schema.validate_paths([path] + plan_files)
    own = {path.name, "<cross-file>"}
    errs = [e for e in rep.errors if Path(e["file"]).name in own]
    if errs:
        msg = "；".join(f"{e['where']} {e['code']}: {e['message']}" for e in errs)
        raise VarError(f"机台配置校验未通过: {msg}")
    return data


def _scalar(v: Any) -> bool:
    return isinstance(v, (str, int, float, bool)) or v is None


# ---------------------------------------------------------------- 变量集合

class VarSet:
    """四层变量 + 解析后的有效值。"""

    def __init__(self, layers: Dict[str, Dict[str, Any]],
                 origins: Optional[Dict[str, str]] = None):
        self.layers: Dict[str, Dict[str, Any]] = {k: dict(v) for k, v in layers.items()}
        #: 变量名 → 具体来源（如 globals.yaml / station.global），仅用于展示与排错
        self.origins: Dict[str, str] = dict(origins or {})
        self._cache: Dict[str, Any] = {}
        self._resolving: List[str] = []

    # ---- 取值
    def source_of(self, name: str) -> Optional[str]:
        for layer in PRIORITY:
            if name in self.layers.get(layer, {}):
                return layer
        return None

    def origin_of(self, name: str) -> str:
        layer = self.source_of(name) or ""
        return self.origins.get(name) or LAYER_LABEL.get(layer, layer)

    def raw(self, name: str) -> Any:
        layer = self.source_of(name)
        if layer is None:
            raise VarError(f"变量未定义: {name}")
        return self.layers[layer][name]

    def visible(self) -> List[str]:
        """所有可见变量名（按优先级去重后的顺序）。"""
        seen: List[str] = []
        for layer in PRIORITY:
            for k in self.layers.get(layer, {}):
                if k not in seen:
                    seen.append(k)
        return seen

    # ---- 解析 ${name}
    def resolve(self, name: str) -> Any:
        if name in self._cache:
            return self._cache[name]
        if name in self._resolving:
            chain = " -> ".join(self._resolving + [name])
            raise VarError(f"变量循环引用: {chain}")
        self._resolving.append(name)
        try:
            value = self._resolve_value(self.raw(name), name)
        finally:
            self._resolving.pop()
        self._cache[name] = value
        return value

    def _resolve_value(self, value: Any, owner: str) -> Any:
        if not isinstance(value, str):
            return value
        if "${" not in value:
            return value

        def repl(m: "re.Match[str]") -> str:
            ref = m.group(1).strip()
            if not ref:
                raise VarError(f"{owner} 中有空引用: {m.group(0)}")
            try:
                v = self.resolve(ref)
            except VarError as exc:
                raise VarError(f"{owner} 引用了 {ref}，但{exc}")
            return "" if v is None else str(v)

        text = value.replace("$${", _ESC)
        text = _REF_RE.sub(repl, text)
        return text.replace(_ESC, "${")

    def effective(self) -> Dict[str, Any]:
        """全部变量解析后的结果（按优先级覆盖）。"""
        return {name: self.resolve(name) for name in self.visible()}

    def as_dict(self, with_source: bool = False) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for name in self.visible():
            item: Dict[str, Any] = {"value": self.resolve(name),
                                    "layer": self.source_of(name)}
            if with_source:
                item["layer_label"] = LAYER_LABEL.get(item["layer"], item["layer"])
                item["origin"] = self.origin_of(name)
            out[name] = item if with_source else item["value"]
        return out

    # ---- 运行时采集并入
    def apply_extract(self, results: Dict[str, Any]) -> List[str]:
        """把全量前置采集的结果并入 extract 层（最高优先级）。

        返回被覆盖掉的既有变量名，便于日志里提示"现场值覆盖了配置值"。
        """
        overridden = [k for k in results if self.source_of(k) not in (None, "extract")]
        for k, v in results.items():
            if not _scalar(v):
                raise VarError(f"采集结果 {k} 不是标量: {type(v).__name__}")
            self.layers["extract"][k] = v
        self._cache.clear()
        return overridden


def build(station: Dict[str, Any], globals_vars: Optional[Dict[str, Any]] = None) -> VarSet:
    """按机台文件构造四层变量。"""
    var = station.get("variables") or {}
    station_layer = dict(var.get("station") or {})
    # 机台的 variables.global 是"对平台全局的覆盖"，同层合并，但保留来源标记
    global_layer = dict(globals_vars or {})
    origins = {k: "globals.yaml" for k in global_layer}
    for k, v in (var.get("global") or {}).items():
        global_layer[k] = v
        origins[k] = "机台 global 覆盖"
    const_layer = dict(station.get("constants") or {})
    for k, v in const_layer.items():
        if not (_scalar(v) or isinstance(v, dict)):
            raise VarError(f"常量 {k} 必须是标量或字典")
    return VarSet({"extract": {}, "station": station_layer,
                   "global": global_layer, "constant": const_layer}, origins)


# ---------------------------------------------------------------- 能力路由

def capability_map(station: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """能力 → 可用目标列表。只统计 enabled 的目标（未接线的不算数）。"""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for t in station.get("targets") or []:
        if not isinstance(t, dict) or not t.get("enabled", True):
            continue
        for cap in t.get("capabilities") or []:
            out.setdefault(str(cap).strip().lower(), []).append({
                "name": t.get("name"), "role": t.get("role"),
                "transport": t.get("transport"), "endpoint": t.get("endpoint") or {},
            })
    return out


def find_target(station: Dict[str, Any], capability: str) -> Optional[Dict[str, Any]]:
    """按能力取第一个可用目标（P3 的 transport 工厂会用它）。"""
    hits = capability_map(station).get(str(capability).strip().lower()) or []
    return hits[0] if hits else None


# ---------------------------------------------------------------- 全量前置采集

def collect_extract(station: Dict[str, Any], varset: VarSet) -> List[Dict[str, Any]]:
    """生成采集步骤（有序，按配置声明顺序）。

    只负责"描述怎么采"，不负责执行——执行在 P3 的 transport 层。
    cmd 里的 ${var} 会先用当前变量解析，所以采集命令本身也能参数化。
    """
    steps: List[Dict[str, Any]] = []
    for i, e in enumerate((station.get("variables") or {}).get("extract") or []):
        name = str(e.get("name") or "").strip()
        src = str(e.get("from") or "").strip()
        target = None
        for t in station.get("targets") or []:
            if isinstance(t, dict) and str(t.get("name") or "").strip() == src:
                target = t
                break
        step = {
            "index": i,
            "name": name,
            "from": src,
            "method": str(e.get("method") or "").strip().lower(),
            "transport": (target or {}).get("transport"),
            "endpoint": (target or {}).get("endpoint") or {},
        }
        if step["method"] in ("cmd", "regex"):
            # 采集命令本身也可以引用变量（如 "ping ${iperf_server_ip}"）
            step["cmd"] = _safe_resolve_text(varset, e.get("cmd") or "", name)
        if step["method"] == "regex":
            step["pattern"] = str(e.get("pattern") or "")
        if step["method"] == "const":
            step["value"] = e.get("value")
        if step["method"] == "serial_read":
            step["until"] = str(e.get("until") or "\n")
        if step["method"] == "file":
            step["path"] = str(e.get("path") or "")
        steps.append(step)
    return steps


def _safe_resolve_text(varset: VarSet, text: str, owner: str) -> str:
    """解析任意字符串里的 ${}，错误信息带上所属提取项名。"""
    try:
        return str(varset._resolve_value(text, f"extract[{owner}].cmd"))
    except VarError:
        raise


# ---------------------------------------------------------------- 校验入口

def check_station(path: Path) -> Tuple[bool, List[str], List[str]]:
    """完整检查：schema + 变量解析 + 采集命令可解析。返回 (ok, errors, warns)。"""
    errors: List[str] = []
    warns: List[str] = []
    try:
        station = load_station(path)
    except VarError as exc:
        return False, [str(exc)], warns

    try:
        vs = build(station, load_globals())
    except VarError as exc:
        return False, [str(exc)], warns

    try:
        vs.effective()
    except VarError as exc:
        errors.append(str(exc))

    try:
        steps = collect_extract(station, vs)
    except VarError as exc:
        errors.append(str(exc))
        steps = []

    for s in steps:
        if not s.get("transport"):
            warns.append(f"采集项 {s['name']} 的来源 {s['from']} 没有对应 target")
    return not errors, errors, warns


# ---------------------------------------------------------------- CLI

def _print_show(station: Dict[str, Any], vs: VarSet, as_json: bool) -> None:
    caps = capability_map(station)
    steps = collect_extract(station, vs)
    payload = {
        "station": station.get("id"),
        "variables": vs.as_dict(with_source=True),
        "capabilities": {k: [t["name"] for t in v] for k, v in caps.items()},
        "extract": steps,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    print(f"机台 {station.get('id')} · {station.get('name')}")
    print(f"能力: " + (", ".join(f"{k}->{','.join(t['name'] for t in v)}"
                                 for k, v in caps.items()) or "（无）"))
    print("\n变量（有效值 / 来源）:")
    for name in vs.visible():
        val = vs.resolve(name)
        show = val if not isinstance(val, dict) else "<dict>"
        print(f"  {name:<20} {str(show):<28} [{vs.origin_of(name)}]")
    if steps:
        print("\n全量前置采集:")
        for s in steps:
            print(f"  {s['index']+1}. {s['name']} <- {s['from']}({s['transport']}) "
                  f"via {s['method']}: {s.get('cmd') or s.get('value') or s.get('path') or ''}")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="通用产测平台变量系统",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例:\n"
               "  py -3.9 variable_store.py check config/stations/st-j44-01.yaml\n"
               "  py -3.9 variable_store.py show  config/stations/st-j44-01.yaml --json")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", help="schema + 变量引用完整性检查")
    p.add_argument("station")

    p = sub.add_parser("show", help="打印有效变量、能力路由与采集步骤")
    p.add_argument("station")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("dump", help="导出解析后的变量 JSON（供子进程消费）")
    p.add_argument("station")
    p.add_argument("--out", required=True)
    p.add_argument("--extract", action="append", default=[],
                   metavar="name=value", help="模拟一条采集结果，可重复")

    args = ap.parse_args(argv)
    path = Path(args.station)

    if args.cmd == "check":
        ok, errors, warns = check_station(path)
        for w in warns:
            print(f"[WARN] {w}")
        for e in errors:
            print(f"[ERR ] {e}")
        print("结果：" + ("通过" if ok else "未通过"))
        return 0 if ok else 1

    try:
        station = load_station(path)
        vs = build(station, load_globals())
    except VarError as exc:
        print(f"[ERR ] {exc}")
        return 1

    if args.cmd == "show":
        _print_show(station, vs, args.json)
        return 0

    # dump：模拟采集并入 → 输出最终变量（P3 会把它写成 MOC_VARS_FILE）
    results: Dict[str, Any] = {}
    for item in args.extract:
        if "=" not in item:
            print(f"[ERR ] --extract 需要 name=value，收到 {item!r}")
            return 2
        k, v = item.split("=", 1)
        results[k.strip()] = v
    overridden = vs.apply_extract(results) if results else []
    try:
        payload = vs.as_dict()
    except VarError as exc:
        print(f"[ERR ] {exc}")
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"station": station.get("id"), "variables": payload},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写出 {out}（{len(payload)} 个变量）")
    if overridden:
        print(f"采集值覆盖了配置值: {', '.join(overridden)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
