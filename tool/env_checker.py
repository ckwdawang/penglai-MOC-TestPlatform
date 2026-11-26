import os
import sys
import hashlib
import time
import socket
import subprocess
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

RPM_CACHE_DIR = BASE_DIR / "tools_rpms" / "cache"
RPM_TARBALL = BASE_DIR / "tools_rpms" / "fct-env.tar.gz"
RPM_INSTALL_SCRIPT = BASE_DIR / "tools_rpms" / "install_fct_env.sh"


@dataclass
class CheckResult:
    name: str
    status: str          # "pass" / "fail" / "warn" / "skip"
    detail: str = ""
    blocking: bool = True
    section: str = ""    # LOCAL / CONN / BMC / OS / FILE / NET


class EnvChecker:
    """FCT 环境检查器 — 检测控制机、DUT 连接、工具/文件是否就绪"""

    # MOC 2.0 OS 端必须工具
    MOC20_OS_TOOLS = [
        ("ipmitool",   "ipmitool",      "BMC/FRU/SEL/SDR 操作"),
        ("dmidecode",  "dmidecode",     "CPU/内存规格 (15-5/15-6)"),
        ("lspci",      "lspci",         "PCIe 设备扫描 (16-1)"),
        ("lsscsi",     "lsscsi",        "ATA 设备枚举 (7-1/9-1/13-5/21-1)"),
        ("smartctl",   "smartctl",      "SSD SMART 属性 (7-1/9-1/13-5/21-1)"),
        ("fio",        "fio",           "USB3.0 性能测试 (18-1)"),
        ("iperf3",     "iperf3",        "网络带宽测试 (17-2)"),
        ("lsusb",      "lsusb",         "USB 设备枚举 (10-1)"),
        ("i2cdetect",  "/usr/sbin/i2cdetect", "I2C 总线扫描 (4-1)"),
        ("ifconfig",   "/usr/sbin/ifconfig",  "网卡 MAC 验证 (4-3)"),
        ("dmesg",      "dmesg",         "内核日志 (19-1/19-5)"),
    ]

    # MOC 1.5 OS 端必须工具（子集）
    MOC15_OS_TOOLS = [
        ("ipmitool",   "ipmitool",      "BMC/FRU/SEL/SDR 操作"),
        ("lspci",      "lspci",         "PCIe 设备扫描 (9/10/11/12)"),
        ("iperf3",     "iperf3",        "网络带宽测试 (14/15)"),
        ("dmesg",      "dmesg",         "内核日志 (18)"),
        ("i2cdetect",  "/usr/sbin/i2cdetect", "FPGA i2c 总线识别 (FPGA_IMAGE_CHECK)"),
        ("i2cset",     "/usr/sbin/i2cset",    "FPGA 寄存器写入 (FPGA_IMAGE_CHECK)"),
        ("i2cget",     "/usr/sbin/i2cget",    "FPGA 镜像版本读取 (FPGA_IMAGE_CHECK)"),
    ]

    # MOC 2.0 BMC 端工具
    MOC20_BMC_TOOLS = [
        ("ipmitool",  "ipmitool",  "BMC IPMI 操作"),
        ("i2cdetect",  "/usr/sbin/i2cdetect", "I2C 总线扫描 (4-1)"),
        ("dmesg",      "dmesg",     "BMC 内核日志 (19-1)"),
    ]

    # 可选文件（不阻断测试）
    MOC20_OPTIONAL_FILES = [
        ("eeupdate64e",    "/usr/bin/eeupdate64e",           "NIC MAC 更新 (4-2)"),
        ("moc_i2c_st.sh",  None,                             "FPGA Chip ID (15-8)"),
        ("issdcm",         "issdcm",                         "SSD FW 刷写 (9-1)"),
    ]

    MOC15_OPTIONAL_FILES = [
        ("eeupdate64e",    "/usr/bin/eeupdate64e",           "NIC MAC 更新 (2)"),
        ("isc_ipmitool",   "/home/tool/isc_ipmitool",        "FPGA 镜像检查 Heci 工具 (缺失时用例回退 ipmitool)"),
    ]

    def __init__(self, env_config: dict, suite: str = "v2.0", auto_install: bool = False):
        self.env = env_config
        self.suite = suite
        self.auto_install = auto_install
        self.results: List[CheckResult] = []
        self._ssh_os = None
        self._ssh_bmc = None

    def run_all(self) -> List[CheckResult]:
        self.results = []
        self._check_local()
        self._check_connections()
        if self.suite == "v2.0":
            self._check_bmc_tools()
        self._check_os_tools()
        self._check_ipmi_device()
        if self.suite == "v1.5":
            self._check_fpga_i2c()
        self._check_os_files()
        self._check_network()

        # 自动安装缺失工具（仅工具缺失触发；ipmi0/FPGA i2c 等非工具检查失败不触发，
        # 避免为离线 RPM 解决不了的问题执行安装动作、误动 DUT 已有工具）
        if self.auto_install:
            tool_names = getattr(self, "_os_tool_names", set())
            missing = [r for r in self.results if r.status == "fail" and r.blocking
                       and r.section == "OS" and r.name in tool_names]
            if missing:
                print(f"\n[ENV] 检测到 {len(missing)} 个缺失工具，尝试自动安装...")
                install_ok = self._try_auto_install(missing)
                if install_ok:
                    # 重新检查 OS 段全部检查项（工具/IPMI/FPGA i2c），避免安装后结果丢失
                    self.results = [r for r in self.results if r.section != "OS"]
                    self._check_os_tools()
                    self._check_ipmi_device()
                    if self.suite == "v1.5":
                        self._check_fpga_i2c()

        self._cleanup_ssh()
        return self.results

    def has_blocking_errors(self) -> bool:
        return any(r.status == "fail" and r.blocking for r in self.results)

    def print_report(self):
        sections = {}
        for r in self.results:
            sections.setdefault(r.section, []).append(r)

        section_titles = {
            "LOCAL": "Control Machine",
            "CONN":  "Connections",
            "BMC":   f"BMC Tools (via BMC SSH{'  — N/A for MOC 1.5' if self.suite != 'v2.0' else ''})",
            "OS":    "OS Tools (via OS SSH)",
            "FILE":  "Files on DUT",
            "NET":   "Network",
        }

        suite_label = "MOC 2.0" if self.suite == "v2.0" else "MOC 1.5"
        print()
        print("=" * 60)
        print(f"  FCT Environment Check — {suite_label}")
        print("=" * 60)

        for sec_key in ["LOCAL", "CONN", "BMC", "OS", "FILE", "NET"]:
            items = sections.get(sec_key, [])
            if not items:
                continue
            print(f"\n  [{sec_key}] {section_titles.get(sec_key, sec_key)}")
            for r in items:
                icon = {"pass": "PASS", "fail": "FAIL", "warn": "WARN", "skip": "SKIP"}.get(r.status, "???")
                tag = "" if r.blocking else " (non-blocking)"
                print(f"    {r.name:<28s} {icon:<6s} {r.detail}{tag}")

        total = len(self.results)
        passed = sum(1 for r in self.results if r.status == "pass")
        failed = sum(1 for r in self.results if r.status == "fail")
        warned = sum(1 for r in self.results if r.status == "warn")
        skipped = sum(1 for r in self.results if r.status == "skip")
        blocking = [r for r in self.results if r.status == "fail" and r.blocking]

        print()
        print("=" * 60)
        print(f"  SUMMARY: {total} checks | {passed} passed | {failed} failed | {warned} warnings | {skipped} skipped")
        if blocking:
            print(f"  BLOCKING ERRORS: {len(blocking)}")
            for r in blocking:
                print(f"    - {r.name}: {r.detail}")
            print()
            print("  ENVIRONMENT NOT READY")
        else:
            print()
            print("  ENVIRONMENT READY FOR FCT TESTING")
        print("=" * 60)

    # ==================== 检查实现 ====================

    def _check_local(self):
        """控制机端检查"""
        # Python 版本
        ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        if sys.version_info >= (3, 9):
            self._add("LOCAL", "Python", "pass", f"{ver}", True)
        else:
            self._add("LOCAL", "Python", "fail", f"{ver} (need >= 3.9)", True)

        # Python 包
        for pkg, label, blocking in [
            ("paramiko",      "paramiko",      True),
            ("yaml",          "pyyaml",        True),
            ("flask",         "flask",         False),
            ("flask_socketio","flask-socketio", False),
        ]:
            try:
                __import__(pkg)
                self._add("LOCAL", label, "pass", "installed", blocking)
            except ImportError:
                self._add("LOCAL", label, "fail" if blocking else "warn",
                          "NOT installed" + ("" if blocking else " (warn-only)"), blocking)

        # iperf3.exe
        iperf_path = r"D:\iperf3.20\iperf3.exe"
        if os.path.isfile(iperf_path):
            self._add("LOCAL", "iperf3.exe", "pass", iperf_path, True)
        else:
            self._add("LOCAL", "iperf3.exe", "fail", f"NOT found at {iperf_path}", True)

    def _check_connections(self):
        """DUT 连接检查"""
        from tool.ssh_runner import SSHRunner

        # OS SSH
        os_host = self.env.get("ssh_oshost", "")
        os_user = self.env.get("ssh_osuser", "root")
        os_pass = self.env.get("ssh_ospass", "")
        if os_host:
            try:
                ssh = SSHRunner(os_host, os_user, os_pass)
                ssh.connect()
                r = ssh.run("echo OK", timeout=10)
                if r.returncode == 0 and "OK" in r.stdout:
                    self._add("CONN", f"OS SSH ({os_host})", "pass", "connected", True)
                    self._ssh_os = ssh
                else:
                    self._add("CONN", f"OS SSH ({os_host})", "fail", "connected but echo failed", True)
            except Exception as e:
                self._add("CONN", f"OS SSH ({os_host})", "fail", str(e)[:80], True)
        else:
            self._add("CONN", "OS SSH", "fail", "ssh_oshost not configured", True)

        # BMC SSH（仅 MOC 2.0）
        if self.suite == "v2.0":
            bmc_host = self.env.get("ssh_host", "")
            bmc_user = self.env.get("ssh_user", "root")
            bmc_pass = self.env.get("ssh_pass", "")
            if bmc_host and bmc_host != os_host:
                try:
                    ssh = SSHRunner(bmc_host, bmc_user, bmc_pass)
                    ssh.connect()
                    r = ssh.run("echo OK", timeout=10)
                    if r.returncode == 0 and "OK" in r.stdout:
                        self._add("CONN", f"BMC SSH ({bmc_host})", "pass", "connected", True)
                        self._ssh_bmc = ssh
                    else:
                        self._add("CONN", f"BMC SSH ({bmc_host})", "fail", "connected but echo failed", True)
                except Exception as e:
                    self._add("CONN", f"BMC SSH ({bmc_host})", "fail", str(e)[:80], True)
            elif bmc_host == os_host:
                self._add("CONN", f"BMC SSH ({bmc_host})", "skip",
                          "BMC = OS (same host, use ipmitool on OS)", False)
            else:
                self._add("CONN", "BMC SSH", "fail", "ssh_host not configured", True)

        # PC ping
        pc_host = self.env.get("pc_host", "")
        if pc_host:
            try:
                ret = subprocess.run(
                    ["ping", "-n", "3", pc_host] if sys.platform == "win32" else ["ping", "-c", "3", pc_host],
                    capture_output=True, timeout=15
                )
                if ret.returncode == 0:
                    self._add("CONN", f"PC ping ({pc_host})", "pass", "reachable", False)
                else:
                    self._add("CONN", f"PC ping ({pc_host})", "warn", "unreachable (iperf3 17-2 may fail)", False)
            except Exception as e:
                self._add("CONN", f"PC ping ({pc_host})", "warn", str(e)[:60], False)

    def _check_bmc_tools(self):
        """BMC 端工具检查（仅 MOC 2.0）"""
        if not self._ssh_bmc:
            self._add("BMC", "BMC SSH", "skip", "no BMC connection", False)
            return

        for label, cmd, desc in self.MOC20_BMC_TOOLS:
            r = self._ssh_bmc.run(f"which {cmd} 2>/dev/null || echo NOT_FOUND", timeout=10)
            out = (r.stdout or "").strip()
            if r.returncode == 0 and "NOT_FOUND" not in out and out:
                self._add("BMC", label, "pass", f"{out}", True)
            else:
                self._add("BMC", label, "fail", f"NOT found — {desc}", True)

    def _check_os_tools(self):
        """OS 端工具检查"""
        self._os_tool_names = set()
        if not self._ssh_os:
            self._add("OS", "OS SSH", "skip", "no OS connection", False)
            return

        tools = self.MOC20_OS_TOOLS if self.suite == "v2.0" else self.MOC15_OS_TOOLS

        for label, cmd, desc in tools:
            self._os_tool_names.add(label)
            # 处理带路径的命令（如 /usr/sbin/i2cdetect）
            check_cmd = f"which {cmd} 2>/dev/null || test -x {cmd} && echo {cmd} || echo NOT_FOUND"
            r = self._ssh_os.run(check_cmd, timeout=10)
            out = (r.stdout or "").strip()
            if r.returncode == 0 and "NOT_FOUND" not in out and out:
                self._add("OS", label, "pass", desc, True)
            else:
                self._add("OS", label, "fail", f"NOT found — {desc}", True)

    def _check_ipmi_device(self):
        """OS 端 /dev/ipmi0 检查(ipmitool 本地接口依赖, 缺失则 11-1/13-2/13-3/14-1/
        14-3/15-7/15-9/19-7/19-8/20-2 等用例全部 FAIL); 缺失时自动 modprobe 并持久化"""
        if not self._ssh_os:
            return

        def _probe():
            r = self._ssh_os.run("test -e /dev/ipmi0 && echo DEV_OK || echo DEV_MISSING", timeout=10)
            return "DEV_OK" in (r.stdout or "")

        if not _probe():
            print("[ENV] /dev/ipmi0 缺失, 自动加载 ipmi 内核模块 ...")
            r = self._ssh_os.run("modprobe ipmi_si; modprobe ipmi_devintf", timeout=60)
            print(f"[ENV] modprobe: rc={r.returncode} {(r.stderr or '').strip()[:200]}")
            # 持久化: 重启后自动加载
            self._ssh_os.run(
                "printf 'ipmi_si\\nipmi_devintf\\n' > /etc/modules-load.d/ipmi.conf", timeout=10)

        has_dev = _probe()
        # 以 ipmitool 功能为准(MOC1.5 可能无 /dev/ipmi0 但 ipmitool 自适配可用)
        r = self._ssh_os.run("ipmitool mc info 2>&1 | head -1", timeout=30)
        out = (r.stdout or "").strip()
        ok = r.returncode == 0 and bool(out) and "Could not open" not in out \
            and "Error" not in out and "error" not in out
        if ok:
            src = "/dev/ipmi0" if has_dev else "无设备节点(ipmitool 自适应)"
            self._add("OS", "ipmi0 设备", "pass", f"{src} ({out[:40]})", True)
        else:
            self._add("OS", "ipmi0 设备", "fail",
                      f"ipmitool mc info 失败: {out[:80] or 'no output'}", True)

    def _check_fpga_i2c(self):
        """MOC 1.5 FPGA i2c 总线检查（动态识别 iSMT，兼容 7ffe133000）"""
        if not self._ssh_os:
            return
        from tool.i2c_utils import ensure_i2c_modules, detect_fpga_i2c_bus

        for error in ensure_i2c_modules(self._ssh_os):
            print(f"[ENV] {error}")
        bus, raw, detail = detect_fpga_i2c_bus(self._ssh_os)
        if bus is not None:
            self._add("OS", "FPGA i2c 总线", "pass", f"{detail} -> i2c-{bus}", True)
        else:
            print("[ENV] FPGA i2c 适配器列表:\n" + (raw or "<empty>"))
            self._add("OS", "FPGA i2c 总线", "fail",
                      f"{detail}；i2cdetect -l: {raw[:600] or '<empty>'}", True)

    def _check_os_files(self):
        """OS 端文件/脚本检查"""
        if not self._ssh_os:
            return

        optional = self.MOC20_OPTIONAL_FILES if self.suite == "v2.0" else self.MOC15_OPTIONAL_FILES

        for label, fixed_path, desc in optional:
            if fixed_path:
                r = self._ssh_os.run(f"test -e {fixed_path} && echo EXISTS || echo NOT_FOUND", timeout=10)
                if "EXISTS" in (r.stdout or ""):
                    self._add("FILE", label, "pass", fixed_path, False)
                else:
                    self._add("FILE", label, "warn", f"NOT found — {desc}", False)
            else:
                # 动态查找（如 moc_i2c_st.sh）
                if label == "moc_i2c_st.sh":
                    # 从 kk 包路径查找
                    kk_remote = self.env.get("kk_remote_dir", "/home/kk/kingkong_3.6.34-48")
                    r = self._ssh_os.run(
                        f"find {kk_remote}/tools -name 'moc_i2c_st.sh' 2>/dev/null | head -1",
                        timeout=15
                    )
                    found = (r.stdout or "").strip()
                    if found:
                        self._add("FILE", label, "pass", found, False)
                    else:
                        self._add("FILE", label, "warn", f"NOT found in {kk_remote}/tools — {desc}", False)
                elif label == "issdcm":
                    r = self._ssh_os.run("which issdcm 2>/dev/null || echo NOT_FOUND", timeout=10)
                    if "NOT_FOUND" not in (r.stdout or ""):
                        self._add("FILE", label, "pass", "installed", False)
                    else:
                        self._add("FILE", label, "warn", f"NOT installed — {desc}", False)

    def _check_network(self):
        """网络连通性检查: DUT → iperf3 服务端 (17-2 IPERF_TEST)"""
        if not self._ssh_os:
            return

        # 17-2 实际使用的服务端 IP; pc_host 为旧配置回退
        pc_ip = self.env.get("iperf_server_ip") or self.env.get("pc_host") or ""
        if not pc_ip:
            self._add("NET", "DUT→PC", "skip", "iperf_server_ip not configured", False)
            return

        def _probe_port():
            r = self._ssh_os.run(
                f"(echo >/dev/tcp/{pc_ip}/5201) 2>/dev/null && echo PORT_OPEN || echo PORT_CLOSED",
                timeout=10
            )
            if "PORT_OPEN" in (r.stdout or ""):
                return True
            r2 = self._ssh_os.run(f"nc -zw3 {pc_ip} 5201 2>/dev/null && echo OK || echo FAIL", timeout=10)
            return "OK" in (r2.stdout or "")

        # 服务端未运行且目标是本机 → 自动启动本地 iperf3 -s
        if not _probe_port() and self._is_local_ip(pc_ip):
            self._start_local_iperf3()
            time.sleep(2)

        if _probe_port():
            self._add("NET", f"DUT→PC ({pc_ip}:5201)", "pass", "iperf3 port reachable", True)
        else:
            self._add("NET", f"DUT→PC ({pc_ip}:5201)", "fail",
                      "iperf3 port unreachable — 17-2 IPERF_TEST will fail", True)

    @staticmethod
    def _is_local_ip(ip):
        """判断 ip 是否为本机地址 (UDP connect 探测本机出口 IP)"""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((ip, 5201))
            local_ip = s.getsockname()[0]
            s.close()
            return local_ip == ip
        except Exception:
            return False

    _local_iperf3_proc = None

    def _start_local_iperf3(self):
        """本机启动 iperf3 -s 服务端 (17-2 依赖; 已运行则跳过)"""
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if s.connect_ex(("127.0.0.1", 5201)) == 0:
            s.close()
            return
        s.close()
        if sys.platform != "win32":
            return
        iperf3_path = self.env.get("iperf3_path", r"D:\iperf3.20\iperf3.exe")
        if not os.path.isfile(iperf3_path):
            print(f"[ENV] iperf3.exe 不存在: {iperf3_path}")
            return
        try:
            type(self)._local_iperf3_proc = subprocess.Popen(
                [iperf3_path, "-s"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            print(f"[ENV] 已启动本地 iperf3 服务端 (PID={type(self)._local_iperf3_proc.pid})")
        except Exception as e:
            print(f"[ENV] 启动本地 iperf3 失败: {e}")

    def _cleanup_ssh(self):
        """清理检查期间创建的 SSH 连接"""
        from tool.session_manager import SessionManager
        SessionManager.close_all()

    # ==================== 自动安装 ====================

    def _try_auto_install(self, missing_tools):
        """自动安装缺失工具：检查缓存 → 下载 → 上传 → MD5校验 → 安装"""
        # 1. 确保本地 RPM 缓存存在
        if not self._ensure_rpms_cached():
            return False

        # 2. 连接 DUT
        from tool.ssh_runner import SSHRunner
        os_host = self.env.get("ssh_oshost", "")
        os_user = self.env.get("ssh_osuser", "root")
        os_pass = self.env.get("ssh_ospass", "")
        if not os_host:
            print("[ENV] SSH 未配置，无法自动安装")
            return False

        ssh = None
        try:
            ssh = SSHRunner(os_host, os_user, os_pass)
            ssh.connect()
        except Exception as e:
            print(f"[ENV] SSH 连接失败: {e}")
            return False

        try:
            # 3. 上传 tarball + MD5 校验
            ok, msg = self._upload_tarball(ssh)
            if not ok:
                print(f"[ENV] 上传失败: {msg}")
                return False

            # 4. 执行安装脚本
            print("[ENV] 执行安装脚本 ...")
            r = ssh.run("bash /tmp/fct_env/install_fct_env.sh 2>&1", timeout=300)
            output = r.stdout or ""
            print(output)

            if r.returncode == 0:
                print("[ENV] 自动安装完成")
                return True
            else:
                print("[ENV] 安装脚本执行失败")
                return False
        except Exception as e:
            print(f"[ENV] 安装异常: {e}")
            return False
        finally:
            # 清理远程临时文件
            if ssh:
                try:
                    ssh.run("rm -rf /tmp/fct_env /tmp/fct_env.tar.gz", timeout=30)
                except Exception:
                    pass

    def _ensure_rpms_cached(self):
        """确保本地 RPM 缓存存在，不存在则下载"""
        cache_dir = RPM_CACHE_DIR
        existing_rpms = list(cache_dir.glob("*.rpm")) if cache_dir.exists() else []

        if existing_rpms:
            print(f"[ENV] RPM 缓存已有 {len(existing_rpms)} 个包")
            return True

        # 缓存不存在，尝试下载
        print("[ENV] RPM 缓存不存在，开始下载 ...")
        try:
            from tools_rpms.download_rpms import download_rpms
            result = download_rpms(dest_dir=str(cache_dir.parent))
            if result["failed"]:
                print(f"[ENV] 部分 RPM 下载失败: {len(result['failed'])} 个")
            if not result["downloaded"] and not result["skipped"]:
                print("[ENV] 无可用 RPM，无法安装")
                return False
            return True
        except Exception as e:
            print(f"[ENV] 下载失败: {e}")
            return False

    def _upload_tarball(self, ssh):
        """上传 tarball 到 DUT 并 MD5 校验"""
        tarball = RPM_TARBALL
        # 始终从 cache 重新打包，保证新增/替换的 RPM 会被带上
        print("[ENV] 打包 RPM ...")
        from tools_rpms.download_rpms import create_tarball, generate_md5sum
        cache_dir = RPM_CACHE_DIR
        generate_md5sum(cache_dir)
        tarball = create_tarball(cache_dir, tarball.parent)

        remote_dir = "/tmp/fct_env"
        remote_tar = f"{remote_dir}.tar.gz"

        # 上传
        print(f"[ENV] 上传 {tarball.name} 到 DUT ...")
        max_retries = 3
        for attempt in range(max_retries):
            try:
                sftp = ssh.client.open_sftp()
                sftp.put(str(tarball), remote_tar)
                sftp.close()

                # 校验文件大小
                r = ssh.run(f"stat -c %s {remote_tar} 2>/dev/null || echo 0", timeout=10)
                remote_size = int((r.stdout or "0").strip())
                local_size = tarball.stat().st_size

                if remote_size == local_size:
                    print(f"[ENV] 上传成功 ({local_size} bytes)")
                    break
                else:
                    print(f"[ENV] 大小不匹配 (本地={local_size}, 远程={remote_size}), 重试...")
            except Exception as e:
                print(f"[ENV] 上传异常: {e}, 重试...")
            time.sleep(2)
        else:
            return False, "上传重试 3 次均失败"

        # 解压
        ssh.run(f"rm -rf {remote_dir} && mkdir -p {remote_dir}", timeout=10)
        r = ssh.run(f"tar xzf {remote_tar} -C {remote_dir}", timeout=60)
        if r.returncode != 0:
            return False, f"解压失败: {r.stderr}"

        # MD5 校验
        print("[ENV] MD5 校验 ...")
        r = ssh.run(f"cd {remote_dir} && md5sum -c md5sum.txt 2>&1", timeout=30)
        output = r.stdout or ""
        # 检测 MD5 校验失败: 英文 "FAILED" 或中文 "打开或读取失败"/"校验失败"
        failed_lines = [l for l in output.strip().split("\n") if "FAILED" in l or "打开或读取失败" in l or "校验失败" in l]
        if r.returncode != 0 or failed_lines:
            return False, f"MD5 校验失败:\n" + "\n".join(failed_lines) if failed_lines else f"MD5 校验失败(returncode={r.returncode})"

        print("[ENV] MD5 校验通过")
        return True, "上传并校验成功"

    def _add(self, section, name, status, detail, blocking):
        self.results.append(CheckResult(
            name=name, status=status, detail=detail, blocking=blocking, section=section
        ))
