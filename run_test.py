#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Kingkong / Kunlun 测试启动器
用法:
    python run_test.py                         # 交互菜单
    python run_test.py --mode fct              # 只跑 FCT(kunlun TestRunner)
    python run_test.py --mode fct --suite v1.5 # 跑 V1.5 FCT
    python run_test.py --mode fct --suite v2.0 # 跑 V2.0 FCT
    python run_test.py --mode kk               # 只跑 Kingkong MOC 2.0 (SSH 到 DUT)
    python run_test.py --mode kk --kk-version moc15  # 跑 Kingkong MOC 1.5
    python run_test.py --mode both             # 先 FCT,完成后询问是否跑 Kingkong
    python run_test.py --mode kk --dry-run     # 模拟 DUT 跑 Kingkong(不真实连接)
    python run_test.py --mode deploy           # 打包并上传 kingkong 包到 DUT
    python run_test.py --mode fct --test-mode debug   # 调试模式: 跳过扫码绑定
    python run_test.py --mode fct --test-mode formal  # 正式模式: 测试前扫码绑定 SN(默认)
    python run_test.py --mode fct --skip-env-check    # 跳过环境检查(演示/调试用, 结果不代表真实硬件)
"""

import os
import sys
import time
import yaml
import shutil
import subprocess
from pathlib import Path
from datetime import datetime

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from config.settings import get_env_config, get_suite_info, SUITE_DIR, get_test_log_dir, get_round_dir_name

KK_CONFIG_FILE = BASE_DIR / "config" / "kk_test.yaml"

DRY_RUN = "--dry-run" in sys.argv

#: 跳过 FCT 前置环境检查。
#: 用于演示 / 调试 / 单项复测等"明知环境检查会失败但仍要跑用例"的场景。
#: 默认 False —— 不传该参数时行为与历史版本完全一致。
#:
#: 修复说明（2026-11-13）：此前第 231 行引用了 SKIP_ENV_CHECK 但从未定义，
#: 导致**每次环境检查失败都会抛 NameError 崩溃**，既看不到"环境检查未通过，中止测试"，
#: 也不会执行 release_binding()，可能把 SN 留在已绑定状态。此处补上定义。
SKIP_ENV_CHECK = "--skip-env-check" in sys.argv

#: KK 断点续跑：跳过"部署 + 启动"，直接接管 DUT 上已经在跑的 KK 进程。
#:
#: 使用场景：MOC2.0 的 KK 要 9~10 小时，平台服务中途重启（或升级）后，
#: DUT 上的 KK 进程其实还在跑（setsid nohup 启动，不受平台影响），
#: 只是平台这边丢了轮询。用本参数重连即可继续等待并在结束时拉取报告，
#: **不会重新开始一次 9 小时的老化**。
#:
#: wait_kk_finish() 内部用 is_kk_alive() 查 DUT 上的 kk.py 进程，
#: 因此对"进程还在跑"和"已经跑完"两种情况都成立：
#: 前者继续等，后者立即收尾拉报告。
KK_RESUME = "--kk-resume" in sys.argv

KK_CMD_OVERRIDE = None
if "--kk-cmd" in sys.argv:
    idx = sys.argv.index("--kk-cmd")
    if idx + 1 < len(sys.argv):
        KK_CMD_OVERRIDE = sys.argv[idx + 1]

# ==================== KK 版本选择 ====================
KK_VERSION_ARG = None
if "--kk-version" in sys.argv:
    idx = sys.argv.index("--kk-version")
    if idx + 1 < len(sys.argv):
        KK_VERSION_ARG = sys.argv[idx + 1].strip().lower()
        if KK_VERSION_ARG not in ("moc15", "moc20"):
            print(f"[KK] 无效 --kk-version: {KK_VERSION_ARG}, 仅支持 moc15 / moc20")
            sys.exit(1)

# ==================== Suite 选择 ====================
SUITE_ARG = None
if "--suite" in sys.argv:
    idx = sys.argv.index("--suite")
    if idx + 1 < len(sys.argv):
        SUITE_ARG = sys.argv[idx + 1]

# ==================== 自动安装 ====================
AUTO_INSTALL = "--auto-install" in sys.argv

# ==================== 测试模式选择(--test-mode debug|formal) ====================
# formal: 测试前必须扫码绑定 SN; debug: 跳过绑定(默认值来自 config/sn_bind.yaml)
TEST_MODE_ARG = None
if "--test-mode" in sys.argv:
    idx = sys.argv.index("--test-mode")
    if idx + 1 < len(sys.argv):
        TEST_MODE_ARG = sys.argv[idx + 1].strip().lower()
        if TEST_MODE_ARG not in ("debug", "formal"):
            print(f"[SN] 无效 --test-mode: {TEST_MODE_ARG}, 仅支持 debug / formal")
            sys.exit(1)

# 本次会话上下文(SN 绑定/结果回填/物料记录); 由各流程写入, main() 结束时生成物料
SESSION = {}


def load_kk_config():
    with open(KK_CONFIG_FILE, 'r', encoding='utf-8') as f:
        cfg = yaml.safe_load(f)
    env = get_env_config()
    cfg['kk_host'] = (cfg.get('kk_host') or env.get('ssh_oshost', '')).strip()
    cfg['kk_user'] = (cfg.get('kk_user') or env.get('ssh_osuser', 'root')).strip()
    cfg['kk_password'] = (cfg.get('kk_password') or env.get('ssh_ospass', '')).strip()

    # 确定 KK 版本: 命令行 --kk-version 优先, 否则读 kk_version 配置
    version = KK_VERSION_ARG or cfg.get('kk_version', 'moc20')
    cfg['kk_version'] = version

    if version == 'moc15':
        # 使用 MOC 1.5 包
        cfg['kk_remote_dir'] = cfg.get('kk_remote_dir_moc15', '/home/kk/kingkong_3.6.34-48')
        cfg['kk_start_cmd'] = cfg.get('kk_start_cmd_moc15',
            'setsid nohup python kk.pyc -m default -t default -c testcase/testcase_J43_moc15.yaml > kkout 2>&1 < /dev/null &')
        cfg['kk_is_moc15'] = True
    else:
        # 使用 MOC 2.0 包 (默认: kingkong_3.6.34-48 + testcase_full.yaml)
        cfg['kk_remote_dir'] = cfg.get('kk_remote_dir', '/home/kk/kingkong_3.6.34-48')
        cfg['kk_start_cmd'] = cfg.get('kk_start_cmd',
            'setsid nohup python kk.pyc -m default -t default -c testcase/testcase_full.yaml > kkout 2>&1 < /dev/null &')
        cfg['kk_is_moc15'] = False

    return cfg


class FakeSSHResult:
    def __init__(self, returncode, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeSSH:
    """模拟 DUT:启动命令后第 3 次轮询结束,并生成 TestReport"""

    def __init__(self, hostname, username, password):
        self.poll_count = 0
        self.report = (
            "kk_start_time: 2026-01-01 00:00:00\n"
            "testcase: [MemPerfTest, CpuPerfTest]\n"
            "testresults:\n"
            "  MemPerfTest: PASS\n"
            "  CpuPerfTest: PASS\n"
            "FinalResult: PASS\n"
            "errorinfo: ''\n"
        )

    def connect(self):
        print("[DRY-RUN] 模拟连接 DUT")

    def run(self, command, timeout=None, **kwargs):
        self.poll_count += 1
        if "grep kk.pyc" in command or "grep kk.py" in command:
            self.grep_count = getattr(self, 'grep_count', 0) + 1
            alive = "1" if self.grep_count < 2 else "0"
            return FakeSSHResult(0, alive)
        if "TestReport.yaml" in command:
            return FakeSSHResult(0, self.report)
        if command.startswith("ls -ld"):
            return FakeSSHResult(0, "drwxr-xr-x 2 root root 4096 /home/kk/kingkong_3.6.34-48\n50\n")
        if command.startswith("chmod"):
            return FakeSSHResult(0, "PERM_FIX_DONE\n")
        if command.startswith("cd "):
            return FakeSSHResult(0, "[DRY-RUN] 已启动 kk.pyc")
        if command.startswith("ls "):
            return FakeSSHResult(0, "MemStressTest.logs\nTestReport.yaml")
        return FakeSSHResult(0, "")

    def close(self):
        pass


def connect_dut(cfg):
    if DRY_RUN:
        return FakeSSH(cfg['kk_host'], cfg['kk_user'], cfg['kk_password'])
    from tool.ssh_runner import SSHRunner
    return SSHRunner(hostname=cfg['kk_host'], username=cfg['kk_user'], password=cfg['kk_password'])


def run_env_check(suite=None, auto_install=False):
    """执行 FCT 环境初始化检查,返回退出码"""
    from tool.env_checker import EnvChecker
    env_config = get_env_config()
    checker = EnvChecker(env_config, suite=suite or "v2.0", auto_install=auto_install)
    checker.run_all()
    checker.print_report()
    return 0 if not checker.has_blocking_errors() else 1


def ensure_sn_bound(kind, suite=None):
    """测试前置: 按测试模式执行 SN 扫码绑定。
    debug 模式跳过绑定; formal 模式扫码 → 校验 → 绑定 → SN 注入(FRU 字段/日志目录命名)。
    返回 (是否继续, SESSION)
    """
    from tool.sn_binder import (load_sn_config, resolve_test_mode, run_scan_flow,
                                set_sn_env, get_sn_env, inject_fru)
    cfg = load_sn_config()
    tmode = resolve_test_mode(cfg, TEST_MODE_ARG)
    SESSION["test_mode"] = tmode
    SESSION.setdefault("suite", suite or "")
    SESSION.setdefault("mode", kind)
    SESSION.setdefault("operator", (cfg.get("operator") or {}).get("name", ""))
    SESSION.setdefault("station", (cfg.get("operator") or {}).get("station", ""))
    env = get_env_config()
    SESSION.setdefault("dut_host", (env.get("ssh_oshost") or "").strip())
    SESSION.setdefault("bmc_host", (env.get("ssh_host") or "").strip())

    if not cfg.get("enabled", True) or tmode != "formal":
        if tmode == "debug":
            print("[SN] debug 模式: 跳过扫码绑定")
        SESSION.setdefault("sn", "")
        return True, SESSION

    sn = SESSION.get("sn") or get_sn_env()
    if sn:
        print(f"[SN] 复用已绑定 SN: {sn}")
        SESSION["sn"] = sn
        return True, SESSION

    ctx = {
        "dut_host": SESSION.get("dut_host", ""),
        "bmc_host": SESSION.get("bmc_host", ""),
        "suite": suite or "",
        "mode": kind,
        "test_mode": tmode,
        "operator": SESSION.get("operator", ""),
        "station": SESSION.get("station", ""),
    }
    sn = run_scan_flow(cfg, ctx)
    if not sn:
        print("[SN] 扫码绑定未完成, 中止本次测试")
        return False, SESSION
    SESSION["sn"] = sn
    SESSION["bind_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    set_sn_env(sn)
    inject_fru(sn, cfg)
    return True, SESSION


def run_fct(suite=None, auto_install=False):
    """执行 kunlun FCT 测试(TestRunner.py),返回退出码"""
    # SN 扫码绑定(formal 模式, 前置检查之前)
    ok, _sess = ensure_sn_bound("fct", suite)
    if not ok:
        return 1
    # 环境检查
    print("[FCT] 执行环境初始化检查...")
    env_rc = run_env_check(suite=suite, auto_install=auto_install)
    if env_rc != 0:
        if not SKIP_ENV_CHECK:
            print("[FCT] 环境检查未通过，中止测试")
            if SESSION.get("sn"):
                from tool.sn_binder import release_binding
                release_binding(SESSION["sn"], "环境检查未通过, 测试未执行")
            return env_rc
        print("[FCT] 已指定 --skip-env-check：忽略环境检查失败，继续执行用例"
              "（注意：结果不代表真实硬件状态）\n")
    else:
        print("[FCT] 环境检查通过\n")

    from config.settings import get_suite_info
    info = get_suite_info()
    if suite:
        info["name"] = suite
        # 重新加载 suite 配置获取显示名
        suite_file = BASE_DIR / "config" / "suites" / f"{suite}.yaml"
        if suite_file.exists():
            import yaml as _yaml
            with open(suite_file, 'r', encoding='utf-8') as _f:
                _sc = _yaml.safe_load(_f) or {}
            info["display_name"] = _sc.get("name", suite)
            info["test_plan"] = str(BASE_DIR / "config" / _sc.get("test_plan", "test_plan.yaml"))
            info["testcase_dir"] = str(BASE_DIR / _sc.get("testcase_dir", "testcase"))

    suite_label = info.get("display_name", "Default")
    print("=" * 60)
    print(f"  开始执行 FCT 测试 — {suite_label}")
    print(f"  测试计划: {info['test_plan']}")
    print(f"  用例目录: {info['testcase_dir']}")
    print("=" * 60)

    runner = "TestRunner.pyc" if not (BASE_DIR / "TestRunner.py").exists() else "TestRunner.py"
    cmd = [sys.executable, runner]
    if suite:
        cmd.extend(["--suite", suite])
    # 多DUT模式: 传递 env 文件路径
    env_file = os.environ.get('MOC_ENV_FILE')
    if env_file:
        cmd.extend(["--env-file", env_file])

    # 本轮存档目录: MOC_RUN_ID 透传给 TestRunner, 保证父/子进程日志目录命名一致
    # 编排层（web 提交）会通过 MOC_ROUND_STAMP 指定唯一标识，用于多 DUT 并发时
    # 区分各自的轮次目录；不传时沿用当前时间，CLI 直接运行的命名格式保持不变。
    run_stamp = os.environ.get("MOC_ROUND_STAMP") or datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    os.environ["MOC_RUN_ID"] = run_stamp
    fct_start = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    proc = subprocess.run(cmd, cwd=str(BASE_DIR))
    fct_end = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    fct_result = "PASS" if proc.returncode == 0 else "FAIL"
    fct_log_dir = get_test_log_dir("runs") / get_round_dir_name(run_stamp)
    SESSION.update({
        "fct_result": fct_result,
        "fct_log_dir": str(fct_log_dir),
        "fct_start": fct_start,
        "fct_end": fct_end,
        "test_started": True,
    })
    if SESSION.get("sn"):
        from tool.sn_binder import update_binding_result
        update_binding_result(SESSION["sn"], "fct", fct_result,
                              log_dir=str(fct_log_dir), start=fct_start, end=fct_end,
                              finalize=SESSION.get("mode") != "both")
    print(f"[FCT] 本轮日志目录: {fct_log_dir}")
    if proc.returncode == 0:
        print(f"\n[FCT] {suite_label} 测试通过 (exit=0)")
    else:
        print(f"\n[FCT] {suite_label} 测试存在失败项 (exit={proc.returncode})")
    return proc.returncode


def diagnose_kk_start(ssh, cfg):
    """启动失败时收集诊断信息"""
    remote_dir = cfg['kk_remote_dir']
    lines = []
    r = ssh.run(f"ls -ld {remote_dir} 2>&1; ls {remote_dir} 2>&1 | head -30", timeout=30)
    lines.append(f"[目录检查] {remote_dir}:\n{r.stdout}")
    r = ssh.run(f"cat {remote_dir}/kkout 2>&1 | tail -30", timeout=30)
    if r.stdout.strip():
        lines.append(f"[kkout 内容] (tail -30):\n{r.stdout}")
    else:
        lines.append("[kkout 内容] 不存在或为空")
    r = ssh.run("which python python2 python3 2>&1; python --version 2>&1; python2 --version 2>&1", timeout=30)
    lines.append(f"[Python 环境]:\n{r.stdout}")
    r = ssh.run(f"df -h {remote_dir.split('/')[1] and '/home'} 2>&1 | tail -3", timeout=30)
    lines.append(f"[磁盘空间]:\n{r.stdout}")
    return "\n".join(lines)


def start_kk(ssh, cfg):
    """在 DUT 上启动 kingkong,返回 (是否启动成功, 输出)"""
    remote_dir = cfg['kk_remote_dir']
    kklog = f"{remote_dir}/kklog"
    is_moc15 = cfg.get('kk_is_moc15', False)

    print(f"[KK] 清理残留 kk 进程...")
    ssh.run("pkill -9 -f kk.pyc; pkill -9 -f kk.py; sleep 1", timeout=20)

    # MOC 1.5 专用: 清除 CMCI (/var/log/messages 轮转) + SEL
    if is_moc15:
        print(f"[KK] MOC 1.5 模式: 清除 CMCI (/var/log/messages 轮转) + SEL...")
        ssh.run("dmesg -C", timeout=10)
        ssh.run(
            "cp /var/log/messages /var/log/messages.bak.$(date +%s) 2>/dev/null; "
            "> /var/log/messages; "
            "service rsyslog restart 2>/dev/null || systemctl restart rsyslog 2>/dev/null || true; "
            "for f in /var/log/messages-*; do > \"$f\" 2>/dev/null; done",
            timeout=15
        )
        ssh.run("ipmitool sel clear 2>/dev/null", timeout=15)
        import time as _time
        _time.sleep(3)

    # 彻底清理旧 kklog（强制删除，避免旧 TestReport/kk_process 干扰新测试）
    print(f"[KK] 清理旧 kklog 目录...")
    ssh.run(f"rm -rf {kklog}", timeout=20)
    ssh.run(f"mkdir -p {kklog}", timeout=10)
    # 清理 kkout 残留
    ssh.run(f"> {remote_dir}/kkout", timeout=10)
    # 清理旧的 tar.xz 日志包（避免文件名含特殊字符导致后续打包失败）
    ssh.run(f"rm -f {remote_dir}/kklog_*.tar.xz", timeout=10)
    # 验证清理结果
    check = ssh.run(f"ls {kklog} 2>/dev/null | wc -l", timeout=10)
    remaining = (check.stdout or "").strip()
    if remaining != "0":
        print(f"[KK] 警告: kklog 清理后仍有 {remaining} 个文件残留")
    else:
        print(f"[KK] kklog 已清理完毕")

    cmd = f"cd {remote_dir} && {cfg['kk_start_cmd']}"
    print(f"[KK] 启动命令: {cmd}")
    # detach=True: 启动命令本身不再等待 channel EOF(nohup 后台进程会占住 channel 导致 PipeTimeout)
    ssh.run(cmd, timeout=20, detach=True, settle=2.0)
    for attempt in range(3):
        time.sleep(5)
        r = ssh.run("ps aux | grep kk.pyc | grep -v grep | wc -l", timeout=20)
        alive = (r.stdout or "").strip() != "0"
        if alive:
            return True, ""
        print(f"[KK] 第 {attempt + 1} 次检查进程未发现, 继续等待...")
    print("[KK] 进程未启动, 收集诊断信息:")
    diag = diagnose_kk_start(ssh, cfg)
    print(diag)
    return False, diag


def is_kk_alive(ssh):
    r = ssh.run("ps aux | grep kk.py | grep -v grep | wc -l", timeout=30)
    return (r.stdout or "").strip() != "0"


def _fetch_kklog_fallback(ssh, remote_kklog, local_dir):
    """SFTP 失败时的逐文件拉取兜底"""
    names = [
        "TestReport.yaml", "kk_process.yaml", "kkout",
        "InitCheckTest.log", "CpuPerfTest.log", "MemPerfTest.log",
        "StoragePerfTest.log", "StorageStressTest.log", "CpuCTCStressTest.log",
        "DynamicStress.log", "SinePowerStress.log", "Moc2StressTest.log",
        "dmesg", "messages",
    ]
    for name in names:
        r = ssh.run(f"cat {remote_kklog}/{name} 2>/dev/null", timeout=30)
        if r.stdout.strip():
            (local_dir / name).write_text(r.stdout, encoding='utf-8', errors='ignore')


def fetch_kk_report(ssh, cfg):
    """拉取 kklog 下的测试报告与日志到本地,返回 TestReport 内容 dict"""
    import tarfile, io, tempfile
    remote_dir = cfg['kk_remote_dir']
    remote_kklog = f"{remote_dir}/kklog"
    # 同 FCT: 编排层可指定 MOC_KK_STAMP 保证并发轮次目录唯一，缺省仍用当前时间
    stamp = os.environ.get("MOC_KK_STAMP") or datetime.now().strftime("%Y%m%d_%H%M%S")
    # 按 KK 版本分目录: moc15→logs/MOC1_5_kk_run, moc20→logs/MOC2_0_kk_run
    local_dir = get_test_log_dir('kk_run', cfg.get('kk_version', 'moc20')) / get_round_dir_name(stamp)
    local_dir.mkdir(parents=True, exist_ok=True)

    # --- 方案 A: tar+fetch 整个 kklog ---
    tar_ok = False
    ssh.run(f"tar czf /tmp/kklog.tar.gz -C {remote_dir} kklog 2>/dev/null", timeout=60)
    try:
        sftp_client = ssh.client.open_sftp()
        try:
            with sftp_client.open("/tmp/kklog.tar.gz", "rb") as f:
                tar_data = f.read()
            sftp_client.close()
            with tarfile.open(fileobj=io.BytesIO(tar_data), mode="r:gz") as tar:
                tar.extractall(path=str(local_dir))
            tar_ok = True
            print(f"[KK] 日志已拉取: {local_dir} ({len(list(local_dir.rglob('*')))} 个文件)")
        except Exception as e:
            print(f"[KK] SFTP 拉取失败: {e}")
            try:
                sftp_client.close()
            except Exception:
                pass
    except Exception as e:
        print(f"[KK] tar+fetch 异常: {e}")

    # --- 方案 B: 逐文件兜底 ---
    if not tar_ok:
        print("[KK] 使用逐文件兜底拉取...")
        _fetch_kklog_fallback(ssh, remote_kklog, local_dir)

    # --- 读取 TestReport ---
    report_raw = ""
    tr_path = local_dir / "TestReport.yaml"
    if tr_path.exists():
        report_raw = tr_path.read_text(encoding='utf-8', errors='ignore')
    else:
        r = ssh.run(f"cat {remote_kklog}/TestReport.yaml 2>/dev/null", timeout=30)
        report_raw = r.stdout
        if report_raw.strip():
            tr_path.write_text(report_raw, encoding='utf-8', errors='ignore')

    # 清理远程临时 tar
    ssh.run("rm -f /tmp/kklog.tar.gz", timeout=10)

    # 拉取成功后清理远程 kklog 目录，释放 DUT 磁盘空间
    if tar_ok:
        ssh.run(f"rm -rf {remote_kklog} && mkdir -p {remote_kklog}", timeout=20)

    report = None
    if report_raw.strip():
        try:
            report = yaml.safe_load(report_raw)
        except Exception:
            report = None
    return local_dir, report, report_raw


def parse_kk_result(report, report_raw):
    """从 TestReport 中解析最终结果: PASS / FAIL / UNKNOWN"""
    if report is None:
        low = (report_raw or "").lower()
        if "fail" in low:
            return "FAIL"
        if "pass" in low:
            return "PASS"
        return "UNKNOWN"

    candidates = []
    if isinstance(report, dict):
        for key in ["FinalResult", "final_result", "Result", "result", "ResultCode", "finalresult"]:
            if key in report:
                candidates.append(str(report[key]))
        tr = report.get("testresults")
        if isinstance(tr, dict):
            candidates.append(str(tr))
    for c in candidates:
        if c and "fail" in c.lower():
            return "FAIL"
    for c in candidates:
        if c and "pass" in c.lower():
            return "PASS"
    return "UNKNOWN"


def wait_kk_finish(ssh, cfg):
    """轮询等待 kingkong 结束,返回 (最终结果, 本地日志目录)"""
    interval = int(cfg.get('kk_poll_interval', 60))
    max_seconds = int(float(cfg.get('kk_max_wait_hours', 48)) * 3600)
    elapsed = 0
    while elapsed < max_seconds:
        if not is_kk_alive(ssh):
            break
        elapsed += interval
        print(f"[KK] 测试进行中... 已等待 {elapsed // 60} 分钟", flush=True)
        peek = ssh.run(f"tail -4 {cfg['kk_remote_dir']}/kkout 2>/dev/null; echo ---; cat {cfg['kk_remote_dir']}/kklog/kk_process.yaml 2>/dev/null", timeout=20)
        lines = (peek.stdout or "").splitlines()
        in_yaml = False
        for line in lines:
            if line.strip() == "---":
                in_yaml = True
                continue
            if not in_yaml:
                if line.strip():
                    print(f"    kkout | {line.strip()}")
                continue
            if "Result:" in line and any(k in line for k in ("RUNNING", "FAIL")):
                pass
            if "Result: RUNNING" in line or "Result: FAIL" in line:
                print(f"    {last_case}: {line.strip()}")
            if line and not line.startswith(" ") and line.strip().endswith(":"):
                last_case = line.strip().rstrip(":")
        time.sleep(interval)

    if elapsed >= max_seconds:
        print(f"[KK] 超时: 超过 {cfg.get('kk_max_wait_hours')} 小时仍未结束")
        return "TIMEOUT", None

    time.sleep(5)
    local_dir, report, report_raw = fetch_kk_report(ssh, cfg)
    result = parse_kk_result(report, report_raw)
    if result == "UNKNOWN" and not report_raw.strip():
        result = "FAIL"
    print(f"[KK] 测试结束, 结果: {result}")
    
    # 生成HTML报告
    if local_dir and report:
        try:
            generate_kk_html_report(local_dir, report)
        except Exception as e:
            print(f"[KK] 生成HTML报告失败: {e}")
    
    return result, local_dir


def generate_kk_html_report(local_dir, report, output_path=None):
    """生成KK测试HTML报告"""
    if report is None:
        print("[KK] 报告生成跳过: 无有效测试报告数据")
        return None
    
    # 设置输出路径
    if output_path is None:
        output_path = local_dir / "KKtest_report.html"
    
    # 统计信息
    test_cases = []
    passed = 0
    failed = 0
    errors = 0
    skipped = 0
    
    # 按测试步骤顺序处理（排除FinalResult和SystemInfo）
    for case_name, case_data in report.items():
        if case_name in ("FinalResult", "SystemInfo"):
            continue
        
        if not isinstance(case_data, dict):
            continue
        
        result = case_data.get("Result", "UNKNOWN")
        start_time = case_data.get("StartTime", "")
        end_time = case_data.get("EndTime", "")
        error_messages = case_data.get("ErrorMessage", [])
        
        # 计算耗时
        duration = 0
        if start_time and end_time:
            try:
                from datetime import datetime
                fmt = "%Y-%m-%d %H:%M:%S"
                start_dt = datetime.strptime(start_time, fmt)
                end_dt = datetime.strptime(end_time, fmt)
                duration = (end_dt - start_dt).total_seconds()
            except:
                pass
        
        # 读取对应日志文件的关键信息
        log_file = local_dir / "kklog" / f"{case_name}.log"
        log_summary = ""
        if log_file.exists():
            try:
                with open(log_file, 'r', encoding='utf-8', errors='ignore') as f:
                    lines = f.readlines()
                    # 提取最后20行作为摘要
                    if len(lines) > 20:
                        log_summary = "".join(lines[-20:])
                    else:
                        log_summary = "".join(lines)
            except:
                log_summary = f"无法读取日志文件: {log_file}"
        
        # 统计结果
        if result == "PASS":
            passed += 1
        elif result == "FAIL":
            failed += 1
        elif result == "ERROR":
            errors += 1
        elif result == "SKIP":
            skipped += 1
        
        test_cases.append({
            "name": case_name,
            "result": result,
            "start_time": start_time,
            "end_time": end_time,
            "duration": duration,
            "error_messages": error_messages,
            "log_summary": log_summary
        })
    
    # 处理FinalResult
    final_result = report.get("FinalResult", {})
    final_status = final_result.get("Result", "UNKNOWN")
    final_error = final_result.get("ErrorMessage", [])
    final_start = final_result.get("StartTime", "")
    final_end = final_result.get("EndTime", "")
    
    # 计算总耗时
    total_duration = 0
    if final_start and final_end:
        try:
            from datetime import datetime
            fmt = "%Y-%m-%d %H:%M:%S"
            start_dt = datetime.strptime(final_start, fmt)
            end_dt = datetime.strptime(final_end, fmt)
            total_duration = (end_dt - start_dt).total_seconds()
        except:
            pass
    
    # 计算通过率
    total = passed + failed + errors + skipped
    pass_rate = (passed / total * 100) if total > 0 else 0
    
    # 确定总体结果
    if final_status == "FAIL" or failed > 0:
        overall_result = "FAIL"
        result_color = "#e02f2f"
    else:
        overall_result = "PASS"
        result_color = "#1a9c53"
    
    # 生成测试用例表格行
    case_rows = ""
    for idx, case in enumerate(test_cases, 1):
        if case["result"] == "PASS":
            row_class = "s-pass"
            status_color = "#2ee66e"
            status_icon = "PASS"
        elif case["result"] == "FAIL":
            row_class = "s-fail"
            status_color = "#ff5f57"
            status_icon = "FAIL"
        elif case["result"] == "ERROR":
            row_class = "s-err"
            status_color = "#ffb648"
            status_icon = "ERROR"
        elif case["result"] == "SKIP":
            row_class = "s-skip"
            status_color = "#9aa3b2"
            status_icon = "SKIP"
        else:
            row_class = "s-unk"
            status_color = "#888888"
            status_icon = "?"
        
        error_msg = "; ".join(case["error_messages"]) if case["error_messages"] else "-"
        duration_display = f"{case['duration']:.1f}s" if case["duration"] > 0 else "-"
        
        case_rows += f"""
        <tr class="{row_class}">
            <td>{idx}</td>
            <td>{case["name"]}</td>
            <td class="st" style="color:{status_color};">[{status_icon}]</td>
            <td>{case["start_time"]}</td>
            <td>{case["end_time"]}</td>
            <td class="cost">{duration_display}</td>
            <td>{error_msg}</td>
        </tr>"""
    
    # 生成日志摘要部分
    log_sections = ""
    for case in test_cases:
        if case["log_summary"]:
            log_sections += f"""
            <div class="log-section">
                <h3>{case["name"]} 日志摘要</h3>
                <pre class="log-content">{case["log_summary"]}</pre>
            </div>"""
    
    # 生成最终错误信息
    final_error_html = ""
    if final_error:
        final_error_html = f"""
        <div class="final-error">
            <h3>最终错误信息</h3>
            <p>{'; '.join(final_error)}</p>
        </div>"""
    
    # 生成HTML
    html = f"""<!DOCTYPE html>
