#!/usr/bin/env python3
"""FCT 环境初始化检查 — 检测控制机、DUT 连接、工具/文件是否就绪"""
import argparse
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))


def load_env_config(suite):
    """加载环境配置（与 run_test.py 同源）"""
    if suite == "v1.5":
        env_path = BASE_DIR / "config" / "env" / "j43.yaml"
    else:
        env_path = BASE_DIR / "config" / "env" / "dev.yaml"
    import yaml
    with open(env_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return _flatten_env(raw)


def _flatten_env(raw):
    """将嵌套 YAML 扁平化为 run_test.py 所用的 env dict"""
    env = {}
    devices = raw.get("devices", {})
    bmc = devices.get("bmc", {})
    os_cfg = devices.get("os", {})
    pc = devices.get("pc", {})
    baseline = raw.get("baseline", {})
    global_tools = raw.get("global_tools", {})

    env["ssh_host"] = bmc.get("host", "")
    env["ssh_user"] = bmc.get("user", "")
    env["ssh_pass"] = bmc.get("pass", "")
    env["serial_port_bmc"] = bmc.get("serial_port", "")
    env["serial_baud_bmc"] = bmc.get("serial_baud", 115200)

    env["ssh_oshost"] = os_cfg.get("host", "")
    env["ssh_osuser"] = os_cfg.get("user", "")
    env["ssh_ospass"] = os_cfg.get("pass", "")
    env["serial_port_cpu"] = os_cfg.get("serial_port", "")
    env["serial_baud_cpu"] = os_cfg.get("serial_baud", 115200)

    env["pc_host"] = pc.get("host", "")
    env["pc_user"] = pc.get("user", "")
    env["pc_pass"] = pc.get("pass", "")

    env["bmc_expected_ip"] = baseline.get("bmc_expected_ip", "")
    env["bmc_pxe_ip"] = baseline.get("bmc_pxe_ip", "")
    env["remote_os"] = baseline.get("remote_os", "")
    env["os_ssd_poh_max"] = baseline.get("os_ssd_poh_max", 1000)
    env["os_ssd_poh_max_750"] = baseline.get("os_ssd_poh_max_750", 1000)
    env["os_cmd_timeout"] = baseline.get("os_cmd_timeout", 10)
    env["os_time_diff_max"] = baseline.get("os_time_diff_max", 2000000000)
    env["iperf_server_ip"] = baseline.get("iperf_server_ip", "")
    env["iperf_min_mbps"] = baseline.get("iperf_min_mbps", 900)
    env["os_usb3_read_iops_min"] = baseline.get("os_usb3_read_iops_min", 900)
    env["os_usb3_write_iops_min"] = baseline.get("os_usb3_write_iops_min", 15)
    env["os_usb2_read_iops_min"] = baseline.get("os_usb2_read_iops_min", 900)
    env["os_usb2_write_iops_min"] = baseline.get("os_usb2_write_iops_min", 15)
    env["blacklist_words"] = baseline.get("blacklist_words", "")
    env["dmesg_blacklist"] = baseline.get("dmesg_blacklist", "")
    env["message_blacklist"] = baseline.get("message_blacklist", "")
    env["sel_blacklist"] = baseline.get("sel_blacklist", "")
    env["alioem_sel_blacklist"] = baseline.get("alioem_sel_blacklist", "")
    env["sel_whitelist"] = baseline.get("sel_whitelist", "")
    env["os_disk_used_max"] = baseline.get("os_disk_used_max", 90)
    env["os_net_min_up"] = baseline.get("os_net_min_up", 1)
    env["os_need_gateway"] = baseline.get("os_need_gateway", "true")
    env["os_cpu_min"] = baseline.get("os_cpu_min", 0)
    env["os_mem_total_min"] = baseline.get("os_mem_total_min", 0)
    env["os_mem_avail_min"] = baseline.get("os_mem_avail_min", 0)
    env["os_disk_count_min"] = baseline.get("os_disk_count_min", 0)

    env["os_eeupdate64e_cmd"] = global_tools.get("os_eeupdate64e_cmd", "eeupdate64e")
    env["os_ifconfig_path"] = global_tools.get("os_ifconfig_path", "/usr/sbin/ifconfig")
    env["os_moc_i2c_st_dir"] = global_tools.get("os_moc_i2c_st_dir", "")

    kk_cfg_path = BASE_DIR / "config" / "kk_test.yaml"
    if kk_cfg_path.exists():
        import yaml
        with open(kk_cfg_path, "r", encoding="utf-8") as f:
            kk = yaml.safe_load(f)
        env["kk_remote_dir"] = kk.get("kk_remote_dir", "")
        env["kk_start_cmd"] = kk.get("kk_start_cmd", "")
        env["kk_executable"] = kk.get("kk_executable", "")
        env["kk_log_pattern"] = kk.get("kk_log_pattern", "")
        env["kk_result_pattern"] = kk.get("kk_result_pattern", "")
    else:
        env["kk_remote_dir"] = ""
        env["kk_start_cmd"] = ""
        env["kk_executable"] = ""
        env["kk_log_pattern"] = ""
        env["kk_result_pattern"] = ""

    return env


def main():
    parser = argparse.ArgumentParser(description="FCT 环境初始化检查")
    parser.add_argument("--suite", default="v2.0", choices=["v1.5", "v2.0"],
                        help="测试套件: v2.0 (MOC 2.0) 或 v1.5 (MOC 1.5)")
    parser.add_argument("--dut", default=None,
                        help="多 DUT 模式: 指定 DUT 名称（如 dut-a），从 config/dut_pool.yaml 加载配置")
    parser.add_argument("--json", action="store_true",
                        help="以 JSON 格式输出结果（供脚本调用）")
    parser.add_argument("--auto-install", action="store_true",
                        help="自动安装缺失工具（下载+上传+MD5校验+安装）")
    args = parser.parse_args()

    # 加载环境配置
    if args.dut:
        dut_pool_path = BASE_DIR / "config" / "dut_pool.yaml"
        if not dut_pool_path.exists():
            print(f"[ERROR] DUT pool config not found: {dut_pool_path}")
            sys.exit(1)
        import yaml
        with open(dut_pool_path, "r", encoding="utf-8") as f:
            pool = yaml.safe_load(f)
        duts = pool.get("duts", {})
        if args.dut not in duts:
            print(f"[ERROR] DUT '{args.dut}' not found in {dut_pool_path}")
            print(f"  Available: {', '.join(duts.keys())}")
            sys.exit(1)
        env_config = duts[args.dut].get("env", {})
        if not env_config:
            print(f"[ERROR] No env config for DUT '{args.dut}'")
            sys.exit(1)
    else:
        env_config = load_env_config(args.suite)

    from tool.env_checker import EnvChecker
    checker = EnvChecker(env_config, suite=args.suite, auto_install=args.auto_install)
    results = checker.run_all()

    if args.json:
        import json
        out = [{"name": r.name, "status": r.status, "detail": r.detail,
                "blocking": r.blocking, "section": r.section} for r in results]
        print(json.dumps(out, ensure_ascii=False, indent=2))
        sys.exit(0 if not checker.has_blocking_errors() else 1)

    checker.print_report()
    sys.exit(1 if checker.has_blocking_errors() else 0)


if __name__ == "__main__":
    main()
