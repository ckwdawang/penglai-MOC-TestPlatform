import time
import paramiko
from util.common import get_case_logger
from tool.session_manager import SessionManager

class SSHResult:
    def __init__(self, returncode, stdout, stderr):
        self.returncode = returncode; self.stdout = stdout; self.stderr = stderr

class SSHRunner:
    """SSH 执行器(长连接模式)。

    底层由 SessionManager 缓存连接,测试全过程复用不中断:
    - connect() 幂等: 已有活跃连接直接复用,断线自动重建
    - run() 带设备锁串行执行,支持并行用例组
    - close() 为"归还"(不真正断开);测试结束由 SessionManager.close_all() 统一关闭
    - 需要立即断开时用 hard_close()
    """
    def __init__(self, hostname, username, password, port=22, timeout=30):
        self.hostname = hostname; self.username = username; self.password = password
        self.port = port; self.timeout = timeout
        self.session = SessionManager.get(hostname, port, username, password, timeout)

    def connect(self):
        log = get_case_logger()
        try:
            self.session.connect()
            log.info(f"SSH 连接就绪(长连接复用): {self.username}@{self.hostname}:{self.port}")
        except Exception as e:
            log.error(f"SSH 连接失败: {e}"); raise

    @property
    def client(self):
        """兼容旧用法(如 sftp = ssh.client.open_sftp()):返回活跃 paramiko client。"""
        return self.session.connect()

    def run(self, command, timeout=None, detach=False, settle=1.0):
        """执行远程命令。

        detach=True: 用于启动长驻后台进程。exec_command 后不再等待 EOF,
        主动 shutdown_write + close channel, 避免后台进程持有 channel
        导致 stdout.read() 挂起直到进程退出 (PipeTimeout)。
        注意: 远程命令需自行重定向 stdin/stdout/stderr(如 > kkout 2>&1 < /dev/null)。
        """
        log = get_case_logger()
        timeout = timeout or self.timeout
        with self.session.lock:
            try:
                client = self.session.connect()
            except Exception as e:
                log.error(f"SSH 连接失败: {e}"); raise
            log.info(f"[SSH] {self.hostname} 执行: {command}")
            stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
            if detach:
                time.sleep(settle)
                try:
                    stdout.channel.shutdown_write()
                except Exception:
                    pass
                try:
                    stdout.channel.close()
                except Exception:
                    pass
                log.info(f"[SSH] detach 模式: 已发出命令并关闭 channel, 不再等待结果")
                return SSHResult(0, "", "")
            exit_code = stdout.channel.recv_exit_status()
            out_str = stdout.read().decode('utf-8', errors='ignore')
            err_str = stderr.read().decode('utf-8', errors='ignore')
        log.info(f"返回码: {exit_code}")
        log.info(f"stdout: {out_str.strip()}")
        if err_str.strip(): log.info(f"stderr: {err_str.strip()}")
        return SSHResult(exit_code, out_str, err_str)

    def close(self):
        get_case_logger().info(f"SSH 会话归还(长连接保持): {self.username}@{self.hostname}:{self.port}")

    def hard_close(self):
        self.session.close()
        get_case_logger().info(f"SSH 连接已强制关闭: {self.username}@{self.hostname}:{self.port}")