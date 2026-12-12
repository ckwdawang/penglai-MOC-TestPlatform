#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""连接抽象层（通用产测平台 P3）

用例不应该知道"对端是 SSH 还是串口"。它只说"我要 os 命令能力"或"我要 console 能力"，
由 `capability_map()` 找到目标，再由本模块按 `transport` 字段造出具体连接。

支持的四类连接：
    ssh     复用 tool/SessionManager 的长连接与设备锁（不重造轮子）
    sftp    在 ssh 之上开 sftp 通道，用于传文件
    ftp     ftplib，老设备/老工装还在用
    serial  pyserial，串口控制台（UUT 最常见）

统一接口（不是所有连接都支持全部动作，不支持会明确报错，不做静默降级）：
    open() / close()
    exec(cmd, timeout)       → str      ssh / ftp(不支持) / serial(写一行)
    put(local, remote)                 ssh / sftp / ftp
    get(remote, local)                 ssh / sftp / ftp
    write(data) / read_until(pat, t)   serial 为主

两条硬约束：
  1. **凭据不落配置**：target 只写 `password_env`（环境变量名）。找不到变量就报错，
     绝不回落到空密码去试登录。
  2. **串口是独占资源**：同一端口在同一进程内被第二个使用者申请时直接报错，
     避免两个用例同时读写一个 COM 口把协议打乱。
