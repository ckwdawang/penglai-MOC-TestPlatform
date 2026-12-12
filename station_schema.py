#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""机台/测试方案配置校验（通用产测平台 P1）

这一层只做「结构与引用」的校验，不连接任何设备、不改运行链路。
目的：让配置错误在保存/下发之前就暴露，而不是等到跑测时才发现
（比如 UUT 忘了写父级 DUT、两个机台抢同一个串口、用例要求的能力机台上没有）。

三类校验，缺一不可：
  1. 单文件 schema：必填项、枚举值、连接方式对应字段是否齐全
  2. 跨文件冲突：机台 id / 槽位 / SSH 主机 / 串口 不允许重复
  3. 引用可解析：station 里声明的 plan 必须存在；plan 里用例的 requires
     必须是该机台 targets 能力的子集

安全约束（硬性）：
  - 配置里**禁止出现明文密码**。只允许 `password_env`（环境变量名）或
    `credential_ref`（凭据库引用），避免配置进 git 就等于口令泄露。
  - 这一点和现有的 config/env/*.yaml 不同：旧文件里是明文，那是历史遗留；
    新结构从一开始就不留这个口子。

用法：
    py -3.9 station_schema.py validate config/stations/*.yaml config/plans/*.yaml
    py -3.9 station_schema.py validate config/stations/st-j44-01.yaml --json
    py -3.9 station_schema.py check-all          # 校验 config/stations 与 config/plans 全部

退出码：0 全部通过（可含警告）；1 存在错误；2 参数/读取问题。
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

BASE_DIR = Path(__file__).resolve().parent
STATION_DIR = BASE_DIR / "config" / "stations"
PLAN_DIR = BASE_DIR / "config" / "plans"

#: 名称规范：小写字母数字开头，允许 . _ -
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")

ROLES = ("DUT", "UUT")
TRANSPORTS = ("ssh", "sftp", "ftp", "serial")
EXTRACT_METHODS = ("cmd", "regex", "const", "serial_read", "file")
#: 连接方式必须提供的 endpoint 字段
ENDPOINT_REQUIRED = {
    "ssh": ("host",),
    "sftp": ("host",),
    "ftp": ("host",),
    "serial": ("port", "baud"),
}
#: 明文密码字段名——出现即报错
FORBIDDEN_KEYS = ("pass", "password", "pwd", "secret")


class Report:
    """收集一次校验的错误与警告。"""

    def __init__(self) -> None:
        self.errors: List[Dict[str, str]] = []
        self.warnings: List[Dict[str, str]] = []
        self._file = ""

    def file(self, path: Path) -> "Report":
        self._file = str(path)
        return self

    def err(self, code: str, where: str, msg: str) -> None:
        self.errors.append({"file": self._file, "where": where,
                            "code": code, "message": msg})

    def warn(self, code: str, where: str, msg: str) -> None:
        self.warnings.append({"file": self._file, "where": where,
                              "code": code, "message": msg})

    @property
    def ok(self) -> bool:
        return not self.errors


def _is_scalar(v: Any) -> bool:
    return isinstance(v, (str, int, float, bool)) or v is None


def _find_forbidden(node: Any, path: str = "") -> List[str]:
    """递归找明文密码字段。只检查 key 名，不看值。"""
    hits: List[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            key = str(k).lower()
            if key in FORBIDDEN_KEYS and v not in (None, ""):
                hits.append(f"{path}.{k}" if path else str(k))
            hits.extend(_find_forbidden(v, f"{path}.{k}" if path else str(k)))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            hits.extend(_find_forbidden(v, f"{path}[{i}]"))
    return hits


# ---------------------------------------------------------------- station

def validate_station(data: Any, rep: Report) -> Optional[Dict[str, Any]]:
    if not isinstance(data, dict):
        rep.err("STATION_NOT_MAPPING", "$", "机台文件顶层必须是字典")
        return None

    for h in _find_forbidden(data):
        rep.err("PLAINTEXT_SECRET", h,
                "配置中禁止明文密码，请改用 password_env（环境变量名）或 credential_ref")

    sid = str(data.get("id") or "").strip()
    if not sid:
        rep.err("STATION_ID_MISSING", "id", "缺少机台 id")
    elif not _ID_RE.match(sid):
        rep.err("STATION_ID_INVALID", "id", f"id 非法: {sid!r}（字母数字开头，允许 . _ -）")

    if not str(data.get("name") or "").strip():
        rep.err("STATION_NAME_MISSING", "name", "缺少机台展示名")

    rack = data.get("rack")
    if rack is not None and not str(rack).strip():
        rep.err("STATION_RACK_EMPTY", "rack", "rack 写了就必须有值（不需要请删掉该字段）")

    slot = data.get("slot")
    if slot is not None:
        if not isinstance(slot, (int, str)) or str(slot).strip() == "":
            rep.err("STATION_SLOT_INVALID", "slot", "slot 必须是字符串或整数")

    targets = data.get("targets")
    if not isinstance(targets, list) or not targets:
        rep.err("TARGETS_EMPTY", "targets", "至少需要一个 target（DUT 或 UUT）")
        targets = []

    seen_names: Dict[str, int] = {}
    dut_names: List[str] = []
    caps_union: set = set()
    hosts: List[Tuple[str, str]] = []
    serial_ports: List[str] = []

    for i, t in enumerate(targets):
        where = f"targets[{i}]"
        if not isinstance(t, dict):
            rep.err("TARGET_NOT_MAPPING", where, "target 必须是字典")
            continue

        name = str(t.get("name") or "").strip()
        if not name:
            rep.err("TARGET_NAME_MISSING", where, "target 缺少 name（同一机台内唯一）")
        else:
            seen_names[name] = seen_names.get(name, 0) + 1

        role = str(t.get("role") or "").strip().upper()
        if role not in ROLES:
            rep.err("TARGET_ROLE_INVALID", f"{where}.role",
                    f"role 必须是 {'/'.join(ROLES)}，当前 {role!r}")

        transport = str(t.get("transport") or "").strip().lower()
        if transport not in TRANSPORTS:
            rep.err("TARGET_TRANSPORT_INVALID", f"{where}.transport",
                    f"transport 必须是 {'/'.join(TRANSPORTS)}，当前 {transport!r}")
            continue

        enabled = t.get("enabled", True)
        if not isinstance(enabled, bool):
            rep.err("TARGET_ENABLED_TYPE", f"{where}.enabled", "enabled 必须是 true/false")
            enabled = True

        caps = t.get("capabilities")
        if not isinstance(caps, list) or not caps:
            rep.err("TARGET_CAP_MISSING", f"{where}.capabilities",
                    "capabilities 必须是非空列表（如 [os, bmc]、[console]）")
        elif enabled:
            # 未启用的目标（预留接线位）不参与能力并集，否则会让方案误判为"能力齐备"
            for c in caps:
                if not isinstance(c, str) or not c.strip():
                    rep.err("TARGET_CAP_INVALID", f"{where}.capabilities",
                            f"能力名必须是非空字符串，当前 {c!r}")
                else:
                    caps_union.add(c.strip().lower())

        ep = t.get("endpoint")
        if not enabled:
            # disabled 目标只校验结构名，不要求 endpoint（现场还没接线）
            pass
        elif not isinstance(ep, dict):
            rep.err("TARGET_ENDPOINT_MISSING", f"{where}.endpoint",
                    f"{transport} 需要 endpoint 字典")
        else:
            for f in ENDPOINT_REQUIRED[transport]:
                if str(ep.get(f) or "").strip() == "":
                    rep.err("TARGET_ENDPOINT_FIELD", f"{where}.endpoint.{f}",
                            f"{transport} 缺少 endpoint.{f}")
            host = str(ep.get("host") or "").strip()
            if host and enabled:
                hosts.append((name or where, f"{transport}://{host}:{ep.get('port', '')}"))
            if transport == "serial":
                port = str(ep.get("port") or "").strip()
                if port and enabled:
                    serial_ports.append(port)
                try:
                    int(ep.get("baud"))
                except (TypeError, ValueError):
                    rep.err("TARGET_SERIAL_BAUD", f"{where}.endpoint.baud",
                            f"串口 baud 必须是整数，当前 {ep.get('baud')!r}")

        # 凭据：只允许间接引用
        if enabled and not (t.get("password_env") or t.get("credential_ref")):
            rep.warn("TARGET_CRED_MISSING", where,
                     "既没有 password_env 也没有 credential_ref，将回落到全局凭据")

        if role == "DUT":
            if enabled:
                dut_names.append(name)
        elif role == "UUT":
            parent = str(t.get("parent") or "").strip()
            if not parent:
                rep.err("UUT_PARENT_MISSING", f"{where}.parent",
                        "UUT 必须声明 parent（所属 DUT 的 name）")
            elif parent not in [str(x.get("name") or "").strip()
                                for x in targets if isinstance(x, dict)
                                and str(x.get("role") or "").upper() == "DUT"]:
                rep.err("UUT_PARENT_UNKNOWN", f"{where}.parent",
                        f"parent {parent!r} 不是本机台的 DUT（已声明: {dut_names or '无'}）")

    dup = [n for n, c in seen_names.items() if c > 1]
    if dup:
        rep.err("TARGET_NAME_DUP", "targets", f"target name 重复: {', '.join(dup)}")
    if not dut_names:
        rep.err("DUT_MISSING", "targets", "机台必须至少有一个 role=DUT 的目标")

    # 变量
    var = data.get("variables") or {}
    if not isinstance(var, dict):
        rep.err("VARIABLES_NOT_MAPPING", "variables", "variables 必须是字典")
        var = {}
    for scope in ("global", "station"):
        block = var.get(scope) or {}
        if not isinstance(block, dict):
            rep.err("VARIABLES_SCOPE_INVALID", f"variables.{scope}", "必须是字典")
            continue
        for k, v in block.items():
            if not _is_scalar(v):
                rep.err("VARIABLE_NOT_SCALAR", f"variables.{scope}.{k}",
                        "变量值必须是标量（字符串/数字/布尔）")

    extract = var.get("extract") or []
    if not isinstance(extract, list):
        rep.err("EXTRACT_NOT_LIST", "variables.extract", "extract 必须是列表")
        extract = []
    known_vars = set((var.get("global") or {}).keys()) | set((var.get("station") or {}).keys())
    for i, e in enumerate(extract):
        where = f"variables.extract[{i}]"
        if not isinstance(e, dict):
            rep.err("EXTRACT_NOT_MAPPING", where, "提取项必须是字典")
            continue
        name = str(e.get("name") or "").strip()
        if not name:
            rep.err("EXTRACT_NAME_MISSING", where, "提取项缺少 name")
        elif not _ID_RE.match(name):
            rep.err("EXTRACT_NAME_INVALID", f"{where}.name", f"变量名非法: {name!r}")
        elif name in known_vars:
            rep.warn("EXTRACT_SHADOWS", f"{where}.name",
                     f"{name} 与已有变量同名，运行时将以提取值为准（后写覆盖）")
        src = str(e.get("from") or "").strip()
        if src and src not in seen_names:
            rep.err("EXTRACT_FROM_UNKNOWN", f"{where}.from",
                    f"from {src!r} 不是本机台的 target name")
        method = str(e.get("method") or "").strip().lower()
        if method not in EXTRACT_METHODS:
            rep.err("EXTRACT_METHOD_INVALID", f"{where}.method",
                    f"method 必须是 {'/'.join(EXTRACT_METHODS)}")
        if method in ("cmd", "regex") and not str(e.get("cmd") or "").strip():
            rep.err("EXTRACT_CMD_MISSING", f"{where}.cmd", f"{method} 需要 cmd")
        if method == "regex" and not str(e.get("pattern") or "").strip():
            rep.err("EXTRACT_PATTERN_MISSING", f"{where}.pattern", "regex 需要 pattern")
        if method == "const" and "value" not in e:
            rep.err("EXTRACT_VALUE_MISSING", f"{where}.value", "const 需要 value")

    # 常量
    consts = data.get("constants") or {}
    if not isinstance(consts, dict):
        rep.err("CONSTANTS_NOT_MAPPING", "constants", "constants 必须是字典")
    else:
        for k, v in consts.items():
            if not (_is_scalar(v) or isinstance(v, dict)):
                rep.err("CONSTANT_NOT_SCALAR", f"constants.{k}",
                        "常量必须是标量或简单字典")

    # 引用的 plan
    plans = data.get("plans") or []
    if not isinstance(plans, list):
        rep.err("PLANS_NOT_LIST", "plans", "plans 必须是列表")
        plans = []

    return {
        "kind": "station", "id": sid, "slot": slot, "rack": rack,
        "plans": [str(p).strip() for p in plans if str(p).strip()],
        "capabilities": sorted(caps_union),
        "targets": len(targets),
        "hosts": hosts,
        "serial_ports": serial_ports,
    }


# ---------------------------------------------------------------- plan

def validate_plan(data: Any, rep: Report) -> Optional[Dict[str, Any]]:
    if not isinstance(data, dict):
        rep.err("PLAN_NOT_MAPPING", "$", "方案文件顶层必须是字典")
        return None

    pid = str(data.get("id") or "").strip()
    if not pid:
        rep.err("PLAN_ID_MISSING", "id", "缺少方案 id")
    elif not _ID_RE.match(pid):
        rep.err("PLAN_ID_INVALID", "id", f"id 非法: {pid!r}")

    if not str(data.get("name") or "").strip():
        rep.err("PLAN_NAME_MISSING", "name", "缺少方案展示名")

    tests = data.get("tests")
    if not isinstance(tests, list) or not tests:
        rep.err("PLAN_TESTS_EMPTY", "tests", "至少需要一个测试项")
        tests = []

    ids: List[str] = []
    requires: set = set()
    modules: List[str] = []
    for i, t in enumerate(tests):
        where = f"tests[{i}]"
        if not isinstance(t, dict):
            rep.err("TEST_NOT_MAPPING", where, "测试项必须是字典")
            continue
        tid = str(t.get("id") or "").strip()
        if not tid:
            rep.err("TEST_ID_MISSING", f"{where}.id", "测试项缺少 id")
        else:
            ids.append(tid)
        mod = str(t.get("module") or "").strip()
        if not mod:
            rep.err("TEST_MODULE_MISSING", f"{where}.module", "测试项缺少 module（用例模块名）")
        else:
            modules.append(mod)
        if "enable" in t and not isinstance(t["enable"], bool):
            rep.err("TEST_ENABLE_TYPE", f"{where}.enable", "enable 必须是 true/false")
        if "fail_continue" in t and not isinstance(t["fail_continue"], bool):
            rep.err("TEST_FC_TYPE", f"{where}.fail_continue", "fail_continue 必须是 true/false")
        for k in ("timeout", "retry", "parallel"):
            if k in t and t[k] is not None and not isinstance(t[k], int):
                rep.err("TEST_INT_TYPE", f"{where}.{k}", f"{k} 必须是整数")
        req = t.get("requires") or []
        if not isinstance(req, list):
            rep.err("TEST_REQUIRES_TYPE", f"{where}.requires", "requires 必须是列表")
            req = []
        for r in req:
            if not isinstance(r, str) or not r.strip():
                rep.err("TEST_REQUIRE_INVALID", f"{where}.requires", f"能力名非法: {r!r}")
            else:
                requires.add(r.strip().lower())
        if "params" in t and not isinstance(t["params"], dict):
            rep.err("TEST_PARAMS_TYPE", f"{where}.params", "params 必须是字典")

    if len(set(ids)) != len(ids):
        dup = sorted({x for x in ids if ids.count(x) > 1})
        rep.err("TEST_ID_DUP", "tests", f"测试项 id 重复: {', '.join(dup)}")

    return {"kind": "plan", "id": pid, "tests": len(tests),
            "requires": sorted(requires), "modules": modules}


# ---------------------------------------------------------------- 汇总校验

def validate_paths(paths: List[Path]) -> Tuple[Report, Dict[str, Any]]:
    rep = Report()
    stations: List[Dict[str, Any]] = []
    plans: List[Dict[str, Any]] = []

    for p in paths:
        rep.file(p)
        if not p.exists():
            rep.err("FILE_NOT_FOUND", "$", f"文件不存在: {p}")
            continue
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
        except Exception as exc:
            rep.err("YAML_PARSE_ERROR", "$", f"YAML 解析失败: {type(exc).__name__}: {exc}")
            continue
        if isinstance(data, list):
            rep.err("TOP_LEVEL_LIST", "$", "顶层必须是字典，不是列表")
            continue
        # 用字段判断类型：有序、无需依赖目录名
        if isinstance(data, dict) and "tests" in data:
            info = validate_plan(data, rep)
            if info:
                plans.append(info)
        else:
            info = validate_station(data, rep)
            if info:
                stations.append(info)

    # 跨文件：id 唯一
    for kind, items in (("station", stations), ("plan", plans)):
        seen: Dict[str, int] = {}
        for it in items:
            seen[it["id"]] = seen.get(it["id"], 0) + 1
        for dup_id, cnt in seen.items():
            if cnt > 1:
                rep.file(Path("<cross-file>"))
                rep.err("ID_DUP_ACROSS_FILES", f"{kind}.id",
                        f"{kind} id 重复 {dup_id!r}（出现 {cnt} 次）")

    # 跨文件：槽位 / 主机 / 串口 唯一
    slots: Dict[str, str] = {}
    hosts: Dict[str, str] = {}
    ports: Dict[str, str] = {}
    for st in stations:
        if st.get("slot"):
            key = f"{st.get('rack') or 'A'}-{st['slot']}"
            if key in slots:
                rep.file(Path("<cross-file>"))
                rep.err("SLOT_DUP", "slot", f"槽位 {key} 已被 {slots[key]} 占用")
            else:
                slots[key] = st["id"]
        for owner, ep in st.get("hosts") or []:
            if ep in hosts:
                rep.file(Path("<cross-file>"))
                rep.err("ENDPOINT_DUP", "endpoint",
                        f"连接地址 {ep} 同时被 {hosts[ep]} 与 {st['id']} 使用")
            else:
                hosts[ep] = st["id"]
        for port in st.get("serial_ports") or []:
            if port in ports:
                rep.file(Path("<cross-file>"))
                rep.err("SERIAL_DUP", "endpoint.port",
                        f"串口 {port} 同时被 {ports[port]} 与 {st['id']} 占用")
            else:
                ports[port] = st["id"]

    # 跨文件：station 引用的 plan 必须存在；plan 的 requires 必须被机台能力覆盖
    plan_by_id = {p["id"]: p for p in plans}
    for st in stations:
        for pid in st["plans"]:
            if pid not in plan_by_id:
                rep.file(Path("<cross-file>"))
                rep.err("PLAN_REF_UNKNOWN", "plans",
                        f"机台 {st['id']} 引用了不存在的方案 {pid!r}")
                continue
            need = set(plan_by_id[pid]["requires"])
            miss = need - set(st["capabilities"])
            if miss:
                rep.file(Path("<cross-file>"))
                rep.err("CAPABILITY_MISSING", "targets.capabilities",
                        f"机台 {st['id']} 缺少方案 {pid} 需要的能力: {', '.join(sorted(miss))}")

    summary = {
        "stations": len(stations),
        "plans": len(plans),
        "errors": len(rep.errors),
        "warnings": len(rep.warnings),
    }
    return rep, summary


def _print_report(rep: Report, summary: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps({"ok": rep.ok, "summary": summary,
                          "errors": rep.errors, "warnings": rep.warnings},
                         ensure_ascii=False, indent=2))
        return
    for e in rep.errors:
        print(f"[ERR ] {Path(e['file']).name}:{e['where']}  {e['code']}  {e['message']}")
    for w in rep.warnings:
        print(f"[WARN] {Path(w['file']).name}:{w['where']}  {w['code']}  {w['message']}")
    print(f"\n机台 {summary['stations']} 个 · 方案 {summary['plans']} 个 · "
          f"错误 {summary['errors']} · 警告 {summary['warnings']}")
    print("结果：" + ("通过" if rep.ok else "未通过"))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="通用产测平台配置校验（station / plan）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例:\n"
               "  py -3.9 station_schema.py validate config/stations/*.yaml\n"
               "  py -3.9 station_schema.py check-all --json")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("validate", help="校验指定文件")
    p.add_argument("files", nargs="+")
    p.add_argument("--json", action="store_true", help="输出 JSON")

    p = sub.add_parser("check-all", help="校验 config/stations 与 config/plans 下的全部 yaml")
    p.add_argument("--json", action="store_true", help="输出 JSON")

    args = ap.parse_args(argv)

    if args.cmd == "validate":
        paths = [Path(f) for f in args.files]
    else:
        paths = sorted(STATION_DIR.glob("*.yaml")) + sorted(PLAN_DIR.glob("*.yaml"))
        if not paths:
            print(f"没有找到配置文件：{STATION_DIR} / {PLAN_DIR}")
            return 2

    rep, summary = validate_paths(paths)
    _print_report(rep, summary, getattr(args, "json", False))
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
