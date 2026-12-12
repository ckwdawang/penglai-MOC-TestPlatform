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
# DB_PATH 直接取库里解析后的路径，保证 token 文件跟着库走（换 DB_PATH 时不会串）
from db import DB_PATH as _DB_PATH

SESSION_COOKIE = "moc_sid"
#: 会话默认有效期（小时）
SESSION_TTL_HOURS = int((os.environ.get("SESSION_TTL_HOURS") or "8").strip() or 8)
#: 密码错误允许次数 / 锁定时长
MAX_LOGIN_FAILS = int((os.environ.get("MAX_LOGIN_FAILS") or "5").strip() or 5)
LOCK_MINUTES = int((os.environ.get("LOGIN_LOCK_MINUTES") or "10").strip() or 10)

#: 角色定义。权限是包含关系：owner ⊃ admin ⊃ operator ⊃ viewer。
#:
#:   owner    平台开发者  —— 全部权限，只能从服务器 CLI 创建
#:   admin    现场运维    —— 管理下级账号、改配置、跑测试
#:   operator 工程师      —— 能跑测试、能看配置，但配置**只读**（后端拒绝写）
#:   viewer   操作员      —— 只看阶段/进度/机台状态与日志报告
#:
#: 注意：viewer 这个值**不改名**（库里已有账号），只在界面上显示为「操作员」。
#: 角色值一旦改，历史 runs.operator、审计记录、外部脚本都会对不上。
ROLES = ("owner", "admin", "operator", "viewer")
#: 允许发起测试 / 停止 / 续跑的角色（**单台页**用）
CAN_RUN = ("owner", "admin", "operator")
#: 允许改配置（机位/机架/阶段）、管账号、导密钥的角色（= 历史 CAN_ADMIN）
CAN_ADMIN = ("owner", "admin")
#: 允许看**机台/机位配置详情**的角色：IP、凭据引用、station 绑定关系。
#: 工程师（operator）**刻意不在内** —— 他跑测试用不到 IP，看到就是多一份泄露面，
#: 而且现场最容易发生的误操作就是"工程师顺手把某台的 IP 改了"。
CAN_VIEW_STATION = ("owner", "admin")
#: 允许看**测试方案**（套件 / 测试项）的角色。工程师要发起测试，必须能选套件。
CAN_VIEW_PLAN = ("owner", "admin", "operator")
#: 允许在**槽位看板**上操作（整批提交 / 扫码投入 / 全选清空）。
#: 看板是"老化架整批上架"的操作台，误点一次就是 40 台一起开跑，
#: 所以和"单台发起测试"分开授权：工程师可单台跑，不能在看板整批下指令。
CAN_BOARD = ("owner", "admin")
#: 允许建/改 admin 级账号的角色（只有开发者，防止 admin 自我提权）
CAN_CREATE_ADMIN = ("owner",)
#: 每个角色能创建/管理的最高角色（管理半径：只能管比自己低的或同级的下级）
MANAGEABLE = {
    # owner 的半径含 owner 自己这一级：网页上可以新建/改/删其它 owner 账号。
    # 仍然**不能操作自己**（见 can_manage 第 1 条）—— 这条是防自锁的底线。
    "owner": ("owner", "admin", "operator", "viewer"),
    # admin 的半径**不含 owner 与 admin**：同级与上级都管不了，
    # 否则拿到 admin 的人可以给自己提权，分级失效。
    "admin": ("operator", "viewer"),
    "operator": (),
    "viewer": (),
}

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