"""

import ftplib
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# paramiko 会为 TripleDES 抛 CryptographyDeprecationWarning（继承 UserWarning，
# 不是 DeprecationWarning），且它在 import 期就触发；按 message 过滤才有效。
import warnings

warnings.filterwarnings("ignore", message=".*TripleDES.*")

from tool.ssh_runner import SSHRunner  # noqa: E402

#: 串口端口 → 持有者标记（进程内独占）
_serial_locks: Dict[str, str] = {}
_serial_guard = threading.Lock()


class TransportError(RuntimeError):
    """连接失败/动作不被支持。"""


class TransportUnsupported(TransportError):
    """该连接方式不支持这个动作（如 ftp 上跑命令）。"""


def _resolve_password(target: Dict[str, Any]) -> str:
    """从环境变量取密码。找不到就报错——不要用空密码静默尝试登录。"""
    env_name = str(target.get("password_env") or "").strip()
    if env_name:
        val = os.environ.get(env_name)
        if val is None:
            raise TransportError(
                f"目标 {target.get('name')} 需要环境变量 {env_name}，但当前进程没有设置")
        return val
    ref = str(target.get("credential_ref") or "").strip()
    if ref:
        raise TransportError(
            f"目标 {target.get('name')} 使用 credential_ref={ref}，"
            f"凭据库要到 P4 才落地；现在请改用 password_env")
    return ""


def _endpoint(target: Dict[str, Any]) -> Dict[str, Any]:
    ep = target.get("endpoint")
    if not isinstance(ep, dict):
        raise TransportError(f"目标 {target.get('name')} 缺少 endpoint")
    return ep


# ---------------------------------------------------------------- 基类

class Transport:
    """所有连接的统一外观。"""

    kind = "base"

    def __init__(self, target: Dict[str, Any]):
        self.target = target
        self.name = str(target.get("name") or "")
        self._opened = False

    # --- 生命周期
    def open(self) -> "Transport":
        self._opened = True
        return self

    def close(self) -> None:
        self._opened = False

    def __enter__(self) -> "Transport":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    # --- 动作
    def exec(self, cmd: str, timeout: int = 30) -> str:
        raise TransportUnsupported(f"{self.kind} 不支持执行命令")

    def put(self, local: str, remote: str) -> None:
        raise TransportUnsupported(f"{self.kind} 不支持上传文件")

    def get(self, remote: str, local: str) -> None:
        raise TransportUnsupported(f"{self.kind} 不支持下载文件")

    def write(self, data: str) -> int:
        raise TransportUnsupported(f"{self.kind} 不支持写入")

    def read_until(self, pattern: str = "\n", timeout: float = 5.0) -> str:
        raise TransportUnsupported(f"{self.kind} 不支持读取")

    def describe(self) -> str:
        return f"{self.kind}://{self.name}"


# ---------------------------------------------------------------- SSH / SFTP

class SSHTransport(Transport):
    """复用平台既有长连接：SessionManager 缓存连接、run() 自带设备锁。"""

    kind = "ssh"

    def __init__(self, target: Dict[str, Any]):
        super().__init__(target)
        ep = _endpoint(target)
        self.host = str(ep.get("host") or "").strip()
        if not self.host:
            raise TransportError(f"目标 {self.name} 缺少 endpoint.host")
        self.port = int(ep.get("port") or 22)
        self.user = str(target.get("user") or ep.get("user") or "root")
        self.timeout = int(ep.get("timeout") or target.get("timeout") or 30)
        self._runner: Optional[SSHRunner] = None
        self._password = ""

    def open(self) -> "SSHTransport":
        if self._opened:
            return self
        self._password = _resolve_password(self.target)
        self._runner = SSHRunner(self.host, self.user, self._password,
                                 port=self.port, timeout=self.timeout)
        self._runner.connect()
        self._opened = True
        return self

    def close(self) -> None:
        # close() 是"归还"，长连接由 SessionManager 统一收尾
        if self._runner is not None:
            self._runner.close()
        self._opened = False

    def exec(self, cmd: str, timeout: int = 30) -> str:
        if self._runner is None:
            self.open()
        res = self._runner.run(cmd, timeout=timeout)
        out = res.stdout or ""
        if res.returncode not in (0, None) and not out.strip():
            # 命令失败且没有输出：把 stderr 带出来，否则排查时只剩一个空串
            raise TransportError(
                f"{self.name} 执行失败(rc={res.returncode}): {cmd} :: "
                f"{(res.stderr or '').strip()[:300]}")
        return out

    def put(self, local: str, remote: str) -> None:
        if self._runner is None:
            self.open()
        sftp = self._runner.client.open_sftp()
        try:
            sftp.put(str(local), str(remote))
        finally:
            sftp.close()

    def get(self, remote: str, local: str) -> None:
        if self._runner is None:
            self.open()
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        sftp = self._runner.client.open_sftp()
        try:
            sftp.get(str(remote), str(local))
        finally:
            sftp.close()

    def describe(self) -> str:
        return f"ssh://{self.user}@{self.host}:{self.port}"


class SFTPTransport(SSHTransport):
    """SFTP 场景：语义上强调传文件，底层仍是同一条 SSH 连接。"""

    kind = "sftp"

    def open(self) -> "SFTPTransport":
        super().open()
        # 立刻验证 sftp 通道可用，避免"能连 ssh 但传不了文件"到最后一刻才暴露
        sftp = self._runner.client.open_sftp()
        try:
            sftp.listdir(".") if False else None   # 不做实际目录操作，只验证通道
        finally:
            sftp.close()
        return self


# ---------------------------------------------------------------- FTP

class FTPTransport(Transport):
    kind = "ftp"

    def __init__(self, target: Dict[str, Any]):
        super().__init__(target)
        ep = _endpoint(target)
        self.host = str(ep.get("host") or "").strip()
        if not self.host:
            raise TransportError(f"目标 {self.name} 缺少 endpoint.host")
        self.port = int(ep.get("port") or 21)
        self.user = str(target.get("user") or "anonymous")
        self.tls = bool(target.get("tls"))
        self._ftp = None

    def open(self) -> "FTPTransport":
        if self._opened:
            return self
        pwd = _resolve_password(self.target)
        cls = ftplib.FTP_TLS if self.tls else ftplib.FTP
        ftp = cls()
        ftp.connect(self.host, self.port, timeout=int(self.target.get("timeout") or 30))
        ftp.login(self.user, pwd)
        if self.tls:
            ftp.prot_p()
        self._ftp = ftp
        self._opened = True
        return self

    def close(self) -> None:
        if self._ftp is not None:
            try:
                self._ftp.quit()
            except Exception:
                try:
                    self._ftp.close()
                except Exception:
                    pass
        self._ftp = None
        self._opened = False

    def put(self, local: str, remote: str) -> None:
        if self._ftp is None:
            self.open()
        with open(local, "rb") as fh:
            self._ftp.storbinary(f"STOR {remote}", fh)

    def get(self, remote: str, local: str) -> None:
        if self._ftp is None:
            self.open()
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        with open(local, "wb") as fh:
            self._ftp.retrbinary(f"RETR {remote}", fh.write)

    def describe(self) -> str:
        return f"ftp{'s' if self.tls else ''}://{self.user}@{self.host}:{self.port}"


# ---------------------------------------------------------------- Serial

class SerialTransport(Transport):
    """串口控制台。独占：同一端口同一时刻只允许一个使用者。"""

    kind = "serial"
    _PARITY = {"N": "N", "E": "E", "O": "O", "M": "M", "S": "S"}

    def __init__(self, target: Dict[str, Any]):
        super().__init__(target)
        ep = _endpoint(target)
        self.port = str(ep.get("port") or "").strip()
        if not self.port:
            raise TransportError(f"目标 {self.name} 缺少 endpoint.port")
        self.baud = int(ep.get("baud") or 115200)
        self.parity = str(ep.get("parity") or "N").upper()
        self.bytesize = int(ep.get("bytesize") or 8)
        self.stopbits = float(ep.get("stopbits") or 1)
        self.timeout = float(ep.get("timeout") or 2.0)
        self._ser = None
        self._holder = f"{os.getpid()}:{threading.current_thread().name}"

    def open(self) -> "SerialTransport":
        if self._opened:
            return self
        with _serial_guard:
            holder = _serial_locks.get(self.port)
            if holder and holder != self._holder:
                raise TransportError(
                    f"串口 {self.port} 已被 {holder} 占用（串口是独占资源）")
            _serial_locks[self.port] = self._holder
        try:
            import serial  # 延迟导入：没装 pyserial 也不要拖垮整个模块导入
        except ImportError as exc:
            with _serial_guard:
                _serial_locks.pop(self.port, None)
            raise TransportError(
                "未安装 pyserial，串口不可用：py -3.9 -m pip install pyserial") from exc
        try:
            self._ser = serial.Serial(
                port=self.port, baudrate=self.baud,
                bytesize=self.bytesize, parity=self._PARITY.get(self.parity, "N"),
                stopbits=self.stopbits, timeout=self.timeout)
        except Exception as exc:
            with _serial_guard:
                _serial_locks.pop(self.port, None)
            raise TransportError(f"打开串口 {self.port} 失败: {exc}") from exc
        self._opened = True
        return self

    def close(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None
        with _serial_guard:
            if _serial_locks.get(self.port) == self._holder:
                _serial_locks.pop(self.port, None)
        self._opened = False

    def write(self, data: str) -> int:
        if self._ser is None:
            self.open()
        payload = data.encode("utf-8", errors="ignore")
        return int(self._ser.write(payload) or 0)

    def exec(self, cmd: str, timeout: int = 30) -> str:
        """串口上"执行命令" = 写一行并按回显读取，方便上层统一调用。"""
        self.write(cmd.rstrip("\r\n") + "\r\n")
        return self.read_until(r"[\r\n]", timeout=timeout)

    def read_until(self, pattern: str = "\n", timeout: float = 5.0) -> str:
        if self._ser is None:
            self.open()
        rx = re.compile(pattern)
        buf: List[str] = []
        deadline = time.time() + timeout
        while time.time() < deadline:
            chunk = self._ser.read(1)
            if not chunk:
                continue
            text = chunk.decode("utf-8", errors="ignore")
            buf.append(text)
            if rx.search("".join(buf[-80:])):
                break
        return "".join(buf)

    def describe(self) -> str:
        return f"serial://{self.port}@{self.baud}"


# ---------------------------------------------------------------- Mock（测试/演示）

class MockTransport(Transport):
    """不连硬件的假连接：按脚本回答命令，记录所有调用。

    只用于自测与演示，**不进 schema 的 transport 枚举**，配置里写不出来。
    """

    kind = "mock"

    def __init__(self, target: Dict[str, Any] = None,
                 handler: Optional[Callable[[str], str]] = None,
                 replies: Optional[Dict[str, str]] = None):
        super().__init__(target or {"name": "mock"})
        self.handler = handler
        self.replies = dict(replies or {})
        self.calls: List[Dict[str, Any]] = []
        self.files: Dict[str, str] = {}
        self._buf = ""

    def exec(self, cmd: str, timeout: int = 30) -> str:
        self.calls.append({"action": "exec", "cmd": cmd, "timeout": timeout})
        if self.handler:
            return self.handler(cmd)
        for key, val in self.replies.items():
            if key in cmd:
                return val
        return ""

    def put(self, local: str, remote: str) -> None:
        self.calls.append({"action": "put", "local": local, "remote": remote})
        self.files[remote] = Path(local).read_text(encoding="utf-8", errors="ignore")

    def get(self, remote: str, local: str) -> None:
        self.calls.append({"action": "get", "remote": remote, "local": local})
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        Path(local).write_text(self.files.get(remote, ""), encoding="utf-8")

    def write(self, data: str) -> int:
        self.calls.append({"action": "write", "data": data})
        self._buf += data
        return len(data)

    def read_until(self, pattern: str = "\n", timeout: float = 5.0) -> str:
        self.calls.append({"action": "read_until", "pattern": pattern})
        # 脚本化：把 write 的内容当作回显吐出来
        out, self._buf = self._buf, ""
        return out

    def describe(self) -> str:
        return "mock://" + self.name


# ---------------------------------------------------------------- 工厂 / 连接池

_FACTORY = {
    "ssh": SSHTransport,
    "sftp": SFTPTransport,
    "ftp": FTPTransport,
    "serial": SerialTransport,
}


def open_transport(target: Dict[str, Any]) -> Transport:
    """按 target.transport 造连接（不立即 open；调用方决定时机）。"""
    kind = str(target.get("transport") or "").strip().lower()
    cls = _FACTORY.get(kind)
    if cls is None:
        raise TransportError(
            f"目标 {target.get('name')} 的 transport={kind!r} 不支持，可选 {sorted(_FACTORY)}")
    return cls(target)


class TransportPool:
    """同一目标复用一条连接；退出时统一关闭。

    提取变量时一个目标可能有多个采集步骤，反复建连既慢又容易撞设备锁。
    """

    def __init__(self, factory: Callable[[Dict[str, Any]], Transport] = open_transport):
        self._factory = factory
        self._pool: Dict[str, Transport] = {}

    def get(self, target: Dict[str, Any]) -> Transport:
        key = str(target.get("name") or target.get("transport"))
        t = self._pool.get(key)
        if t is None:
            t = self._factory(target)
            self._pool[key] = t
        return t.open()

    def close_all(self) -> None:
        for t in self._pool.values():
            try:
                t.close()
            except Exception:
                pass
        self._pool.clear()

    def __enter__(self) -> "TransportPool":
        return self

    def __exit__(self, *exc) -> None:
        self.close_all()
