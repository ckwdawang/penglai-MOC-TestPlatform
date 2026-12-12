#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P3 自测：连接抽象 + 变量采集（不需要任何硬件）

跑法：
    py -3.9 tests/selftest_p3.py

覆盖：
    1. MockTransport 下 cmd / regex / const 三种采集
    2. 正则不匹配必须失败（不能静默返回空串）
    3. 采集失败即整轮失败（全量前置语义）
    4. 串口独占：端口被占时第二个申请者报错
    5. config.vars 读取、缓存、缺失报错
"""

import json
import os
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from transport import (MockTransport, SerialTransport, TransportError,  # noqa: E402
                       TransportPool, _serial_locks)
import extract_runner  # noqa: E402
import variable_store  # noqa: E402
import config.vars as casevars  # noqa: E402

FAILED = []


def check(name, fn):
    try:
        fn()
        print(f"[PASS] {name}")
    except AssertionError as exc:
        print(f"[FAIL] {name}: {exc}")
        FAILED.append(name)
    except Exception as exc:  # 未预期异常也要报出来
        print(f"[ERR ] {name}: {type(exc).__name__}: {exc}")
        FAILED.append(name)


def _station(steps, station_vars=None):
    """最小机台：一个 DUT，无 plan（不触发跨文件校验）。"""
    return {
        "id": "selftest",
        "name": "自测机台",
        "targets": [{
            "name": "host1", "role": "DUT", "transport": "ssh",
            "endpoint": {"host": "10.0.0.1", "port": 22},
            "capabilities": ["os"], "user": "root",
            "password_env": "SELFTEST_PASS",
        }],
        "variables": {"station": station_vars or {}, "extract": steps},
        "constants": {"limit": 750},
    }


def _run(station, replies, sets=None):
    """在 MockTransport 上跑一次采集。"""
    vs = variable_store.build(station, {})
    pool = TransportPool(lambda t: MockTransport(t, replies=replies))
    values, details = extract_runner.run_extract(station, vs, pool, log=lambda m: None)
    if sets:
        values.update(sets)
    vs.apply_extract(values)
    return vs, values, details


def t_cmd_const():
    st = _station([
        {"name": "fw", "from": "host1", "method": "cmd", "cmd": "cat /etc/ver"},
        {"name": "fixed", "from": "host1", "method": "const", "value": "X1"},
    ])
    vs, values, _ = _run(st, {"/etc/ver": "  v2.3  "})
    assert values["fw"] == "v2.3", values          # 两端空白被去掉
    assert values["fixed"] == "X1", values
    assert vs.resolve("fw") == "v2.3"


def t_regex():
    st = _station([{
        "name": "sn", "from": "host1", "method": "regex",
        "cmd": "dmidecode -s baseboard-serial-number",
        "pattern": "^([A-Z0-9]{8,})$",
    }])
    _, values, _ = _run(st, {"dmidecode": "TD11101001036854\n"})
    assert values["sn"] == "TD11101001036854", values


def t_regex_miss_must_fail():
    st = _station([{
        "name": "sn", "from": "host1", "method": "regex",
        "cmd": "dmidecode", "pattern": "^([A-Z]{20})$",
    }])
    try:
        _run(st, {"dmidecode": "no-match-here"})
    except extract_runner.ExtractError as exc:
        assert "正则未匹配" in str(exc), exc
        return
    raise AssertionError("正则不匹配时应当抛 ExtractError")


def t_extract_failure_aborts():
    """第一条就失败：后面的步骤不应被执行，整体抛错（全量前置）。"""
    st = _station([
        {"name": "bad", "from": "host1", "method": "regex", "cmd": "x", "pattern": "^z$"},
        {"name": "after", "from": "host1", "method": "const", "value": "should-not-run"},
    ])
    mock_holder = {}

    def factory(target):
        m = MockTransport(target, replies={"x": "y"})
        mock_holder["m"] = m
        return m

    vs = variable_store.build(st, {})
    try:
        with TransportPool(factory) as pool:
            extract_runner.run_extract(st, vs, pool, log=lambda m: None)
    except extract_runner.ExtractError:
        pass
    else:
        raise AssertionError("采集失败应当中止")
    cmds = [c.get("cmd") for c in mock_holder["m"].calls if c["action"] == "exec"]
    assert cmds == ["x"], f"失败后不应继续执行，实际调用: {cmds}"


def t_serial_exclusive():
    """串口独占：手工占位后再 open 必须被拒。"""
    target = {"name": "uut", "role": "UUT", "parent": "host1",
              "transport": "serial", "capabilities": ["console"],
              "endpoint": {"port": "COM_SELFTEST", "baud": 115200}}
    t = SerialTransport(target)
    _serial_locks["COM_SELFTEST"] = "someone-else"
    try:
        try:
            t.open()
        except TransportError as exc:
            assert "独占" in str(exc), exc
        else:
            raise AssertionError("串口被占时应当报错")
    finally:
        _serial_locks.pop("COM_SELFTEST", None)
        # 让 close() 不误删别人的锁
        t.close()


def t_vars_reader():
    tmp = Path(tempfile.mkdtemp(prefix="moc_vars_selftest_")) / "v.json"
    tmp.write_text(json.dumps({
        "station": "st-demo",
        "variables": {"demo_sn": "TD1", "demo_limit": 750, "demo_combo": "TD1-750"},
    }, ensure_ascii=False), encoding="utf-8")

    old = os.environ.get(casevars.ENV_NAME)
    os.environ[casevars.ENV_NAME] = str(tmp)
    casevars.reset_cache()
    try:
        assert casevars.var("demo_sn") == "TD1"
        assert casevars.var("demo_combo") == "TD1-750"
        assert casevars.has("demo_limit")
        assert casevars.var("nope", "dft") == "dft"
        try:
            casevars.var("nope", required=True)
        except casevars.VarMissing as exc:
            assert "nope" in str(exc)
        else:
            raise AssertionError("required=True 缺失时应抛 VarMissing")
        # 缓存应按 mtime 失效
        data = json.loads(tmp.read_text(encoding="utf-8"))
        data["variables"]["demo_sn"] = "TD2"
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        casevars.reset_cache()
        assert casevars.var("demo_sn") == "TD2"
    finally:
        if old is None:
            os.environ.pop(casevars.ENV_NAME, None)
        else:
            os.environ[casevars.ENV_NAME] = old
        casevars.reset_cache()


def t_unopened_serial_does_not_steal_lock():
    target = {"name": "uut2", "role": "UUT", "parent": "host1",
              "transport": "serial", "capabilities": ["console"],
              "endpoint": {"port": "COM_SELFTEST2", "baud": 115200}}
    t = SerialTransport(target)
    t.close()   # 从未 open，close 不应留锁
    assert "COM_SELFTEST2" not in _serial_locks, _serial_locks


def main():
    print("=== P3 自测（无需硬件）===")
    check("cmd / const 采集与去空白", t_cmd_const)
    check("regex 采集并取分组", t_regex)
    check("regex 不匹配必须失败", t_regex_miss_must_fail)
    check("采集失败即中止（全量前置）", t_extract_failure_aborts)
    check("串口独占（被占时报错）", t_serial_exclusive)
    check("未开启的连接不占锁", t_unopened_serial_does_not_steal_lock)
    check("用例侧变量读取", t_vars_reader)
    print()
    if FAILED:
        print(f"结果：{len(FAILED)} 项失败 -> {', '.join(FAILED)}")
        return 1
    print("结果：全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