#: 账号与配置变更审计。谁、对谁、做了什么、什么时候、从哪来。
#: 只追加不修改——审计表能改就等于没有审计。
CREATE_AUDIT = """
CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    actor      TEXT NOT NULL,
    actor_role TEXT,
    action     TEXT NOT NULL,
    target     TEXT,
    detail     TEXT,
    ip         TEXT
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
        conn.execute(CREATE_AUDIT)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_log(actor)")
        for sql in INDEX_SQL:
            conn.execute(sql)


# ============================ 审计 ============================

def audit(action: str, actor: str = "", actor_role: str = "",
          target: str = "", detail: str = "", ip: str = "") -> None:
    """写一条审计。**绝不因审计失败影响主流程**——审计是旁路，不是关键路径。

    曾经考虑过"审计写不进去就拒绝操作"，但那等于把一个日志表变成可用性单点：
    表锁一下，全平台不能建号。这里选择丢审计不丢功能，失败只打印告警。
    """
    try:
        with get_conn(write=True) as conn:
            conn.execute(
                "INSERT INTO audit_log (ts, actor, actor_role, action, target, detail, ip)"
                " VALUES (?,?,?,?,?,?,?)",
                (now_str(), actor or "-", actor_role or "", action,
                 target or "", (detail or "")[:500], (ip or "")[:64]),
            )
    except Exception as exc:      # noqa: BLE001 — 审计失败不能挡住业务
        print(f"[auth] 审计写入失败（已忽略）: {type(exc).__name__}: {exc}")


def list_audit(limit: int = 100, target: str = "",
               actor: str = "") -> List[Dict[str, Any]]:
    sql = "SELECT * FROM audit_log"
    cond, args = [], []
    if target:
        cond.append("target = ?")
        args.append(target)
    if actor:
        cond.append("actor = ?")
        args.append(actor)
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(max(1, min(int(limit or 100), 500)))
    with get_conn() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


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


def count_owners(exclude: str = "") -> int:
    """统计 owner 数量（可排除某个用户名），用于"不能删最后一个 owner"的保护。"""
    with get_conn() as conn:
        if exclude:
            row = conn.execute(
                "SELECT COUNT(1) AS c FROM users WHERE role = 'owner' AND username <> ?",
                (exclude,)).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(1) AS c FROM users WHERE role = 'owner'").fetchone()
    return int(row["c"]) if row else 0


def delete_user(username: str) -> bool:
    """**物理删除**账号 + 全部会话。

    用户明确要求"数据库清除"，所以这里不留软删除痕迹。代价必须说清楚：

    - 历史 `runs.operator` 存的是用户名**字符串**，删账号后那些记录仍显示这个名字，
      但再点进"按操作人筛选"就找不到对应账号了（记录不会消失，只是失去身份）
    - 同一个用户名重建后，新旧历史会混在同一串名字下 —— 统计分不清谁是谁

    所以只用于"建错了 / 人员已离职且不再追溯"的场景；单纯停用请用 set_enabled。
    """
    with get_conn(write=True) as conn:
        row = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
        cur = conn.execute("DELETE FROM users WHERE username = ?", (username,))
        return bool(cur.rowcount)


def set_role(username: str, role: str) -> bool:
    """改角色。改完**踢掉该账号所有会话** —— 权限变了还留着旧会话，
    等于降级要等 8 小时才生效（他手里的 Cookie 仍是旧角色的权限快照？不是，
    角色是每次请求实时查库的，所以不踢也不会越权；但前端缓存的 role 会显示旧的，
    表现为"页面还是管理员按钮、点了却 403"，很难解释，所以直接踢下线）。
    """
    if role not in ROLES:
        raise AuthError(f"role 非法，可选 {ROLES}")
    with get_conn(write=True) as conn:
        cur = conn.execute("UPDATE users SET role = ? WHERE username = ?",
                           (role, username))
        if cur.rowcount:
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
        print("[auth] 重置方式: py -3.9 auth.py init-cli-token 取 token 后")
        print("[auth]            py -3.9 auth.py reset-password --name admin --token <token>")
    print("=" * 66)
    return generated


def can_run(user: Optional[Dict[str, Any]]) -> bool:
    """能发起/停止测试：owner / admin / operator（工程师）。"""
    return bool(user) and user.get("role") in CAN_RUN


def can_admin(user: Optional[Dict[str, Any]]) -> bool:
    """能改配置：owner / admin。operator 只是能看，改一律拒绝。"""
    return bool(user) and user.get("role") in CAN_ADMIN


def can_view_station(user: Optional[Dict[str, Any]]) -> bool:
    """能看机位/机台配置详情（IP、凭据引用、station 绑定）。"""
    return bool(user) and user.get("role") in CAN_VIEW_STATION


def can_view_plan(user: Optional[Dict[str, Any]]) -> bool:
    """能看测试方案（套件 / 测试项）。"""
    return bool(user) and user.get("role") in CAN_VIEW_PLAN


def can_board(user: Optional[Dict[str, Any]]) -> bool:
    """能在槽位看板上操作（整批提交 / 扫码投入）。"""
    return bool(user) and user.get("role") in CAN_BOARD


def can_create_admin(user: Optional[Dict[str, Any]]) -> bool:
    """能创建/改动 admin 级账号。只有 owner —— 否则 admin 可以给自己提权。"""
    return bool(user) and user.get("role") in CAN_CREATE_ADMIN


def manageable_roles(user: Optional[Dict[str, Any]]) -> Tuple[str, ...]:
    """该用户能管理的角色集合（不含 owner，owner 永远只能 CLI 创建）。"""
    if not user:
        return ()
    return MANAGEABLE.get(user.get("role") or "", ())


def can_manage(user: Optional[Dict[str, Any]], target_role: str,
               new_role: Optional[str] = None, target_name: str = "") -> bool:
    """能否管理目标账号。

    规则（都写成显式判断，不靠"看起来对"）：
    1. 不能操作自己 —— 否则 admin 可把自己降级后锁死全站，或越权改自己角色
    2. 目标角色必须在自己的管理半径内（admin 管不了 admin）
    3. 若改角色，**新角色**也必须在管理半径内（admin 不能把人升成 admin）
    4. **owner 级账号只能由 owner 管理** —— 见 2026-12-12 调整

    第 4 条的历史：最初写的是"owner 永不被 Web 管理"，理由是防 admin 自我提权。
    但那条规则过头了：连 owner 自己都改不了别的 owner，只能去服务器敲命令。
    现在改为"只有 owner 能管 owner"，防提权的目的不变（admin 的半径里没有
    owner 这一级），owner 的日常运维也不必回到 CLI。
    """
    if not user:
        return False
    if target_name and target_name == user.get("username"):
        return False
    if target_role == "owner" or (new_role and new_role == "owner"):
        # 只有 owner 能碰 owner 级账号；admin/operator/viewer 一律拒绝
        if user.get("role") != "owner":
            return False
    allowed = manageable_roles(user)
    if target_role not in allowed:
        return False
    if new_role and new_role not in allowed:
        return False
    return True


# ============================ CLI 本地建号令牌 ============================
#
# 账号创建的正规入口是网页（/web/users.html）。CLI 只作为**断网/救急**通道，
# 因此要求 Owner 在本机先初始化一枚 token，之后每次写操作都要带上它。
#
# 这类"本机凭据"防的不是远程攻击者（能登服务器就已经是 root 级权限了），
# 防的是"在产线机器上顺手敲一条 create-user 就把人加成了 admin"。
# 所以 token 不写进命令行历史（支持环境变量），文件权限 0600，且不进版本库。

CLI_TOKEN_ENV = "MOC_CLI_TOKEN"
#: token 文件与库同目录 —— 换 DB_PATH 时 token 也跟着换，不会串到另一个库里
CLI_TOKEN_FILE = _DB_PATH.parent / ".cli_token"


def cli_token_file() -> str:
    return str(CLI_TOKEN_FILE)


def read_cli_token() -> Optional[str]:
    try:
        if not CLI_TOKEN_FILE.exists():
            return None
        txt = CLI_TOKEN_FILE.read_text(encoding="utf-8").strip()
        return txt or None
    except Exception:
        return None


def init_cli_token(force: bool = False) -> Tuple[str, bool]:
    """生成 CLI token。返回 (token, 是否新生成)。

    已存在且不是 force 时**原样返回旧值**——不重写。否则运维执行一次
    init 就会把现场正在用的 token 废掉，人会以为"命令敲错了"。
    """
    old = read_cli_token()
    if old and not force:
        return old, False
    token = secrets.token_urlsafe(24)
    CLI_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    CLI_TOKEN_FILE.write_text(token + "\n", encoding="utf-8")
    try:
        os.chmod(CLI_TOKEN_FILE, 0o600)      # POSIX 生效；Windows 上是空操作
    except Exception:
        pass
    return token, True


def check_cli_token(token: str) -> Tuple[bool, str]:
    """校验 CLI token。返回 (是否通过, 原因)。"""
    real = read_cli_token()
    if real is None:
        # 首次引导：库里还没有任何 owner，允许建第一个账号（与 bootstrap_admin 同性质）
        with get_conn() as conn:
            row = conn.execute(
                "SELECT COUNT(1) AS c FROM users WHERE role = 'owner'").fetchone()
        if not row or int(row["c"]) == 0:
            return True, "首次引导（尚无 owner 账号）"
        return False, ("本机未初始化 CLI token，请先执行："
                       "py -3.9 auth.py init-cli-token")
    given = (token or "").strip()
    if not given:
        return False, f"需要 --token 或环境变量 {CLI_TOKEN_ENV}"
    if not hmac.compare_digest(given, real):
        return False, "CLI token 不正确"
    return True, "ok"


# ============================ CLI ============================

#: 需要 token 的子命令（list / init-cli-token 是只读或生成动作，不需要）
CLI_WRITE_CMDS = ("create-user", "reset-password", "disable", "enable")

ROLE_LABEL = {
    "owner": "开发者",
    "admin": "现场运维",
    "operator": "工程师",
    "viewer": "操作员",
}


def _cli() -> int:
    import argparse
    import getpass

    init_auth_db()
    ap = argparse.ArgumentParser(
        description="蓬莱测试平台账号管理（CLI 仅作救急通道，日常请用网页）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="列出账号（只读，不需要 token）")
    sub.add_parser("init-cli-token", help="初始化本机 CLI token（已存在则不覆盖）")
    sub.add_parser("reset-cli-token", help="重置本机 CLI token（旧 token 立即失效）")
    p = sub.add_parser("audit", help="查看最近操作审计")
    p.add_argument("--limit", type=int, default=30)

    p = sub.add_parser("create-user", help="新建账号")
    p.add_argument("--name", required=True)
    p.add_argument("--role", default="operator", choices=ROLES)
    p.add_argument("--password", help="不填则交互输入")
    p.add_argument("--token", help=f"CLI token（也可用环境变量 {CLI_TOKEN_ENV}）")
    p = sub.add_parser("reset-password", help="重置密码")
    p.add_argument("--name", required=True)
    p.add_argument("--password")
    p.add_argument("--token")
    for c in ("disable", "enable"):
        p = sub.add_parser(c, help=f"{c} 账号")
        p.add_argument("--name", required=True)
        p.add_argument("--token")

    args = ap.parse_args()

    if args.cmd == "list":
        rows = list_users()
        if not rows:
            print("  （暂无账号）")
            return 0
        print(f"  {'用户名':<16}{'角色':<10}{'定位':<10}{'状态':<8}{'最近登录':<22}")
        for u in rows:
            print(f"  {u['username']:<16}{u['role']:<10}"
                  f"{ROLE_LABEL.get(u['role'], '-'):<10}"
                  f"{'启用' if u['enabled'] else '禁用':<8}"
                  f"{u.get('last_login_at') or '-':<22}")
        return 0

    if args.cmd == "init-cli-token":
        tok, created = init_cli_token()
        if created:
            print(f"  已生成 CLI token（只显示这一次，请妥善保存）:\n  {tok}")
        else:
            print(f"  已存在 CLI token（未覆盖）:\n  {tok}")
        print(f"  文件: {cli_token_file()}  （已加入 .gitignore，勿提交）")
        print(f"  用法: py -3.9 auth.py create-user --name X --token <token>")
        return 0

    if args.cmd == "reset-cli-token":
        tok, _ = init_cli_token(force=True)
        print(f"  已重置 CLI token（旧 token 立即失效）:\n  {tok}")
        return 0

    if args.cmd == "audit":
        rows = list_audit(limit=args.limit)
        if not rows:
            print("  （暂无审计记录）")
            return 0
        for r in rows:
            print(f"  {r['ts']}  {r['actor']}({r['actor_role']}) "
                  f"{r['action']} {r.get('target') or ''} {r.get('detail') or ''}")
        return 0

    # ---- 以下都是写操作，必须先过 token ----
    if args.cmd in CLI_WRITE_CMDS:
        ok, why = check_cli_token(
            getattr(args, "token", "") or os.environ.get(CLI_TOKEN_ENV, ""))
        if not ok:
            print(f"  拒绝执行：{why}")
            return 2
        if why != "ok":
            print(f"  提示：{why}")

    if args.cmd == "create-user":
        pwd = args.password or getpass.getpass("密码: ")
        u = create_user(args.name, pwd, args.role)
        audit("user.create", actor="cli", actor_role="local",
              target=u["username"], detail=f"role={u['role']} via CLI", ip="local")
        print(f"  已创建: {u['username']} ({u['role']} / {ROLE_LABEL.get(u['role'], '-')})")
        return 0

    if args.cmd == "reset-password":
        pwd = args.password or getpass.getpass("新密码: ")
        ok = set_password(args.name, pwd)
        if ok:
            audit("user.reset_password", actor="cli", actor_role="local",
                  target=args.name, detail="via CLI", ip="local")
        print("  已重置" if ok else f"  账号不存在: {args.name}")
        return 0 if ok else 1

    if args.cmd in ("disable", "enable"):
        ok = set_enabled(args.name, args.cmd == "enable")
        if ok:
            audit(f"user.{args.cmd}", actor="cli", actor_role="local",
                  target=args.name, detail="via CLI", ip="local")
        print(f"  已{args.cmd}" if ok else f"  账号不存在: {args.name}")
        return 0 if ok else 1

    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
