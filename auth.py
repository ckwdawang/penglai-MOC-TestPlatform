#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
内网鉴权：账号 + 会话

设计取舍（都是刻意的）：
  - **不做自助注册**：账号是受控资产，由管理员预置（CLI 或 admin 页面）。
  - **用服务端 Session + HttpOnly Cookie，不用 JWT/Bearer**：
    前端的 EventSource（SSE 实时日志）无法自定义请求头，Bearer 会让日志流 401；
    换成 URL 带 token 又会泄漏进浏览器历史。Cookie 同源自动携带，SSE 零改动。
    另外单机服务需要"立刻踢人"，服务端 session 天然支持，JWT 反而要维护黑名单。
  - **密码哈希用标准库 hashlib.scrypt**，不引入 bcrypt/passlib。
    （bcrypt 虽在环境里，但那是 paramiko 的传递依赖，不能当自己的依赖用。）
  - 会话过期采用滑动窗口：剩余不足一半 TTL 时自动续期，避免跑到一半被踢。

命令行：
  py -3.9 auth.py list
  py -3.9 auth.py create-user --name zhangsan --role operator
  py -3.9 auth.py create-user --name dev --role owner     # 平台开发者，全权限
  py -3.9 auth.py reset-password --name zhangsan
  py -3.9 auth.py disable --name zhangsan
  py -3.9 auth.py enable  --name zhangsan
