import threading
import paramiko

class _Session:
    """单个设备的长连接会话:持有 paramiko client + 命令串行锁。"""
    def __init__(self, host, port, username, password, timeout):
        self.key = (host, port, username)
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout
        self.lock = threading.Lock()
        self.client = None

    def connect(self):
        """获取活跃连接;断线(transport 失效)自动重建。"""
        if self.client is not None:
            try:
                t = self.client.get_transport()
                if t is not None and t.is_active():
                    return self.client
            except Exception:
                pass
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(hostname=self.host, username=self.username, password=self.password,
                       port=self.port, timeout=self.timeout)
        try:
            client.get_transport().set_keepalive(30)
        except Exception:
            pass
        self.client = client
        return client

    def close(self):
        if self.client is not None:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None


class SessionManager:
    """全局会话管理器:按 (host, port, username) 缓存连接,测试全程复用不中断。

    用法:
        sess = SessionManager.get(host, port, user, pass)
        client = sess.connect()          # 幂等,断线自动重连
        with sess.lock:                  # 同设备命令串行化
            ...
        SessionManager.close_all()       # 测试结束统一关闭
    """
    _instances = {}
    _instances_lock = threading.Lock()

    @classmethod
    def get(cls, host, port, username, password, timeout=30):
        key = (host, port, username)
        with cls._instances_lock:
            sess = cls._instances.get(key)
            if sess is None:
                sess = _Session(host, port, username, password, timeout)
                cls._instances[key] = sess
            else:
                sess.password = password
                sess.timeout = timeout
            return sess

    @classmethod
    def close_all(cls):
        with cls._instances_lock:
            for sess in cls._instances.values():
                try:
                    sess.close()
                except Exception:
                    pass
            cls._instances.clear()