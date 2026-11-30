#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""敏感字段加密（DUT 单独密码 os_pass）

为什么需要：机位档案从 yaml 搬进 SQLite 之后，密码就躺在 `data/test.db` 里。
库文件会被备份、打包、拷给同事排查问题 —— 裸明文等于把现场所有机器的口令撒出去。
yaml 时代这个问题同样存在，只是文件散在各处、没人整包拷而已。

方案：Fernet（AES-128-CBC + HMAC-SHA256），对称加密、带完整性校验、纯 `cryptography` 实现。
选它而不是自己拼 AES：
  - 自带认证标签，改一个字节就解不开，不会静默返回错误明文；
  - 密钥格式简单（urlsafe base64 的 32 字节），方便通过环境变量下发。

密钥来源（优先级从高到低）：
  1. 环境变量 `MOC_SECRET_KEY`
     - 44 字符的合法 Fernet key → 直接使用；
     - 其他任意字符串 → sha256 派生，方便现场随手写一句口令。
  2. 文件 `data/.mpwy_key`，不存在则自动生成（`0600`）。
     文件丢了 = 已加密的密码解不回来（不是解密成乱码，是解不开），
     所以 `key_info()` 会给出指纹，便于核对两台机器是否同一把钥匙。

降级策略：解不开时返回空串并打印一次告警，让调用方回落到 `config/env/*.yaml`
里的公用账号 —— **宁可跑不起来让人发现，也不要拿空密码去试登录**。

注意：这里只保护"落盘"，不保护"运行中的进程内存"。能读 `data/.mpwy_key`
的人依然能解密，加密的实际收益是"库文件/备份/导出文件被单独拿走时不泄露"。
"""

import base64
import hashlib
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional

BASE_DIR = Path(__file__).resolve().parent
KEY_ENV = "MOC_SECRET_KEY"
KEY_FILE = BASE_DIR / "data" / ".mpwy_key"

#: 密文前缀。带版本号，将来换算法可以按前缀分流，不用猜。
PREFIX = "enc:v1:"

_lock = threading.Lock()
_cached_key: Optional[bytes] = None
_cached_source: str = ""
_warned = False

try:
    from cryptography.fernet import Fernet, InvalidToken
    AVAILABLE = True
except Exception:  # pragma: no cover - 依赖缺失时的兜底
    Fernet = None  # type: ignore
    InvalidToken = Exception  # type: ignore
    AVAILABLE = False


def _normalize_key(raw: bytes) -> bytes:
    """把任意字节转成合法 Fernet key（44 字节 urlsafe base64）。"""
    try:
        # 已经是合法 key 就直接用（Fernet 会校验长度与解码）
        Fernet(raw)  # type: ignore[misc]
        return raw
    except Exception:
        return base64.urlsafe_b64encode(hashlib.sha256(raw).digest())


def _load_key() -> Optional[bytes]:
    """取密钥：环境变量优先，其次密钥文件，最后自动生成。结果进程内缓存。"""
    global _cached_key, _cached_source
    if _cached_key is not None:
        return _cached_key
    with _lock:
        if _cached_key is not None:
            return _cached_key

        env = (os.environ.get(KEY_ENV) or "").strip()
        if env:
            _cached_key = _normalize_key(env.encode("utf-8"))
            _cached_source = f"env:{KEY_ENV}"
            return _cached_key

        try:
            if KEY_FILE.exists():
                raw = KEY_FILE.read_bytes().strip()
                if raw:
                    _cached_key = _normalize_key(raw)
                    _cached_source = "file"
                    return _cached_key
            KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
            key = Fernet.generate_key()  # type: ignore[union-attr]
            KEY_FILE.write_bytes(key)
            try:
                os.chmod(KEY_FILE, 0o600)
            except OSError:
                # Windows 上 chmod 基本无效，不视为错误
                pass
            _cached_key = key
            _cached_source = "file:new"
            print(f"[secret] 已生成密钥文件 {KEY_FILE}（备份 data/test.db 时请一并备份它，"
                  f"否则加密的密码无法恢复）")
            return _cached_key
        except Exception as exc:
            print(f"[secret] 无法初始化密钥: {type(exc).__name__}: {exc}")
            return None


def is_encrypted(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt(plain: Any) -> str:
    """加密明文。空值原样返回空串；已加密的原样返回（避免二次加密）。"""
    if plain is None:
        return ""
    text = str(plain)
    if not text.strip():
        return ""
    if is_encrypted(text):
        return text
    if not AVAILABLE:
        return text
    key = _load_key()
    if key is None:
        return text
    token = Fernet(key).encrypt(text.encode("utf-8")).decode("ascii")  # type: ignore[misc]
    return PREFIX + token


def decrypt(value: Any) -> str:
    """解密。非密文（历史明文）原样返回；解不开返回空串并告警一次。"""
    global _warned
    if value is None:
        return ""
    text = str(value)
    if not text:
        return ""
    if not is_encrypted(text):
        # 兼容：yaml 迁移过来的老记录、或直接拿到的明文
        return text
    if not AVAILABLE:
        return ""
    key = _load_key()
    if key is None:
        return ""
    try:
        return Fernet(key).decrypt(text[len(PREFIX):].encode("ascii")).decode("utf-8")  # type: ignore[misc]
    except InvalidToken:
        if not _warned:
            _warned = True
            print("[secret] 有密文无法解密（密钥可能已更换）。相关机位将回落到 "
                  f"config/env 里的公用账号。密钥来源: {key_info().get('source')}")
        return ""
    except Exception as exc:
        if not _warned:
            _warned = True
            print(f"[secret] 解密异常: {type(exc).__name__}: {exc}")
        return ""


def key_info() -> Dict[str, Any]:
    """密钥状态（不含密钥本身），供运维核对两台机器是否同一把钥匙。"""
    key = _load_key()
    if key is None:
        return {"available": False, "source": "none", "fingerprint": "",
                "file": str(KEY_FILE)}
    fp = hashlib.sha256(key).hexdigest()[:12]
    return {
        "available": True,
        "source": _cached_source,
        "fingerprint": fp,
        "file": str(KEY_FILE),
        "env": bool((os.environ.get(KEY_ENV) or "").strip()),
    }


def reset_cache() -> None:
    """测试用：清掉缓存的密钥。"""
    global _cached_key, _cached_source, _warned
    with _lock:
        _cached_key = None
        _cached_source = ""
        _warned = False


if __name__ == "__main__":
    print("key_info:", key_info())
    demo = "P@ssw0rd-测试"
    enc = encrypt(demo)
    print("加密:", enc[:40] + "…")
    print("解密:", decrypt(enc), "| 明文直通:", decrypt("plain"))