"""

import hashlib
import hmac
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from db import get_conn, now_str

SESSION_COOKIE = "moc_sid"
#: 会话默认有效期（小时）
SESSION_TTL_HOURS = int((os.environ.get("SESSION_TTL_HOURS") or "8").strip() or 8)
#: 密码错误允许次数 / 锁定时长
MAX_LOGIN_FAILS = int((os.environ.get("MAX_LOGIN_FAILS") or "5").strip() or 5)
LOCK_MINUTES = int((os.environ.get("LOGIN_LOCK_MINUTES") or "10").strip() or 10)

#: 角色定义。owner = 平台开发者，权限最高（给维护平台本身的账号用）。
#: 权限是包含关系：owner ⊃ admin ⊃ operator ⊃ viewer。
ROLES = ("owner", "admin", "operator", "viewer")
#: 允许发起测试的角色
CAN_RUN = ("owner", "admin", "operator")
#: 允许改配置/管用户的角色
CAN_ADMIN = ("owner", "admin")

#: scrypt 参数（约 50~100ms/次，内网够用且不拖慢登录）
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _SCRYPT_LEN = 16384, 8, 1, 32

CREATE_USERS = """
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    username      TEXT UNIQUE NOT NULL,
    pwd_hash      TEXT NOT NULL,
    pwd_salt      TEXT NOT NULL,
    role          TEXT NOT NULL,
    enabled       INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT,
    last_login_at TEXT
)
"""

CREATE_SESSIONS = """
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    ip         TEXT,
    user_agent TEXT
)
"""

INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_exp  ON sessions(expires_at)",
)

#: 登录失败计数（进程内，够用；重启清零可接受）
_fail_lock = threading.Lock()
_fails: Dict[str, Dict[str, float]] = {}


class AuthError(ValueError):
    """账号相关错误（建号失败、用户名重复等）。"""


# ============================ 建表 ============================

def init_auth_db() -> None:
    with get_conn(write=True) as conn:
        conn.execute(CREATE_USERS)
        conn.execute(CREATE_SESSIONS)
        for sql in INDEX_SQL:
            conn.execute(sql)


# ============================ 密码 ============================

def _hash_password(password: str, salt_hex: Optional[str] = None) -> Tuple[str, str]:
    if not password:
        raise AuthError("密码不能为空")
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt,
                        n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_SCRYPT_LEN)
    return dk.hex(), salt.hex()


def verify_password(password: str, pwd_hash: str, pwd_salt: str) -> bool:
    try:
        dk, _ = _hash_password(password, pwd_salt)
    except Exception:
        return False
    return hmac.compare_digest(dk, pwd_hash)


# ============================ 账号 ============================

def _user_row_to_dict(row: Any) -> Dict[str, Any]:
    d = dict(row)
    d.pop("pwd_hash", None)
    d.pop("pwd_salt", None)
    d["enabled"] = bool(d.get("enabled"))
    return d


def create_user(username: str, password: str, role: str = "operator") -> Dict[str, Any]:
    username = (username or "").strip()
    if not username:
        raise AuthError("用户名不能为空")
    if not (2 <= len(username) <= 32):
        raise AuthError("用户名长度需在 2~32 之间")
    if role not in ROLES:
        raise AuthError(f"role 非法，可选 {ROLES}")

    pwd_hash, salt = _hash_password(password)
    uid = secrets.token_hex(8)
    try:
        with get_conn(write=True) as conn:
            conn.execute(
                "INSERT INTO users (id, username, pwd_hash, pwd_salt, role, enabled,"
                " created_at, last_login_at) VALUES (?,?,?,?,?,1,?,NULL)",
                (uid, username, pwd_hash, salt, role, now_str()),
            )
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            raise AuthError(f"用户名已存在: {username}")
        raise
    return get_user_by_name(username)  # type: ignore[return-value]


def get_user_by_name(username: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    return _user_row_to_dict(row) if row else None


def list_users() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at").fetchall()
    return [_user_row_to_dict(r) for r in rows]


def count_users() -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(1) AS c FROM users").fetchone()
    return int(row["c"]) if row else 0


def set_password(username: str, password: str) -> bool:
    pwd_hash, salt = _hash_password(password)
    with get_conn(write=True) as conn:
        cur = conn.execute("UPDATE users SET pwd_hash = ?, pwd_salt = ? WHERE username = ?",
                           (pwd_hash, salt, username))
        if cur.rowcount:
            # 改密后踢掉该用户所有会话
            conn.execute("DELETE FROM sessions WHERE user_id ="
                         " (SELECT id FROM users WHERE username = ?)", (username,))
        return bool(cur.rowcount)


def set_enabled(username: str, enabled: bool) -> bool:
    with get_conn(write=True) as conn:
        cur = conn.execute("UPDATE users SET enabled = ? WHERE username = ?",
                           (1 if enabled else 0, username))
        if cur.rowcount and not enabled:
            conn.execute("DELETE FROM sessions WHERE user_id ="
                         " (SELECT id FROM users WHERE username = ?)", (username,))
        return bool(cur.rowcount)


# ============================ 登录 ============================

def _locked(username: str) -> int:
    """返回还需锁定多少秒（0 表示未锁）。"""
    with _fail_lock:
        rec = _fails.get(username)
        if not rec:
            return 0
        remain = int(rec.get("until", 0) - time.time())
        if remain > 0:
            return remain
        if rec.get("until"):
            _fails.pop(username, None)
        return 0


def _note_fail(username: str) -> None:
    with _fail_lock:
        rec = _fails.setdefault(username, {"count": 0, "until": 0})
        rec["count"] = rec.get("count", 0) + 1
        if rec["count"] >= MAX_LOGIN_FAILS:
            rec["until"] = time.time() + LOCK_MINUTES * 60
            rec["count"] = 0


def _clear_fail(username: str) -> None:
    with _fail_lock:
        _fails.pop(username, None)


def authenticate(username: str, password: str) -> Dict[str, Any]:
    """校验账号密码。失败抛 AuthError（文案对外统一，不区分"用户不存在/密码错"）。"""
    username = (username or "").strip()
    remain = _locked(username)
    if remain > 0:
        raise AuthError(f"密码错误次数过多，请 {remain // 60 + 1} 分钟后再试")

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if row is None or not verify_password(password or "", row["pwd_hash"], row["pwd_salt"]):
        _note_fail(username)
        raise AuthError("用户名或密码错误")
    if not row["enabled"]:
        raise AuthError("该账号已被禁用，请联系管理员")

    _clear_fail(username)
    with get_conn(write=True) as conn:
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_str(), row["id"]))
    return _user_row_to_dict(row)


# ============================ 会话 ============================

def create_session(user_id: str, ip: str = "", user_agent: str = "") -> str:
    sid = secrets.token_urlsafe(32)
    now = int(time.time())
    with get_conn(write=True) as conn:
        conn.execute(
            "INSERT INTO sessions (id, user_id, created_at, expires_at, ip, user_agent)"
            " VALUES (?,?,?,?,?,?)",
            (sid, user_id, now, now + SESSION_TTL_HOURS * 3600,
             (ip or "")[:64], (user_agent or "")[:200]),
        )
    return sid


def resolve_session(sid: Optional[str]) -> Optional[Dict[str, Any]]:
    """按 session id 取当前用户；过期/账号被禁用则返回 None。

    滑动续期：剩余不足一半 TTL 时自动延到完整 TTL，避免跑到一半被踢下线。
    """
    if not sid:
        return None
    now = int(time.time())
    with get_conn() as conn:
        row = conn.execute(
            "SELECT s.id AS sid, s.expires_at, u.* FROM sessions s"
            " JOIN users u ON u.id = s.user_id WHERE s.id = ?",
            (sid,),
        ).fetchone()
    if row is None:
        return None
    if row["expires_at"] <= now:
        delete_session(sid)
        return None
    if not row["enabled"]:
        delete_session(sid)
        return None

    if row["expires_at"] - now < SESSION_TTL_HOURS * 3600 // 2:
        with get_conn(write=True) as conn:
            conn.execute("UPDATE sessions SET expires_at = ? WHERE id = ?",
                         (now + SESSION_TTL_HOURS * 3600, sid))

    user = _user_row_to_dict(row)
    user["session_id"] = sid
    return user


def delete_session(sid: Optional[str]) -> None:
    if not sid:
        return
    with get_conn(write=True) as conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))


def purge_expired_sessions() -> int:
    with get_conn(write=True) as conn:
        cur = conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (int(time.time()),))
        return cur.rowcount


def session_ttl_seconds() -> int:
    return SESSION_TTL_HOURS * 3600


# ============================ 首次启动 ============================

def bootstrap_admin() -> Optional[str]:
    """没有任何账号时创建首个管理员。

    优先用环境变量 API_ADMIN_USER / API_ADMIN_PASSWORD；
    都没配就生成一个随机密码并**在控制台打印一次**（不写日志、不落盘明文）。
    返回"新建的密码"（仅当随机生成时），供启动日志提示。
    """
    if count_users() > 0:
        return None

    name = (os.environ.get("API_ADMIN_USER") or "").strip() or "admin"
    pwd = (os.environ.get("API_ADMIN_PASSWORD") or "").strip()
    generated = None
    if not pwd:
        pwd = secrets.token_urlsafe(12)
        generated = pwd
    create_user(name, pwd, role="admin")
    print("=" * 66)
    print(f"[auth] 已创建初始管理员账号: {name}")
    if generated:
        print(f"[auth] 随机密码（只显示这一次，请立即修改）: {generated}")
        print("[auth] 重置方式: py -3.9 auth.py reset-password --name admin")
    print("=" * 66)
    return generated


def can_run(user: Optional[Dict[str, Any]]) -> bool:
    return bool(user) and user.get("role") in CAN_RUN


def can_admin(user: Optional[Dict[str, Any]]) -> bool:
    return bool(user) and user.get("role") in CAN_ADMIN


# ============================ CLI ============================

def _cli() -> int:
    import argparse
    import getpass

    init_auth_db()
    ap = argparse.ArgumentParser(description="MOC 测试平台账号管理")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list", help="列出账号")
    p = sub.add_parser("create-user", help="新建账号")
    p.add_argument("--name", required=True)
    p.add_argument("--role", default="operator", choices=ROLES)
    p.add_argument("--password", help="不填则交互输入")
    p = sub.add_parser("reset-password", help="重置密码")
    p.add_argument("--name", required=True)
    p.add_argument("--password")
    for c in ("disable", "enable"):
        p = sub.add_parser(c, help=f"{c} 账号")
        p.add_argument("--name", required=True)

    args = ap.parse_args()

    if args.cmd == "list":
        rows = list_users()
        if not rows:
            print("  （暂无账号）")
            return 0
        print(f"  {'用户名':<16}{'角色':<10}{'状态':<8}{'最近登录':<22}")
        for u in rows:
            print(f"  {u['username']:<16}{u['role']:<10}"
                  f"{'启用' if u['enabled'] else '禁用':<8}{u.get('last_login_at') or '-':<22}")
        return 0

    if args.cmd == "create-user":
        pwd = args.password or getpass.getpass("密码: ")
        u = create_user(args.name, pwd, args.role)
        print(f"  已创建: {u['username']} ({u['role']})")
        return 0

    if args.cmd == "reset-password":
        pwd = args.password or getpass.getpass("新密码: ")
        ok = set_password(args.name, pwd)
        print("  已重置" if ok else f"  账号不存在: {args.name}")
        return 0 if ok else 1

    if args.cmd in ("disable", "enable"):
        ok = set_enabled(args.name, args.cmd == "enable")
        print(f"  已{args.cmd}" if ok else f"  账号不存在: {args.name}")
        return 0 if ok else 1

    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
