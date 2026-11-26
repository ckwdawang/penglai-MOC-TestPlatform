import os
import sys
import time
import yaml
import traceback
import subprocess
from pathlib import Path
from datetime import datetime

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from config.settings import get_test_log_dir

from scheduler.scheduler import generate_env_yaml


def run_dut_worker(scheduler, task):
    """子进程入口: 为单个 DUT 执行 FCT / KK 测试"""
    dut_config = scheduler.duts[task.dut_id]
    env_path = BASE_DIR / "config" / "env" / f"_dut_{task.dut_id}.yaml"

    try:
        # 1. 生成临时 env YAML
        generate_env_yaml(dut_config, env_path)
        os.environ['MOC_ENV_FILE'] = str(env_path)
        os.environ['MOC_TARGET_DUT'] = task.dut_id

        task.status = 'running'
        task.start_time = datetime.now()
        scheduler._notify_status()

        # 2. 根据 mode 执行
        if task.mode in ('fct', 'both'):
            task.current_test = 'FCT-EnvCheck'
            scheduler._notify_status()
            env_rc = _run_env_check(task, env_path)
            if env_rc != 0:
                task.status = 'error'
                task.error_msg = "FCT 环境检查未通过"
                task.result = 'FAIL'
                task.end_time = datetime.now()
                scheduler._notify_status()
                return
            task.current_test = 'FCT'
            scheduler._notify_status()
            _run_fct(task, env_path)

        if task.mode in ('kk', 'both') and task.status != 'error':
            task.current_test = 'KK'
            scheduler._notify_status()
            _run_kk(task, dut_config, scheduler)

        if task.status == 'running':
            task.status = 'done'
            task.result = 'PASS' if task.fail_count == 0 else 'FAIL'

    except Exception as e:
        task.status = 'error'
        task.error_msg = f"{e}\n{traceback.format_exc()}"
        task.result = 'FAIL'
    finally:
        task.end_time = datetime.now()
        scheduler._notify_status()
        # 清理临时 env
        if env_path.exists():
            env_path.unlink(missing_ok=True)
        # 清理该 DUT 的 SSH session
        try:
            from tool.session_manager import SessionManager
            os_host = dut_config.get('devices', {}).get('os', {}).get('host', '')
            bmc_host = dut_config.get('devices', {}).get('bmc', {}).get('host', '')
            if os_host:
                SessionManager.close(os_host)
            if bmc_host and bmc_host != os_host:
                SessionManager.close(bmc_host)
        except Exception:
            pass


def _run_env_check(task, env_path):
    """为指定 DUT 执行环境检查"""
    import yaml
    with open(env_path, 'r', encoding='utf-8') as f:
        env_config = yaml.safe_load(f)
    # 扁平化 env 配置
    flat = {}
    devices = env_config.get('devices', {})
    bmc = devices.get('bmc', {})
    os_cfg = devices.get('os', {})
    pc = devices.get('pc', {})
    baseline = env_config.get('baseline', {})
    global_tools = env_config.get('global_tools', {})
    flat['ssh_host'] = bmc.get('host', '')
    flat['ssh_user'] = bmc.get('user', '')
    flat['ssh_pass'] = bmc.get('pass', '')
    flat['ssh_oshost'] = os_cfg.get('host', '')
    flat['ssh_osuser'] = os_cfg.get('user', '')
    flat['ssh_ospass'] = os_cfg.get('pass', '')
    flat['pc_host'] = pc.get('host', '')
    flat['iperf_server_ip'] = baseline.get('iperf_server_ip', '')
    flat['os_cmd_timeout'] = baseline.get('os_cmd_timeout', 10)
    flat['os_moc_i2c_st_dir'] = global_tools.get('os_moc_i2c_st_dir', '')

    from tool.env_checker import EnvChecker
    suite = task.suite or 'v2.0'
    checker = EnvChecker(flat, suite=suite)
    results = checker.run_all()

    # 输出简要报告到 task
    failed = [r for r in results if r.status == 'fail' and r.blocking]
    if failed:
        details = '; '.join(f"{r.name}: {r.detail}" for r in failed)
        task.error_msg = f"环境检查失败: {details}"
        return 1
    return 0


