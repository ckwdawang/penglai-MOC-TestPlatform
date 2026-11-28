# -*- coding: utf-8 -*-
"""批次阶段编排：FCT 全批 → 挑选合格 → KK 全批。

## 为什么需要它

老化架一次上架 40 台。如果每台各自"跑完 FCT 接着跑 KK"，一块 SSD 已经挂了的
板子会白跑 9 小时 KK —— 机位时间被白白吃掉，而且这一晚只能跑一轮。
正确顺序是：**全批先过 FCT，把不合格的挑出来，只让合格的进 KK**。
这样夜间一轮的产出从"40 台各跑各的"变成"40 台先筛一遍，合格的一起老化"。

## 实现方式

守护线程每 5 秒扫一次活跃批次，**事件驱动式推进**，不依赖 run 结束回调：
- 回调跑在 worker 线程里，做数据库写 + 再提交任务容易和线程池互相等待
- 服务重启后没有回调可依赖，而线程扫表天然可恢复

## 幂等性

`advance()` 每次进入都先看"这个批次是不是已经有 KK run 了"。
即使上一轮在创建 KK run 的中途崩溃，下次 tick 也不会重复创建。

## 不做什么

- 不改变单台 run 的执行逻辑（run 仍是原子单元，只是分两次创建）
- 不动 `run_test.py` / `TestRunner.py`
- 不负责停止：批次停止走各 run 的 stop，编排器看到全终态就会停止推进
"""

import threading
import time
from typing import Any, Dict

import lots
import run_manager
import runs

#: 扫描间隔。批次推进的粒度就是它，5 秒对 4~10 小时的 KK 完全够用，
#: 又不会因为 FCT 只有 20 分钟而显得迟钝。
TICK_SECONDS = float(__import__("os").environ.get("LOT_ORCHESTRATOR_INTERVAL", "5"))

_thread = None
_stop = threading.Event()


def advance(lot: Dict[str, Any]) -> bool:
    """尝试把批次推进到下一个阶段。返回是否发生了推进（便于日志）。"""
    lot_id = lot["id"]
    phase = lot.get("phase") or lots.PHASE_DONE
    if phase != lots.PHASE_FCT:
        return False

    # 幂等保护：已经有 KK 批了就只补状态，不重复创建
    if lots.runs_of_lot(lot_id, "kk"):
        lots.set_phase(lot_id, lots.PHASE_KK)
        lots.refresh_lot(lot_id)
        return False

    fct_runs = lots.runs_of_lot(lot_id, "fct")
    if not fct_runs:
        return False

    # 还有没跑完的，等下一轮
    if any(r["status"] in runs.RunStatus.ACTIVE for r in fct_runs):
        return False

    passed = [r for r in fct_runs if r["status"] == runs.RunStatus.PASS]
    if not passed:
        # 全批不合格：直接收尾，不进 KK
        lots.set_phase(lot_id, lots.PHASE_DONE)
        lots.refresh_lot(lot_id)
        print(f"[lot] {lot_id} FCT 全批无合格机位（{len(fct_runs)} 台），不进入 KK")
        return True

    ok, failed = 0, []
    for r in passed:
        try:
            run_manager.submit_run(
                dut_id=r["dut_id"],
                suite=r.get("suite") or lot.get("suite") or "",
                sn=r.get("sn") or "",
                test_mode=r.get("test_mode") or lot.get("test_mode") or "formal",
                stages=["kk"],
                kk_version=r.get("kk_version") or lot.get("kk_version") or "moc20",
                operator=r.get("operator") or lot.get("operator") or "",
                skip_env_check=bool(r.get("skip_env_check")),
                lot_id=lot_id,
            )
            ok += 1
        except Exception as exc:
            failed.append(f"{r['dut_id']}: {exc}")

    lots.set_phase(lot_id, lots.PHASE_KK if ok else lots.PHASE_DONE)
    lots.refresh_lot(lot_id)
    print(f"[lot] {lot_id} FCT 结束：{len(passed)} 台合格，已创建 {ok} 个 KK 任务"
          + (f"，{len(failed)} 台失败：{failed[:3]}" if failed else ""))
    return True


def tick() -> int:
    """扫一遍活跃批次。返回本次推进了多少个。"""
    moved = 0
    for lot in lots.list_active_lots():
        try:
            if advance(lot):
                moved += 1
        except Exception as exc:
            print(f"[lot] 推进批次 {lot.get('id')} 失败: {type(exc).__name__}: {exc}")
    return moved


def _loop() -> None:
    # 启动先等一会儿，避免和 lifespan 里的恢复逻辑抢
    _stop.wait(2.0)
    while not _stop.is_set():
        try:
            tick()
        except Exception as exc:
            print(f"[lot] 编排线程异常: {type(exc).__name__}: {exc}")
        _stop.wait(TICK_SECONDS)


def start() -> None:
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="lot-orchestrator", daemon=True)
    _thread.start()
    print(f"[lot] 批次编排线程已启动（间隔 {TICK_SECONDS}s）")


def stop() -> None:
    _stop.set()


def status() -> Dict[str, Any]:
    return {
        "running": bool(_thread and _thread.is_alive()),
        "interval": TICK_SECONDS,
        "active_lots": len(lots.list_active_lots()),
    }
