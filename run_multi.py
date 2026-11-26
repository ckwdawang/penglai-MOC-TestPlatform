#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MOC 多DUT测试平台入口
用法:
    python run_multi.py                                  # 交互菜单
    python run_multi.py --duts dut-a,dut-b --mode fct   # 批量指定
    python run_multi.py --duts all --mode both           # 所有DUT
    python run_multi.py --monitor-only                   # 只启动Web监控
    python run_multi.py --status                         # 查看状态
"""

import os
import sys
import time
import argparse
import signal
import threading
from pathlib import Path
from datetime import datetime

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from scheduler.scheduler import TaskScheduler


def parse_args():
    parser = argparse.ArgumentParser(description="MOC Multi-DUT Test Platform")
    parser.add_argument("--duts", type=str, default=None,
                        help="Comma-separated DUT IDs (e.g. dut-a,dut-b) or 'all'")
    parser.add_argument("--mode", type=str, choices=["fct", "kk", "both"], default=None,
                        help="Test mode: fct / kk / both")
    parser.add_argument("--suite", type=str, default=None,
                        help="Suite override: v1.5 / v2.0 (auto from dut_pool if not set)")
    parser.add_argument("--monitor-only", action="store_true",
                        help="Only start web monitor without running tests")
    parser.add_argument("--monitor-port", type=int, default=8080,
                        help="Web monitor port (default: 8080)")
    parser.add_argument("--status", action="store_true",
                        help="Show current DUT status and exit")
    parser.add_argument("--pool", type=str, default=None,
                        help="Path to dut_pool.yaml (default: config/dut_pool.yaml)")
    return parser.parse_args()


def suite_for_dut(dut_config, suite_override=None):
    """根据 DUT 配置确定 suite 名称"""
    if suite_override:
        return suite_override
    # 默认 v2.0
    return "v2.0"


def interactive_menu(scheduler):
    """交互式菜单: 选择 DUT、模式、suite"""
    duts = scheduler.get_dut_list()
    enabled = [d for d in duts if d['enabled']]

    print()
    print("=" * 65)
    print("  MOC Multi-DUT Test Platform")
    print("=" * 65)
    print()
    print("  Available DUTs:")
    print("  " + "-" * 60)
    for d in duts:
        status_mark = "[x]" if d['enabled'] else "[ ]"
        print(f"    {status_mark} {d['id']:8s}  {d['name']:25s}  BMC:{d['bmc_ip']:15s}  OS:{d['os_ip']}")
    print()
    print("  Test Modes:")
    print("    1) FCT only")
    print("    2) KK only")
    print("    3) FCT + KK (both)")
    print()
    print("  DUT Selection:")
    print("    a) All enabled DUTs")
    print("    s) Select specific DUTs")
    print("    q) Quit")
    print()
    print("=" * 65)

    # 选择模式
    mode_choice = input("  Select test mode (1/2/3): ").strip()
    mode_map = {"1": "fct", "2": "kk", "3": "both"}
    mode = mode_map.get(mode_choice)
    if not mode:
        print("  Invalid choice")
        return None, None, None

    # 选择 DUT
    dut_choice = input("  Select DUTs (a=all, s=select): ").strip().lower()
    if dut_choice == 'a':
        selected_duts = [d['id'] for d in enabled]
    elif dut_choice == 's':
        dut_input = input("  Enter DUT IDs (comma-separated, e.g. dut-a,dut-b): ").strip()
        selected_duts = [d.strip() for d in dut_input.split(',') if d.strip()]
        # 验证
        valid_ids = {d['id'] for d in duts}
        for d in selected_duts:
            if d not in valid_ids:
                print(f"  Unknown DUT: {d}")
                return None, None, None
    else:
        print("  Invalid choice")
        return None, None, None

    if not selected_duts:
        print("  No DUTs selected")
        return None, None, None

    # Suite 选择(每个 DUT 可以不同，这里统一选)
    print()
    print("  Suite (auto from DUT config, or override):")
    print("    0) Auto (from dut_pool.yaml)")
    print("    1) v1.5 (MOC 1.5)")
    print("    2) v2.0 (MOC 2.0)")
    suite_choice = input("  Select suite (0/1/2, default=0): ").strip()
    suite_map = {"1": "v1.5", "2": "v2.0"}
    suite = suite_map.get(suite_choice, None)  # None = auto

    return selected_duts, mode, suite


def start_web_monitor(scheduler, port=8080):
    """启动 Web 监控面板(非阻塞)"""
    try:
        from monitor.web import start_monitor
        monitor_thread = threading.Thread(
            target=start_monitor,
            args=(scheduler, port),
            daemon=True
        )
        monitor_thread.start()
        print(f"[Monitor] Web 监控面板已启动: http://0.0.0.0:{port}")
        return True
    except ImportError as e:
        print(f"[Monitor] Web 监控面板启动失败(缺少依赖): {e}")
        print(f"[Monitor] 请安装: pip install flask flask-socketio")
        return False


def show_status(scheduler):
    """显示所有 DUT 状态"""
    status = scheduler.get_all_status()
    print()
    print("=" * 70)
    print("  MOC Multi-DUT Status")
    print("=" * 70)
    print(f"  {'DUT':8s} {'Name':25s} {'BMC IP':15s} {'OS IP':15s} {'Status':10s} {'Result':8s}")
    print("  " + "-" * 66)
    for dut_id, info in status.items():
        task = info.get('task')
        if task:
            st = task['status']
            res = task['result']
            extra = f" ({task['current_test']})" if task.get('current_test') else ""
        else:
            st = "idle"
            res = "-"
            extra = ""
        print(f"  {dut_id:8s} {info['name']:25s} {info['bmc_ip']:15s} {info['os_ip']:15s} {st:10s} {res:8s}{extra}")
    print("=" * 70)


def main():
    args = parse_args()

    # 初始化调度器
    pool_path = args.pool or str(BASE_DIR / "config" / "dut_pool.yaml")
    scheduler = TaskScheduler(pool_path=pool_path)

    # 查看状态
    if args.status:
        show_status(scheduler)
        return

    # 只启动监控
    if args.monitor_only:
        start_web_monitor(scheduler, args.monitor_port)
        print("[Monitor] 按 Ctrl+C 退出...")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        return

    # 批量模式
    if args.duts and args.mode:
        if args.duts.lower() == 'all':
            selected_duts = [d['id'] for d in scheduler.get_dut_list() if d['enabled']]
        else:
            selected_duts = [d.strip() for d in args.duts.split(',') if d.strip()]
        mode = args.mode
        suite = args.suite
    else:
        # 交互模式
        selected_duts, mode, suite = interactive_menu(scheduler)
        if not selected_duts:
            return

    # 为每个 DUT 确定 suite
    dut_suite_map = {}
    for dut_id in selected_duts:
        dut_config = scheduler.duts.get(dut_id, {})
        dut_suite_map[dut_id] = suite_for_dut(dut_config, suite)

    # 显示任务摘要
    print()
    print("=" * 65)
    print("  Task Summary")
    print("=" * 65)
    for dut_id in selected_duts:
        s = scheduler.duts.get(dut_id, {})
        print(f"  {dut_id}: {s.get('name', dut_id)}  mode={mode}  suite={dut_suite_map[dut_id]}")
    print("=" * 65)

    confirm = input("  Start? (y/n): ").strip().lower()
    if confirm not in ('y', 'yes'):
        print("  Cancelled")
        return

    # 启动 Web 监控
    start_web_monitor(scheduler, args.monitor_port)

    # 注册信号处理
    def signal_handler(sig, frame):
        print("\n[Scheduler] Stopping all tasks...")
        scheduler.stop_all()
        scheduler.cleanup_temp_envs()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # 提交任务
    print()
    for dut_id in selected_duts:
        try:
            task = scheduler.submit(dut_id, mode, dut_suite_map[dut_id])
            print(f"[Scheduler] Submitted: {dut_id} ({scheduler.duts[dut_id].get('name', dut_id)})")
        except Exception as e:
            print(f"[Scheduler] Failed to submit {dut_id}: {e}")

    # 等待所有任务完成
    print()
    print("[Scheduler] All tasks submitted. Waiting for completion...")
    print("[Scheduler] Web monitor: http://localhost:8080")
    print()

    try:
        scheduler.wait_all()
    except KeyboardInterrupt:
        print("\n[Scheduler] Interrupted, stopping all tasks...")
        scheduler.stop_all()

    # 最终状态
    show_status(scheduler)

    # 清理
    scheduler.cleanup_temp_envs()
    print()
    print("[Scheduler] All tasks completed.")


if __name__ == "__main__":
    main()
