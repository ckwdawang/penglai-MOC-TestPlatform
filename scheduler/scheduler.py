import os
import yaml
import threading
from pathlib import Path
from datetime import datetime
from multiprocessing import Process

from .status import DUTTask

BASE_DIR = Path(__file__).resolve().parent.parent
POOL_FILE = BASE_DIR / "config" / "dut_pool.yaml"


def load_dut_pool():
    """加载 DUT 资源池配置"""
    if not POOL_FILE.exists():
        raise FileNotFoundError(f"DUT pool config not found: {POOL_FILE}")
    with open(POOL_FILE, 'r', encoding='utf-8') as f:
        data = yaml.safe_load(f)
    return data.get('duts', {})


def generate_env_yaml(dut_config, output_path):
    """从 dut_pool 中单个 DUT 配置生成临时 env YAML(格式与 config/env/dev.yaml 一致)"""
    env_data = {
        'devices': dut_config.get('devices', {}),
        'baseline': dut_config.get('baseline', {}),
        'global_tools': dut_config.get('global_tools', {}),
    }
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, 'w', encoding='utf-8') as f:
        yaml.dump(env_data, f, default_flow_style=False, allow_unicode=True)


class TaskScheduler:
    """多DUT并行任务调度器"""

    def __init__(self, pool_path=None):
        self.pool_path = Path(pool_path) if pool_path else POOL_FILE
        self.duts = self._load_pool()
        self.tasks = {}         # dut_id -> DUTTask
        self.processes = {}     # dut_id -> Process
        self.lock = threading.Lock()
        self._status_callbacks = []

    def _load_pool(self):
        if not self.pool_path.exists():
            raise FileNotFoundError(f"DUT pool config not found: {self.pool_path}")
        with open(self.pool_path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
        return data.get('duts', {})

    def reload_pool(self):
        """重新加载 DUT 池配置"""
        self.duts = self._load_pool()

    def get_enabled_duts(self):
        """返回所有 enabled 的 DUT"""
        return {k: v for k, v in self.duts.items() if v.get('enabled', True)}

    def get_dut_list(self):
        """返回所有 DUT 列表(含 enabled/disabled)"""
        result = []
        for dut_id, cfg in self.duts.items():
            result.append({
                'id': dut_id,
                'name': cfg.get('name', dut_id),
                'enabled': cfg.get('enabled', True),
                'bmc_ip': cfg.get('devices', {}).get('bmc', {}).get('host', ''),
                'os_ip': cfg.get('devices', {}).get('os', {}).get('host', ''),
            })
        return result

    def on_status_update(self, callback):
        """注册状态更新回调"""
        self._status_callbacks.append(callback)

    def _notify_status(self):
        """通知所有回调"""
        status = self.get_all_status()
        for cb in self._status_callbacks:
            try:
                cb(status)
            except Exception:
                pass

    def submit(self, dut_id, mode, suite):
        """提交单个 DUT 测试任务"""
        if dut_id not in self.duts:
            raise ValueError(f"Unknown DUT: {dut_id}")
        with self.lock:
            if dut_id in self.tasks and self.tasks[dut_id].status == 'running':
                raise RuntimeError(f"DUT {dut_id} is already running")
            task = DUTTask(dut_id=dut_id, mode=mode, suite=suite)
            self.tasks[dut_id] = task

        from .dut_worker import run_dut_worker
        p = Process(target=run_dut_worker, args=(self, task), name=f"worker-{dut_id}")
        self.processes[dut_id] = p
        p.start()
        self._notify_status()
        return task

    def stop(self, dut_id):
        """停止单个 DUT 任务"""
        with self.lock:
            if dut_id in self.processes and self.processes[dut_id].is_alive():
                self.processes[dut_id].terminate()
            if dut_id in self.tasks:
                self.tasks[dut_id].status = 'stopped'
        self._notify_status()

    def stop_all(self):
        """停止所有运行中的任务"""
        for dut_id in list(self.processes.keys()):
            self.stop(dut_id)

    def get_status(self, dut_id):
        """获取单个 DUT 状态"""
        if dut_id in self.tasks:
            return self.tasks[dut_id].to_dict()
        return None

    def get_all_status(self):
        """获取所有 DUT 实时状态"""
        result = {}
        for dut_id, cfg in self.duts.items():
            task_info = None
            if dut_id in self.tasks:
                task_info = self.tasks[dut_id].to_dict()
            result[dut_id] = {
                'name': cfg.get('name', dut_id),
                'enabled': cfg.get('enabled', True),
                'bmc_ip': cfg.get('devices', {}).get('bmc', {}).get('host', ''),
                'os_ip': cfg.get('devices', {}).get('os', {}).get('host', ''),
                'task': task_info,
            }
        return result

    def is_any_running(self):
        """是否有任何 DUT 正在运行"""
        for dut_id, proc in self.processes.items():
            if proc.is_alive():
                return True
        return False

    def wait_all(self):
        """等待所有任务完成"""
        for dut_id, proc in self.processes.items():
            proc.join()

    def cleanup_temp_envs(self):
        """清理临时 env 文件"""
        env_dir = BASE_DIR / "config" / "env"
        for f in env_dir.glob("_dut_*.yaml"):
            f.unlink(missing_ok=True)