def _run_fct(task, env_path):
    """为指定 DUT 执行 FCT 测试"""
    runner = BASE_DIR / "TestRunner.py"
    if not runner.exists():
        runner = BASE_DIR / "TestRunner.pyc"

    cmd = [sys.executable, str(runner)]
    # 传入 suite
    if task.suite:
        cmd.extend(["--suite", task.suite])
    # 传入 env 文件路径
    cmd.extend(["--env-file", str(env_path)])

    try:
        result = subprocess.run(
            cmd, cwd=str(BASE_DIR),
            capture_output=False,
            timeout=None,
        )
        if result.returncode != 0:
            task.fail_count += 1
    except Exception as e:
        task.error_msg = f"FCT execution error: {e}"
        task.fail_count += 1


def _run_kk(task, dut_config, scheduler):
    """为指定 DUT 执行 KK 测试(复用 run_test.py 的 KK 逻辑)"""
    os_host = dut_config.get('devices', {}).get('os', {}).get('host', '')
    os_user = dut_config.get('devices', {}).get('os', {}).get('user', 'root')
    os_pass = dut_config.get('devices', {}).get('os', {}).get('pass', '')
    kk_cfg = dut_config.get('kk', {})
    kk_remote_dir = kk_cfg.get('remote_dir', '/home/kk/kingkong_3.6.34-48')
    kk_local_dir = kk_cfg.get('local_dir', '')

    if not os_host:
        task.error_msg = "KK: OS host not configured"
        task.fail_count += 1
        return

    # 加载 KK 配置
    kk_config_file = BASE_DIR / "config" / "kk_test.yaml"
    kk_settings = {}
    if kk_config_file.exists():
        with open(kk_config_file, 'r', encoding='utf-8') as f:
            kk_settings = yaml.safe_load(f) or {}

    # 确定 KK 版本和启动命令
    version = _kk_version_from_suite(task.suite)

    if version == 'moc15':
        remote_dir = kk_settings.get('kk_remote_dir_moc15', kk_remote_dir)
        start_cmd = kk_settings.get('kk_start_cmd_moc15',
            'setsid nohup python kk.pyc -m default -t default -c testcase/testcase_J43_moc15.yaml > kkout 2>&1 < /dev/null &')
    else:
        remote_dir = kk_settings.get('kk_remote_dir', kk_remote_dir)
        start_cmd = kk_settings.get('kk_start_cmd',
            'setsid nohup python kk.pyc -m default -t default -c testcase/testcase_full.yaml > kkout 2>&1 < /dev/null &')

    # SSH 连接
    from tool.ssh_runner import SSHRunner
    ssh = SSHRunner(hostname=os_host, username=os_user, password=os_pass)
    try:
        ssh.connect()

        # 检查 KK 包是否存在
        r = ssh.run(f"ls -ld {remote_dir} 2>&1; ls -A {remote_dir} 2>/dev/null | wc -l", timeout=30)
        out = r.stdout or ""
        need_deploy = False
        if "No such file" in out:
            need_deploy = True
        else:
            lines = out.strip().splitlines()
            if len(lines) >= 2 and lines[-1].strip() == "0":
                need_deploy = True

        if need_deploy and kk_local_dir and os.path.isdir(kk_local_dir):
            task.current_test = 'KK-Deploy'
            scheduler._notify_status()
            _deploy_kk(ssh, kk_local_dir, remote_dir)

        # 启动 KK
        task.current_test = 'KK-Running'
        scheduler._notify_status()
        _start_kk(ssh, remote_dir, start_cmd)

        # 等待完成
        poll_interval = int(kk_settings.get('kk_poll_interval', 60))
        max_seconds = int(float(kk_settings.get('kk_max_wait_hours', 48)) * 3600)
        elapsed = 0
        while elapsed < max_seconds:
            r = ssh.run("ps aux | grep kk.pyc | grep -v grep | wc -l", timeout=30)
            if (r.stdout or "").strip() == "0":
                break
            elapsed += poll_interval
            if elapsed % 300 == 0:
                scheduler._notify_status()
            time.sleep(poll_interval)

        # 拉取报告
        task.current_test = 'KK-Fetch'
        scheduler._notify_status()
        _fetch_kk_report(ssh, remote_dir, task)

    except Exception as e:
        task.error_msg = f"KK error: {e}"
        task.fail_count += 1
    finally:
        try:
            ssh.close()
        except Exception:
            pass