<html lang="zh">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Kingkong 测试报告 - {overall_result}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{
            font-family: 'Consolas', 'Microsoft YaHei', 'Segoe UI', monospace;
            background: #0d1b2a;
            color: #d8e2ec;
            padding: 24px;
        }}
        .wrap {{
            max-width: 1280px;
            margin: 0 auto;
            border: 1px solid #1e3a5f;
            background: #10233a;
        }}
        .head {{
            background: #0a1626;
            border-bottom: 2px solid #1e6fff;
            padding: 18px 26px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px;
            position: relative;
        }}
        .brand {{
            display: flex;
            align-items: baseline;
            gap: 10px;
        }}
        .brand .main {{
            font-family: 'Arial Black', 'Segoe UI', 'Microsoft YaHei', sans-serif;
            font-size: 2.1rem;
            font-weight: 900;
            letter-spacing: 6px;
            color: #ffffff;
            text-transform: uppercase;
            line-height: 1;
            text-shadow: 0 2px 0 #00000055, 0 0 24px #1e6fff33;
        }}
        .brand .model {{
            font-family: 'Arial Black', 'Segoe UI', sans-serif;
            font-size: 2.1rem;
            font-weight: 900;
            letter-spacing: 6px;
            color: #1e6fff;
            text-transform: uppercase;
            line-height: 1;
            text-shadow: 0 2px 0 #00000055, 0 0 26px #1e6fff88;
        }}
        .brand .sub {{
            font-size: .72rem;
            color: #54739c;
            letter-spacing: 3px;
            border: 1px solid #1e3a5f;
            padding: 4px 10px;
            background: #0d1e33;
        }}
        .meta {{
            font-size: .8rem;
            color: #7d9bc4;
            text-align: right;
            line-height: 1.7;
        }}
        .over {{
            padding: 20px 26px 8px;
            border-left: 8px solid #e02f2f;
            background: #0d1e33;
        }}
        .over.pass {{ border-left-color: #1a9c53; }}
        .over .big {{
            font-size: 3rem;
            font-weight: 900;
            color: #e02f2f;
            letter-spacing: 8px;
            font-family: 'Arial Black', 'Consolas', sans-serif;
        }}
        .over.pass .big {{ color: #1a9c53; }}
        .over .desc {{
            color: #7d9bc4;
            font-size: .86rem;
            margin-top: 8px;
            letter-spacing: 1px;
        }}
        .over .desc b {{ color: #8fc0ff; }}
        .secbar {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
            gap: 1px;
            background: #1e3a5f;
            margin: 16px 26px;
            border: 1px solid #1e3a5f;
        }}
        .sec {{
            background: #0d1e33;
            padding: 16px 8px;
            text-align: center;
            border-left: 4px solid transparent;
        }}
        .sec .n {{ font-size: 2rem; font-weight: 800; color: #8fc0ff; }}
        .sec .l {{ font-size: .72rem; color: #7d9bc4; letter-spacing: 2px; margin-top: 4px; }}
        .sec.total {{ border-left-color: #1e6fff; }} .sec.total .n {{ color: #1e6fff; }}
        .sec.pass {{ border-left-color: #1a9c53; }} .sec.pass .n {{ color: #2ee66e; }}
        .sec.fail {{ border-left-color: #e02f2f; }} .sec.fail .n {{ color: #ff5f57; }}
        .sec.err {{ border-left-color: #ef8a00; }} .sec.err .n {{ color: #ffb648; }}
        .sec.skip {{ border-left-color: #9aa3b2; }} .sec.skip .n {{ color: #9aa3b2; }}
        .sec.rate {{ border-left-color: #e02f2f; }} .sec.rate .n {{ color: #ff5f57; }}
        .info {{
            margin: 0 26px 16px;
            border: 1px solid #1e3a5f;
            background: #0d1e33;
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
        }}
        .info-item {{
            padding: 10px 14px;
            border-right: 1px solid #1e3a5f;
            font-size: .88rem;
            line-height: 1.6;
        }}
        .info-item b {{
            color: #1e6fff;
            font-size: .7rem;
            letter-spacing: 2px;
        }}
        .band {{
            margin: 0 26px;
            height: 14px;
            border: 1px solid #1e3a5f;
            background: #0a1626;
            padding: 2px;
        }}
        .fill {{
            height: 100%;
            background: linear-gradient(90deg, #1a9c53 0%, #1a9c53 var(--pass, 50%), #e02f2f var(--pass, 50%), #e02f2f 100%);
        }}
        .th {{
            background: #1e6fff;
            color: #ffffff;
            padding: 12px 26px;
            font-weight: 700;
            letter-spacing: 4px;
            margin: 22px 0 0;
            font-family: 'Arial Black', 'Segoe UI', sans-serif;
            font-size: .95rem;
        }}
        table {{ width: 100%; border-collapse: collapse; font-size: .86rem; }}
        th {{
            background: #1e3a5f;
            color: #8fc0ff;
            text-align: left;
            padding: 9px 14px;
            border-bottom: 2px solid #1e6fff;
            letter-spacing: 1px;
        }}
        td {{
            padding: 8px 14px;
            border-bottom: 1px solid #1a3152;
            vertical-align: top;
            word-break: break-word;
        }}
        td.st {{ font-weight: 700; white-space: nowrap; }}
        td.cost {{ color: #7d9bc4; white-space: nowrap; }}
        tbody tr.s-pass {{ background: #0e2a1f; }}
        tbody tr.s-fail {{ background: #2a1418; }}
        tbody tr.s-err {{ background: #2a2010; }}
        tbody tr.s-skip {{ background: #1b2230; color: #9aa3b2; }}
        tbody tr:hover {{ outline: 1px solid #1e6fff; background: #16304fa8; }}
        .ft {{
            background: #0a1626;
            border-top: 1px solid #1e3a5f;
            text-align: center;
            color: #54739c;
            font-size: .78rem;
            padding: 14px;
            letter-spacing: 1px;
        }}
        .log-section {{
            margin: 16px 26px;
            border: 1px solid #1e3a5f;
            background: #0d1e33;
        }}
        .log-section h3 {{
            background: #1e6fff;
            color: #ffffff;
            padding: 8px 14px;
            font-size: .85rem;
            letter-spacing: 1px;
        }}
        .log-content {{
            padding: 12px;
            font-size: .78rem;
            line-height: 1.5;
            color: #8fc0ff;
            white-space: pre-wrap;
            word-break: break-word;
            max-height: 200px;
            overflow-y: auto;
            background: #0a1626;
            margin: 8px;
        }}
        .final-error {{
            margin: 16px 26px;
            border: 1px solid #e02f2f;
            background: #2a1418;
            padding: 12px;
        }}
        .final-error h3 {{
            color: #ff5f57;
            margin-bottom: 8px;
            font-size: .85rem;
        }}
        .final-error p {{
            color: #ffb648;
            font-size: .8rem;
        }}
        @media print {{
            body {{ background: #fff; }}
            .wrap {{ border: 1px solid #999; }}
            tr.s-pass {{ background: #eafff2 !important; }}
            tr.s-fail {{ background: #ffeaea !important; }}
        }}
    </style>
</head>
<body>
    <div class="wrap">
        <div class="head">
            <div class="brand">
                <span class="main">KINGKONG</span><span class="model">TEST REPORT</span>
                <span class="sub">OFFLINE TEST REPORT</span>
            </div>
            <div class="meta">
                版本: kingkong_3.6.34-48<br>
                生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
            </div>
        </div>

        <div class="over {'pass' if overall_result == 'PASS' else 'fail'}">
            <div class="big">{overall_result}</div>
            <div class="desc">
                PASS <b>{passed}</b> ｜ FAIL <b>{failed}</b> ｜ ERROR <b>{errors}</b> ｜ SKIP <b>{skipped}</b> ｜
                TOTAL <b>{total}</b> ｜ 通过率 <b>{pass_rate:.1f}%</b>
            </div>
        </div>

        <div class="secbar">
            <div class="sec total"><div class="n">{total}</div><div class="l">TOTAL</div></div>
            <div class="sec pass"><div class="n">{passed}</div><div class="l">PASS</div></div>
            <div class="sec fail"><div class="n">{failed}</div><div class="l">FAIL</div></div>
            <div class="sec err"><div class="n">{errors}</div><div class="l">ERROR</div></div>
            <div class="sec skip"><div class="n">{skipped}</div><div class="l">SKIP</div></div>
            <div class="sec rate"><div class="n">{pass_rate:.1f}%</div><div class="l">RATE</div></div>
        </div>

        <div class="info">
            <div class="info-item"><b>测试开始时间</b><br>{final_start}</div>
            <div class="info-item"><b>测试结束时间</b><br>{final_end}</div>
            <div class="info-item"><b>总耗时</b><br>{total_duration:.1f}s</div>
            <div class="info-item"><b>最终结果</b><br>{final_status}</div>
        </div>

        <div class="band"><div class="fill" style="--pass:{pass_rate:.1f}%"></div></div>

        <div class="th">TEST CASE DETAILS</div>
        <table>
            <thead>
                <tr>
                    <th>序号</th>
                    <th>测试项目</th>
                    <th>结果</th>
                    <th>开始时间</th>
                    <th>结束时间</th>
                    <th>耗时</th>
                    <th>错误信息</th>
                </tr>
            </thead>
            <tbody>
                {case_rows}
            </tbody>
        </table>

        {final_error_html}

        <div class="th">LOG SUMMARIES</div>
        {log_sections}

        <div class="ft">
            Kingkong 离线测试平台 &copy; {datetime.now().year} ｜ Ramaxel Test Development Team
        </div>
    </div>
</body>
</html>"""
    
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html)
    
    print(f"[KK] HTML报告已生成: {output_path}")
    return output_path


def ensure_kk_deployed(ssh, cfg):
    """检查 DUT 上 kingkong 包是否存在/非空,返回 ok / missing / empty"""
    remote_dir = cfg['kk_remote_dir']
    r = ssh.run(f"ls -ld {remote_dir} 2>&1; ls -A {remote_dir} 2>/dev/null | wc -l", timeout=30)
    out = r.stdout or ""
    if "No such file" in out:
        return "missing"
    lines = out.strip().splitlines()
    if len(lines) >= 2 and lines[-1].strip() == "0":
        return "empty"
    return "ok"


def run_kk():
    """执行 Kingkong 测试(SSH 到 DUT),返回退出码"""
    cfg = load_kk_config()
    version = cfg.get('kk_version', 'moc20')
    version_label = "MOC 1.5 (3.6.34-48)" if version == "moc15" else "MOC 2.0 (3.6.34-48)"

    # SN 扫码绑定(formal 模式; both 模式复用 FCT 已绑定 SN)
    ok, _sess = ensure_sn_bound("kk", version)
    if not ok:
        return 1

    print("=" * 60)
    print(f"开始执行 Kingkong 测试 — {version_label}")
    print(f"  DUT 包路径: {cfg['kk_remote_dir']}")
    print("=" * 60)

    if KK_CMD_OVERRIDE:
        print(f"[KK] 使用 --kk-cmd 覆盖启动命令: {KK_CMD_OVERRIDE}")
        cfg['kk_start_cmd'] = KK_CMD_OVERRIDE
    if not cfg['kk_host']:
        print("[KK] 错误: 未配置 kk_host,请在 config/kk_test.yaml 或 dev.yaml 中配置")
        return 1

    ssh = connect_dut(cfg)
    try:
        ssh.connect()
        if KK_RESUME:
            # 续跑：完全不碰部署与启动，只接管已有进程
            print("[KK] --kk-resume：跳过部署与启动，接管 DUT 上已有的 KK")
            alive = is_kk_alive(ssh)
            print(f"[KK] DUT 上 kk.py 进程：{'运行中，继续等待' if alive else '未检测到，直接拉取已有结果'}")
        else:
            status = ensure_kk_deployed(ssh, cfg)
            if status != "ok":
                print(f"[KK] 检测到 DUT 上 {cfg['kk_remote_dir']} 不存在" if status == "missing" else f"[KK] 检测到 DUT 上 {cfg['kk_remote_dir']} 为空目录")
                auto = cfg.get('kk_auto_deploy', True)
                local_dir = cfg.get('kk_local_dir') or ""
                if auto and local_dir and os.path.isdir(local_dir):
                    print("[KK] 自动部署本地包到 DUT...")
                    ok, info = deploy_kk(ssh, cfg)
                    if not ok:
                        print(f"[KK] 自动部署失败: {info}")
                        return 1
                    print(f"[KK] {info}")
                else:
                    print("[KK] 未配置自动部署(或本地包目录不存在), 请先执行: python run_test.py --mode deploy")
                    print(f"[KK] 或将 kingkong 包手动放到 DUT 的 {cfg['kk_remote_dir']}")
                    return 1
            ok, out = start_kk(ssh, cfg)
            if not ok:
                print(f"[KK] 启动失败, 输出:\n{out}")
                return 1
            print("[KK] 启动成功, 开始轮询...")
        kk_start = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        result, local_dir = wait_kk_finish(ssh, cfg)
        kk_end = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if local_dir:
            print(f"[KK] 报告与日志已保存到: {local_dir}")
        SESSION.update({
            "kk_result": result,
            "kk_log_dir": str(local_dir or ""),
            "kk_start": kk_start,
            "kk_end": kk_end,
            "test_started": True,
        })
        if SESSION.get("sn"):
            from tool.sn_binder import update_binding_result
            update_binding_result(SESSION["sn"], "kk", result,
                                  log_dir=str(local_dir or ""), start=kk_start, end=kk_end)
        return 0 if result == "PASS" else 1
    except Exception as e:
        import traceback
        print(f"[KK] 执行异常: {e}\n{traceback.format_exc()}")
        return 1
    finally:
        # KK 未实际完成(启动失败/异常等)时释放绑定, 该 SN 可重新扫码
        if SESSION.get("sn") and not SESSION.get("kk_result"):
            try:
                from tool.sn_binder import release_binding
                release_binding(SESSION["sn"], "KK 测试未完成")
            except Exception:
                pass
        try:
            ssh.close()
        except Exception:
            pass


def ask_yes_no(prompt):
    while True:
        ans = input(prompt).strip().lower()
        if ans in ("y", "yes", "是", "1"):
            return True
        if ans in ("n", "no", "否", "0"):
            return False
        print("请输入 y / n")


def deploy_kk(ssh, cfg):
    """将本地 kingkong 包打包上传到 DUT 并解压,返回 (成功, 信息)"""
    local_dir = cfg.get('kk_local_dir') or ""
    if not local_dir or not os.path.isdir(local_dir):
        return False, f"本地包目录不存在或未配置: {local_dir}"
    remote_dir = cfg['kk_remote_dir']
    remote_tar = f"{remote_dir}.tar.gz"

    print(f"[部署] 本地打包: {local_dir}")
    tar_path = BASE_DIR / "logs" / "kk_pkg.tar.gz"
    import tarfile
    start = time.time()
    with tarfile.open(tar_path, "w:gz") as tar:
        tar.add(local_dir, arcname=os.path.basename(local_dir))
    size_mb = os.path.getsize(tar_path) / 1024 / 1024
    print(f"[部署] 打包完成: {size_mb:.1f} MB, 耗时 {time.time() - start:.0f}s")

    print(f"[部署] 上传到 DUT: {remote_tar}")
    ssh.run(f"mkdir -p /home/kk", timeout=30)
    import paramiko

    sftp = ssh.client.open_sftp()
    try:
        put_start = time.time()
        sftp.put(str(tar_path), remote_tar)
        print(f"[部署] 上传完成: {size_mb:.1f} MB, 耗时 {time.time() - put_start:.0f}s")
    finally:
        sftp.close()

    print(f"[部署] 远程解压到: {remote_dir}")
    # 先解压到临时目录,再改名为配置的 remote_dir,避免本地包目录名与 remote_dir 不一致导致启动路径错误
    tmp_dir = "/home/kk/.kk_deploy_tmp"
    r = ssh.run(
        f"rm -rf {remote_dir} {tmp_dir} && mkdir -p {tmp_dir} && "
        f"tar -xzf {remote_tar} -C {tmp_dir} && "
        f'src=$(ls -d {tmp_dir}/* | head -1) && mv "$src" {remote_dir} && '
        f"rm -rf {tmp_dir} && chmod -R +x {remote_dir} && ls -ld {remote_dir}",
        timeout=600
    )
    if r.returncode != 0:
        return False, f"解压失败:\n{r.stdout}\n{r.stderr}"
    return True, f"部署完成: {remote_dir} (已 chmod -R +x 添加全部执行权限)"


def run_deploy():
    """部署 kingkong 包到 DUT"""
    print("=" * 60)
    print("部署 Kingkong 包到 DUT")
    print("=" * 60)
    cfg = load_kk_config()
    if not cfg['kk_host']:
        print("[部署] 错误: 未配置 kk_host")
        return 1
    ssh = connect_dut(cfg)
    try:
        ssh.connect()
        ok, info = deploy_kk(ssh, cfg)
        print(f"[部署] {info}")
        return 0 if ok else 1
    except Exception as e:
        print(f"[部署] 异常: {e}")
        return 1
    finally:
        try:
            ssh.close()
        except Exception:
            pass


def run_fix_perms():
    """修复 DUT 上 kingkong 包全部脚本执行权限(不重新部署)"""
    print("=" * 60)
    print("修复 DUT 上 kingkong 脚本执行权限")
    print("=" * 60)
    cfg = load_kk_config()
    if not cfg['kk_host']:
        print("[修复] 错误: 未配置 kk_host")
        return 1
    ssh = connect_dut(cfg)
    try:
        ssh.connect()
        remote_dir = cfg['kk_remote_dir']
        r = ssh.run(f"chmod -R +x {remote_dir} && find {remote_dir} -name '*.sh' -o -name '*.pyc' | xargs -r chmod +x; echo PERM_FIX_DONE", timeout=300)
        print(f"[修复] {r.stdout}")
        if "PERM_FIX_DONE" not in (r.stdout or ""):
            return 1
        print(f"[修复] 完成: {remote_dir} 下所有文件已添加执行权限")
        return 0
    except Exception as e:
        import traceback
        print(f"[修复] 异常: {e}\n{traceback.format_exc()}")
        return 1
    finally:
        try:
            ssh.close()
        except Exception:
            pass


def show_menu():
    print()
    print("=" * 60)
    print("  Kingkong / Kunlun 测试启动器")
    print("=" * 60)
    print("  1) FCT 测试 — MOC V1.5 (J43)")
    print("  2) FCT 测试 — MOC V2.0 (J44)")
    print("  3) FCT 测试 — 自定义 suite")
    print("  4) Kingkong 测试 — MOC  2.0 ")
    print("  4a) Kingkong 测试 — MOC 1.5")
    print("  5) 先 FCT(V1.5), 完成后询问是否跑 Kingkong")
    print("  6) 部署 Kingkong 包到 DUT")
    print("  7) 修复 DUT 上 Kingkong 脚本执行权限")
    print("  8) FCT 环境检查 — MOC V2.0")
    print("  8a) FCT 环境检查 — MOC V1.5")
    print("  9) FCT 环境检查 + 自动安装 — MOC V2.0")
    print("  9a) FCT 环境检查 + 自动安装 — MOC V1.5")
    print("  0) 退出")
    print("=" * 60)
    print("  提示: 命令行可用 --auto-install 开启自动安装")
    print("=" * 60)


def select_suite_interactive():
    """交互式选择 suite, 返回 suite name 或 None(默认)"""
    print()
    print("  选择测试套件:")
    print("  ─────────────")
    # 扫描 config/suites/ 下所有 yaml
    suites = []
    if SUITE_DIR.exists():
        for f in sorted(SUITE_DIR.glob("*.yaml")):
            import yaml as _yaml
            with open(f, 'r', encoding='utf-8') as _fh:
                sc = _yaml.safe_load(_fh) or {}
            suites.append({
                "file": f.stem,
                "name": sc.get("name", f.stem),
                "desc": sc.get("description", ""),
            })
    for i, s in enumerate(suites, 1):
        print(f"    {i}) {s['name']} ({s['file']}) — {s['desc']}")
    print(f"    0) 默认(使用 test_plan.yaml)")
    print()
    choice = input("  请选择 suite: ").strip()
    try:
        idx = int(choice)
        if 1 <= idx <= len(suites):
            return suites[idx - 1]["file"]
    except ValueError:
        if choice and any(s["file"] == choice for s in suites):
            return choice
    return None


def main():
    mode = None
    suite = SUITE_ARG  # --suite 参数优先

    if "--mode" in sys.argv:
        idx = sys.argv.index("--mode")
        if idx + 1 < len(sys.argv):
            mode = sys.argv[idx + 1]

    if mode is None:
        show_menu()
        choice = input("请选择: ").strip()
        mode_map = {
            "1": "fct_v15", "2": "fct_v20", "3": "fct_custom",
            "4": "kk", "4a": "kk_moc15",
            "5": "both", "6": "deploy", "7": "permfix",
            "8": "env_v20", "8a": "env_v15",
            "9": "env_install_v20", "9a": "env_install_v15",
            "0": "exit",
        }
        mode = mode_map.get(choice)
        if mode is None:
            print("无效选择")
            sys.exit(0)

    if mode == "exit":
        sys.exit(0)
    if mode == "deploy":
        sys.exit(run_deploy())
    if mode == "permfix":
        sys.exit(run_fix_perms())
    if mode == "env_v20":
        sys.exit(run_env_check(suite="v2.0"))
    if mode == "env_v15":
        sys.exit(run_env_check(suite="v1.5"))
    if mode == "env_install_v20":
        sys.exit(run_env_check(suite="v2.0", auto_install=True))
    if mode == "env_install_v15":
        sys.exit(run_env_check(suite="v1.5", auto_install=True))

    # 处理 FCT 子模式
    if mode == "fct_v15":
        suite = suite or "v1.5"
        mode = "fct"
    elif mode == "fct_v20":
        suite = suite or "v2.0"
        mode = "fct"
    elif mode == "fct_custom":
        suite = select_suite_interactive()
        mode = "fct"

    # 处理 KK MOC 1.5 模式: 强制设置 kk_version
    if mode == "kk_moc15":
        global KK_VERSION_ARG
        KK_VERSION_ARG = "moc15"
        mode = "kk"

    overall = 0
    if mode in ("fct", "both"):
        SESSION["mode"] = mode
        fct_rc = run_fct(suite=suite, auto_install=AUTO_INSTALL)
        if mode == "both" and ask_yes_no("\nFCT 测试已完成, 是否继续执行 Kingkong 测试? (y/n): "):
            kk_rc = run_kk()
            overall = fct_rc if fct_rc != 0 else kk_rc
        else:
            overall = fct_rc
            # both 模式未执行 KK: 按 FCT 结果补充最终结果
            if mode == "both" and SESSION.get("sn") and SESSION.get("fct_result"):
                from tool.sn_binder import finalize_binding
                finalize_binding(SESSION["sn"])
    elif mode == "kk":
        SESSION["mode"] = "kk"
        overall = run_kk()

    # 生成物料记录(debug 模式也生成; 仅当本次有测试实际执行)
    if SESSION.get("test_started"):
        try:
            from tool.material_gen import generate_material
            mat = generate_material(SESSION)
            if mat:
                print(f"[物料] 记录已生成: {mat[0]}")
        except Exception as e:
            print(f"[物料] 记录生成失败: {e}")

    print()
    print("=" * 60)
    print(f"全部测试结束, 最终结果: {'通过' if overall == 0 else '存在失败'}")
    print("=" * 60)
    sys.exit(overall)


if __name__ == "__main__":
    main()