def _deploy_kk(ssh, local_dir, remote_dir):
    """打包上传 KK 包到 DUT"""
    import tarfile
    remote_home = os.path.dirname(remote_dir)
    remote_tar = f"{remote_dir}.tar.gz"
    tar_path = BASE_DIR / "logs" / "kk_pkg.tar.gz"
    tar_path.parent.mkdir(parents=True, exist_ok=True)

    with tarfile.open(tar_path, "w:gz") as tar:
        tar.add(local_dir, arcname=os.path.basename(local_dir))

    ssh.run(f"mkdir -p {remote_home}", timeout=30)
    sftp = ssh.client.open_sftp()
    try:
        sftp.put(str(tar_path), remote_tar)
    finally:
        sftp.close()

    # 先解压到临时目录,再改名为配置的 remote_dir,避免本地包目录名与 remote_dir 不一致导致启动路径错误
    tmp_dir = "/home/kk/.kk_deploy_tmp"
    ssh.run(
        f"rm -rf {remote_dir} {tmp_dir} && mkdir -p {tmp_dir} && "
        f"tar -xzf {remote_tar} -C {tmp_dir} && "
        f'src=$(ls -d {tmp_dir}/* | head -1) && mv "$src" {remote_dir} && '
        f"rm -rf {tmp_dir} && chmod -R +x {remote_dir}",
        timeout=600
    )
    tar_path.unlink(missing_ok=True)


def _start_kk(ssh, remote_dir, start_cmd):
    """在 DUT 上启动 KK"""
    kklog = f"{remote_dir}/kklog"
    ssh.run("pkill -9 -f kk.pyc 2>/dev/null; sleep 1", timeout=20)
    ssh.run(f"rm -rf {kklog} && mkdir -p {kklog}", timeout=20)
    ssh.run(f"> {remote_dir}/kkout", timeout=10)

    cmd = f"cd {remote_dir} && {start_cmd}"
    ssh.run(cmd, timeout=20, detach=True, settle=2.0)

    for attempt in range(3):
        time.sleep(5)
        r = ssh.run("ps aux | grep kk.pyc | grep -v grep | wc -l", timeout=20)
        if (r.stdout or "").strip() != "0":
            return True
    return False


def _kk_version_from_suite(suite):
    """suite → KK 版本: moc15/v1.5 → moc15, 其余(moc20/v2.0/None/未知) → moc20"""
    if suite in ('moc15', 'v1.5'):
        return 'moc15'
    return 'moc20'


def _fetch_kk_report(ssh, remote_dir, task):
    """拉取 KK 报告"""
    import tarfile, io
    remote_kklog = f"{remote_dir}/kklog"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    # 按 suite 分目录: v1.5/moc15→logs/MOC1_5_kk_run, 其余→logs/MOC2_0_kk_run
    version = _kk_version_from_suite(task.suite)
    local_dir = get_test_log_dir('kk_run', version) / f"{task.dut_id}_{stamp}"
    local_dir.mkdir(parents=True, exist_ok=True)

    ssh.run(f"tar czf /tmp/kklog.tar.gz -C {remote_dir} kklog 2>/dev/null", timeout=60)
    try:
        sftp = ssh.client.open_sftp()
        try:
            with sftp.open("/tmp/kklog.tar.gz", "rb") as f:
                tar_data = f.read()
            sftp.close()
            with tarfile.open(fileobj=io.BytesIO(tar_data), mode="r:gz") as tar:
                tar.extractall(path=str(local_dir))
        except Exception:
            pass
    except Exception:
        pass

    ssh.run("rm -f /tmp/kklog.tar.gz", timeout=10)

    tr_path = local_dir / "TestReport.yaml"
    if tr_path.exists():
        report_raw = tr_path.read_text(encoding='utf-8', errors='ignore')
    else:
        r = ssh.run(f"cat {remote_kklog}/TestReport.yaml 2>/dev/null", timeout=30)
        report_raw = r.stdout
        if report_raw.strip():
            tr_path.write_text(report_raw, encoding='utf-8', errors='ignore')

    task.log_dir = str(local_dir)
    task.report_path = str(tr_path) if tr_path.exists() else ""

    # 解析结果
    if report_raw.strip():
        try:
            report = yaml.safe_load(report_raw)
            if isinstance(report, dict):
                final = report.get('FinalResult', {})
                if isinstance(final, dict):
                    task.result = final.get('Result', 'UNKNOWN')
                    task.pass_count = sum(1 for v in report.values() if isinstance(v, dict) and v.get('Result') == 'PASS')
                    task.fail_count = sum(1 for v in report.values() if isinstance(v, dict) and v.get('Result') == 'FAIL')
        except Exception:
            pass
