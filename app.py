#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FastAPI 服务层

端点：
  GET  /api/tests                     列出已注册测试项
  POST /api/tasks                     提交任务（立即返回 task_id）
  GET  /api/tasks                     历史任务列表（test_id / status / limit / offset）
  GET  /api/tasks/{task_id}           查询任务状态与结果
  GET  /api/tasks/{task_id}/logs      增量拉取日志（?offset=N）
  GET  /health                        健康检查（Docker healthcheck 用）

设计：
  - 所有业务在同步 def 端点里跑，由 FastAPI 放进线程池，避免阻塞事件循环。
  - 异常统一转成 {"detail": {"code", "message"}}，绝不把堆栈或内部细节返回给客户端。
  - 日志接口按**字节偏移**增量读取，offset 即上一次返回的 next_offset。
"""

import json
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import auth
import dut_store
import log_decode
import log_retention
import lot_orchestrator
import lots
import planner
import profiles
import run_items
import run_manager
import runs
import secret
from db import (DB_PATH, count_tasks, get_task, init_db, list_tasks,
                reset_incomplete_tasks)
from executor import (DEFAULT_ENV, MAX_WORKERS, TASK_TIMEOUT_DEFAULT,
                      get_executor, pool_stats, shutdown_executor, submit_task,
                      task_log_path)
from models import TaskStatus, is_terminal
from tests_registry import list_tests

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
#: 机台配置目录（通用产测平台 P1 起）。机位档案的 station 字段指向这里的 <id>.yaml
STATIONS_DIR = BASE_DIR / "config" / "stations"

_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9\-.]{0,253})$")


# ============================ 生命周期 ============================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动：建表 → 纠正遗留任务 → 预热线程池；停机：关闭线程池与在跑 run。"""
    path = init_db()
    runs.init_runs_db()
    run_items.init_run_items_db()
    lots.init_lots_db()
    auth.init_auth_db()
    # 机位档案：从 config/dut_profiles/*.yaml 迁到数据库（只在库为空时自动跑一次）
    dut_store.init_dut_db()
    profiles.migrate_if_empty(
        operator="migrate")
    _ki = secret.key_info()
    if _ki.get("available"):
        print(f"[api] 机位密码加密已启用（来源 {_ki['source']}，指纹 {_ki['fingerprint']}）")
    else:
        print("[api] 警告：密码加密不可用，os_pass 将以明文存库")
    auth.purge_expired_sessions()
    auth.bootstrap_admin()
    reset = reset_incomplete_tasks()
    run_recover = run_manager.recover()
    get_executor()
    run_manager.get_pool()
    print(f"[api] DB={path}  MAX_WORKERS={MAX_WORKERS}  "
          f"DEFAULT_ENV={DEFAULT_ENV}  TASK_TIMEOUT_DEFAULT={TASK_TIMEOUT_DEFAULT}  "
          f"MAX_CONCURRENT_RUNS={run_manager.MAX_CONCURRENT_RUNS}")
    if reset:
        print(f"[api] 已纠正 {reset} 条遗留的未完成任务（running/pending -> error）")
    if run_recover.get("recovered"):
        print(f"[api] 已纠正 {run_recover['recovered']} 条遗留的未完成 run")
    # 批次阶段编排：FCT 全批结束后自动挑合格机位进 KK
    lot_orchestrator.start()
    # 日志保留：按天数清理过期轮次（40 台 × 5.9MB/批，不清理会吃满磁盘）
    log_retention.start()
    yield
    lot_orchestrator.stop()
    log_retention.stop()
    run_manager.shutdown(wait=False)
    shutdown_executor(wait=False)


app = FastAPI(
    title="MOC 测试平台 API",
    version="1.0.0",
    description="FCT 测试项异步执行服务（SQLite 存储 + 子进程隔离）",
    lifespan=lifespan,
)

# web 前端（纯静态，无构建工具）
if WEB_DIR.exists():
    app.mount("/web", StaticFiles(directory=str(WEB_DIR), html=True), name="web")


# ==================== 鉴权中间件 ====================

#: 无需登录即可访问的路径
#: - /health：给 Docker healthcheck 用
#: - /api/auth/login：登录本身
#: - /web/*：静态页面/JS/CSS（不含数据；未登录时页面内的接口调用会 401 并跳登录页）
PUBLIC_EXACT = {"/health", "/api/auth/login"}


def _current_user(request: Request) -> Optional[Dict[str, Any]]:
    return getattr(request.state, "user", None)


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/web"):
        resp = await call_next(request)
        # 前端资源必须每次向服务器校验，不能用启发式缓存。
        # 起因（2026-11-28 实际故障）：前端从"每页各自实现"改成共用 common.js 后，
        # 浏览器拿旧的 app.js（内含 const $）配新的 common.js（也声明 const $），
        # 两个脚本一冲突就 SyntaxError，整个 app.js 不执行 ——
        # 表现为页面框架还在、但套件下拉框/机位列表/历史记录全空。
        # no-cache 不是"不缓存"，而是"每次带 ETag 来问"，内容没变仍是 304，
        # 既有正确性又不浪费带宽。
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        return resp
    if path in PUBLIC_EXACT:
        return await call_next(request)

    user = auth.resolve_session(request.cookies.get(auth.SESSION_COOKIE))
    if user is None:
        return JSONResponse(
            status_code=401,
            content={"detail": {"code": "UNAUTHORIZED", "message": "未登录或登录已过期"}},
        )
    request.state.user = user
    return await call_next(request)


# ============================ 请求/响应模型 ============================

class TaskCreate(BaseModel):
    """提交任务请求体。params 作为 env 覆盖项，例如 {"bmc_ip": "..."}。"""

    test_id: str = Field(..., description="注册表中的 test_id")
    dut_ip: str = Field(..., description="被测机 OS 地址，覆盖 env 的 devices.os.host")
    params: Optional[Dict[str, Any]] = Field(
        default=None, description="可选 env 覆盖项（bmc_ip / os_user / baseline 等）"
    )


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """兜底：任何未捕获异常都返回规范化 JSON，不泄露堆栈。"""
    print(f"[api] 未处理异常 {request.method} {request.url.path}: {type(exc).__name__}: {exc}")
    return JSONResponse(
        status_code=500,
        content={"detail": {"code": "INTERNAL_ERROR", "message": "服务内部错误，详见服务端日志"}},
    )


# ============================ 端点 ============================

@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "db": str(DB_PATH),
        "pool": pool_stats(),
        "runs": run_manager.stats(),
        "max_concurrent_runs": run_manager.MAX_CONCURRENT_RUNS,
        "default_env": DEFAULT_ENV,
        "task_timeout_default": TASK_TIMEOUT_DEFAULT,
    }


@app.get("/api/tests")
def api_list_tests(request: Request) -> Dict[str, Any]:
    """列出已注册测试项（方案信息：工程师及以上可见）。"""
    if not auth.can_view_plan(_current_user(request)):
        raise _err(403, "FORBIDDEN", "操作员只能查看测试进度，不能查看测试配置")
    items = list_tests()
    return {"total": len(items), "tests": items}


@app.post("/api/tasks", status_code=201)
def api_create_task(body: TaskCreate) -> Dict[str, Any]:
    """提交任务。核心约束：立即返回，不等待测试执行。"""
    test_id = (body.test_id or "").strip()
    dut_ip = (body.dut_ip or "").strip()

    if not test_id:
        raise _err(400, "INVALID_TEST_ID", "test_id 不能为空")
    if not dut_ip:
        raise _err(400, "INVALID_DUT_IP", "dut_ip 不能为空")
    if not _HOST_RE.match(dut_ip):
        raise _err(400, "INVALID_DUT_IP", f"dut_ip 格式非法: {dut_ip}")

    try:
        task_id = submit_task(test_id, dut_ip, body.params)
    except KeyError:
        raise _err(400, "TEST_NOT_FOUND", f"测试项未注册: {test_id}")
    except ValueError as exc:
        raise _err(400, "INVALID_PARAM", str(exc))

    return {"task_id": task_id, "status": TaskStatus.PENDING}


@app.get("/api/tasks")
def api_list_tasks(
    test_id: Optional[str] = Query(default=None, description="按测试项过滤"),
    status: Optional[str] = Query(default=None, description="按状态过滤"),
    limit: int = Query(default=20, ge=1, le=200, description="返回条数"),
    offset: int = Query(default=0, ge=0, description="偏移量"),
) -> Dict[str, Any]:
    """历史任务列表，按创建时间倒序。"""
    if status and status not in TaskStatus.ALL:
        raise _err(400, "INVALID_STATUS",
                   f"status 取值非法，可选: {', '.join(TaskStatus.ALL)}")

    tasks = list_tasks(test_id=test_id, status=status, limit=limit, offset=offset)
    total = count_tasks(test_id=test_id, status=status)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "tasks": [t.to_dict() for t in tasks],
    }


@app.get("/api/tasks/{task_id}")
def api_get_task(task_id: str) -> Dict[str, Any]:
    """查询单个任务的状态与结果。"""
    task = get_task(task_id)
    if task is None:
        raise _err(404, "TASK_NOT_FOUND", f"任务不存在: {task_id}")
    data = task.to_dict()
    data["finished"] = is_terminal(task.status)
    return data


@app.get("/api/tasks/{task_id}/logs")
def api_get_logs(
    task_id: str,
    offset: int = Query(default=0, ge=0, description="上次返回的 next_offset"),
) -> Dict[str, Any]:
    """增量拉取任务日志。

    按字节偏移读取：offset 传上一轮的 next_offset 即可只拿到新增内容。
    文件尚未写入时返回空串，next_offset 保持 offset 不变，便于客户端无脑轮询。
    """
    task = get_task(task_id)
    if task is None:
        raise _err(404, "TASK_NOT_FOUND", f"任务不存在: {task_id}")

    path = task_log_path(task_id)
    finished = is_terminal(task.status)

    if not path.exists():
        return {"content": "", "next_offset": offset, "finished": finished}

    size = path.stat().st_size
    if offset >= size:
        return {"content": "", "next_offset": size, "finished": finished}

    with open(path, "rb") as f:
        f.seek(offset)
        chunk = f.read()

    return {
        "content": chunk.decode("utf-8", errors="replace"),
        "next_offset": offset + len(chunk),
        "finished": finished,
    }


# ==================== 整轮测试（runs） ====================

STREAM_MAX_SECONDS = int(os.environ.get("RUN_STREAM_MAX_SECONDS", "7200"))
STREAM_INTERVAL = float(os.environ.get("RUN_STREAM_INTERVAL", "1.0"))


class RunCreate(BaseModel):
    """发起一轮测试：选 DUT + suite + 阶段，可勾选测试项。"""

    dut_id: str = Field(..., description="config/dut_profiles 下的 profile 名")
    suite: Optional[str] = Field(default=None, description="不填则用 profile 的默认 suite")
    sn: Optional[str] = Field(default=None, description="formal 模式必填，会注入 MOC_SN 跳过扫码")
    test_mode: str = Field(default="formal", description="formal | debug")
    stages: Optional[List[str]] = Field(default=None, description="默认 ['fct']，可 ['fct','kk']")
    kk_version: Optional[str] = Field(default=None, description="moc15 | moc20，默认 moc20")
    test_ids: Optional[List[str]] = Field(default=None, description="为空表示跑 testplan 全部启用项")
    operator: Optional[str] = Field(default=None, description="操作人（内网场景仅作记录）")
    skip_env_check: bool = Field(
        default=False,
        description="跳过 FCT 前置环境检查（演示/调试用；结果不代表真实硬件状态）",
    )


def _stage_log_path(run_id: str, stage: str) -> Path:
    """按 run_stages 里登记的相对路径解析出绝对路径。"""
    for st in runs.list_stages(run_id):
        if st.get("stage") == stage and st.get("log_path"):
            return BASE_DIR / st["log_path"]
    return BASE_DIR / "logs" / "runs" / run_id / f"{stage}.log"


def _report_files(report_dir: str) -> List[str]:
    if not report_dir:
        return []
    base = BASE_DIR / report_dir
    if not base.exists() or not base.is_dir():
        return []
    return sorted(p.name for p in base.glob("*.html"))


# 日志解码统一走 log_decode：整块优先严格 UTF-8，失败才逐行兜底。
# 历史版本在这里做"逐行比较汉字个数"的判定，会把 UTF-8 中文按 GBK 误读
# （耗时 -> 鑰楁椂），因为 mojibake 本身也是汉字且字数更多，得分必然反超。
# 判据与实现见 log_decode.py 的模块文档。以下保留原函数名作为薄包装，
# 避免调用点大面积改动。
_strip_ansi = log_decode.strip_ansi
_readability_score = log_decode.readability_score
_decode_line = log_decode.decode_line
_decode_log_chunk = log_decode.decode_chunk


# ==================== 登录 / 登出 ====================

class LoginBody(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def api_login(body: LoginBody, request: Request, response: Response) -> Dict[str, Any]:
    """用户名密码登录，成功后下发 HttpOnly 会话 Cookie。

    失败文案对外统一为"用户名或密码错误"，不区分用户是否存在，避免枚举账号。
    """
    try:
        user = auth.authenticate(body.username, body.password)
    except auth.AuthError as exc:
        raise _err(401, "LOGIN_FAILED", str(exc))

    sid = auth.create_session(
        user["id"],
        ip=(request.client.host if request.client else ""),
        user_agent=request.headers.get("user-agent", ""),
    )
    response.set_cookie(
        auth.SESSION_COOKIE, sid,
        max_age=auth.session_ttl_seconds(),
        httponly=True, samesite="lax", path="/",
    )
    return {
        "user": {"id": user["id"], "username": user["username"], "role": user["role"]},
        "ttl_seconds": auth.session_ttl_seconds(),
    }


@app.post("/api/auth/logout")
def api_logout(request: Request, response: Response) -> Dict[str, Any]:
    auth.delete_session(request.cookies.get(auth.SESSION_COOKIE))
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def api_me(request: Request) -> Dict[str, Any]:
    user = _current_user(request) or {}
    # 只返回前端需要的字段，不外泄 session id / 过期时间等内部信息
    return {
        "user": {
            "id": user.get("id"),
            "username": user.get("username"),
            "role": user.get("role"),
        }
    }


@app.get("/api/suites")
def api_suites(request: Request) -> Dict[str, Any]:
    """可选 suite 列表（排除临时 suite）。属于方案信息，工程师及以上可见。"""
    if not auth.can_view_plan(_current_user(request)):
        raise _err(403, "FORBIDDEN", "操作员只能查看测试进度，不能查看测试配置")
    items = planner.list_suites()
    return {"total": len(items), "suites": items}


@app.get("/api/plan")
def api_plan(request: Request,
             suite: str = Query(..., description="suite 名，如 v2.0")) -> Dict[str, Any]:
    """该 suite 的 testplan 测试项清单（供勾选）。工程师及以上可见。"""
    if not auth.can_view_plan(_current_user(request)):
        raise _err(403, "FORBIDDEN", "操作员只能查看测试进度，不能查看测试配置")
    try:
        items = planner.list_plan_options(suite)
    except planner.PlanError as exc:
        raise _err(400, "PLAN_NOT_FOUND", str(exc))
    return {
        "suite": suite,
        "total": len(items),
        "enabled": sum(1 for i in items if i["enabled"]),
        "tests": items,
    }


#: viewer（操作员）只能看机位状态，看不到地址/凭据/备注等配置细节。
#: 字段白名单而不是黑名单：以后新增字段默认不外露，漏改的代价从"泄露"变成"少显示"。
VIEWER_DUT_FIELDS = ("dut_id", "name", "suite", "slot_code", "enabled",
                     "busy", "active_run", "active_status", "retired")


@app.get("/api/duts")
def api_duts(request: Request,
             include_retired: bool = Query(False, description="是否包含已退役机位")
             ) -> Dict[str, Any]:
    """机位列表 + 当前占用情况。密码字段绝不返回。

    viewer 拿到的是精简版（只有状态），operator 及以上才是完整配置。
    """
    items = profiles.list_profiles(include_retired=include_retired)
    for item in items:
        if item.get("retired"):
            item["busy"] = False
            item["active_run"] = None
            item["active_status"] = None
            continue
        active = runs.get_active_run(os_ip=item["os_ip"]) if item["os_ip"] else None
        item["busy"] = bool(active)
        item["active_run"] = active["id"] if active else None
        item["active_status"] = active["status"] if active else None

    if not auth.can_view_station(_current_user(request)):
        items = [{k: it.get(k) for k in VIEWER_DUT_FIELDS} for it in items]
        return {"total": len(items), "duts": items,
                "rack": dut_store.get_settings(), "redacted": True}
    return {"total": len(items), "duts": items,
            "rack": dut_store.get_settings()}


# ==================== 机位配置（DUT 档案 CRUD） ====================
#
# 数据落在 SQLite（dut_store.py），config/dut_profiles/*.yaml 只作为导入/导出源，
# 运行时不读 —— 两套真相迟早不一致，那种 bug 极难查。
#
# 写操作一律限 admin：一个 IP 填错，那一轮测试就是拿别的机器的结果当自己的结论。


class DutCreate(BaseModel):
    """新增一台机位。dut_id 是主键，创建后不可改（runs.dut_id 引用它）。"""

    dut_id: str = Field(..., description="机位编号，允许中文（如 工位-001）")
    name: Optional[str] = Field(default=None, description="展示名，默认同 dut_id")
    env: str = Field(..., description="基础 env：dev / j43 / demo")
    suite: Optional[str] = Field(default=None, description="默认 suite：v2.0 / v1.5 / demo")
    os_ip: Optional[str] = Field(default=None, description="OS 地址（DUT 独占锁的键）")
    bmc_ip: Optional[str] = None
    os_user: Optional[str] = Field(default=None, description="留空则沿用 env 里的账号")
    os_pass: Optional[str] = Field(default=None, description="留空则沿用 env 里的密码")
    enabled: bool = True
    rack: Optional[str] = "A"
    slot_code: Optional[str] = Field(default=None, description="物理槽位，如 R1-S3；留空=未分配")
    station: Optional[str] = Field(
        default=None,
        description="绑定的机台配置 id（config/stations/<id>.yaml）；留空=走旧的 env 路径")
    note: Optional[str] = None


class DutUpdate(BaseModel):
    """修改机位。**只有显式传了的字段会被改**，其余保持原值。

    不能沿用 DutCreate 的默认值：那会让"改个备注"顺手把 enabled 重置成 true、
    把 rack 搬回 A。
    """

    name: Optional[str] = None
    env: Optional[str] = None
    suite: Optional[str] = None
    os_ip: Optional[str] = None
    bmc_ip: Optional[str] = None
    os_user: Optional[str] = None
    os_pass: Optional[str] = None
    enabled: Optional[bool] = None
    rack: Optional[str] = None
    slot_code: Optional[str] = None
    station: Optional[str] = None
    note: Optional[str] = None


class DutBulkCreate(BaseModel):
    """从一个槽位起连续创建 N 台（老化架整排上架）。"""

    start_slot: str = Field(default="R1-S1", description="起始槽位，如 R1-S1")
    count: int = Field(default=10, ge=1, le=400)
    rack: Optional[str] = "A"
    env: str = Field(..., description="这批机器的基础 env")
    suite: Optional[str] = None
    os_ip: Optional[str] = Field(
        default=None, description="IP 起始地址，留空则只建槽位、之后单独填")
    ip_step: int = Field(default=1, ge=0, le=255, description="每台 IP 末段递增")
    enabled: bool = True
    id_prefix: str = Field(default="工位-", description="自动编号前缀，如 工位- -> 工位-001")
    start_seq: Optional[int] = Field(default=None, description="编号起始，留空自动接着最大号")
    per_row: Optional[int] = Field(default=None, description="单排个数，留空用机架设置")
    name_pattern: Optional[str] = Field(
        default="{id}", description="{code} 槽位号 / {id} 编号，可组合")
    note: Optional[str] = None


class RackConfig(BaseModel):
    """机架尺寸：看板按 rows × cols 画满格子，空槽位也能显示。"""

    rows: Optional[int] = Field(default=None, ge=1, le=100)
    cols: Optional[int] = Field(default=None, ge=1, le=100)
    name: Optional[str] = None


def _redact_run(user: Optional[Dict[str, Any]], run: Dict[str, Any]) -> Dict[str, Any]:
    """viewer（操作员）只该看到"跑到哪了"，不该看到机台地址等配置细节。

    用白名单剔除而不是新建视图：runs 的字段会随功能增加，白名单一旦漏项，
    代价是"少显示一个字段"（能查到、能补），不会变成"泄露一个配置"。
    """
    if auth.can_view_station(user) or not run:
        return run
    run.pop("os_ip", None)
    return run


@app.get("/api/stations")
def api_stations(request: Request) -> Dict[str, Any]:
    """可用机台配置清单（config/stations/*.yaml），供机位绑定下拉使用。

    只返回"绑定时要看的摘要"（id / 名称 / 目标角色与连接方式 / 方案），
    不做完整校验 —— 结构问题由 `station_schema.py check-all` 统一拦，别在
    每次打开配置页都跑一遍跨文件冲突检测。
    """
    if not auth.can_view_station(_current_user(request)):
        raise _err(403, "FORBIDDEN", "机台配置仅管理员与开发者可见")
    items = []
    for f in sorted(STATIONS_DIR.glob("*.yaml")):
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            items.append({"id": f.stem, "name": f.stem, "error":
                          f"读取失败: {type(exc).__name__}: {exc}"})
            continue
        targets = []
        for t in (data.get("targets") or []):
            targets.append({
                "name": t.get("name") or "",
                "role": t.get("role") or "",
                "transport": t.get("transport") or "",
                "capabilities": t.get("capabilities") or [],
                "enabled": bool(t.get("enabled", True)),
            })
        items.append({
            "id": str(data.get("id") or f.stem),
            "file": f.name,
            "name": data.get("name") or f.stem,
            "targets": targets,
            "plans": data.get("plans") or [],
            "extract_count": len((data.get("variables") or {}).get("extract") or []),
        })
    return {"total": len(items), "stations": items}


def _require_admin(request: Request) -> Dict[str, Any]:
    user = _current_user(request)
    if not auth.can_admin(user):
        raise _err(403, "FORBIDDEN",
                   "需要管理员（admin）或开发者（owner）权限才能修改配置；"
                   "工程师可查看但不能修改")
    return user or {}


@app.post("/api/duts", status_code=201)
def api_create_dut(body: DutCreate, request: Request) -> Dict[str, Any]:
    user = _require_admin(request)
    try:
        item = profiles.create_profile(
            body.dut_id, body.model_dump(exclude={"dut_id"}),
            operator=user.get("username") or "")
    except profiles.ProfileError as exc:
        raise _err(400, "INVALID_DUT", str(exc))
    auth.audit("dut.create", actor=user.get("username") or "",
               actor_role=user.get("role") or "", target=body.dut_id,
               detail=f"slot={item.get('slot_code') or '-'}", ip=_client_ip(request))
    return {"dut": item}


@app.post("/api/duts/bulk", status_code=201)
def api_bulk_create_duts(body: DutBulkCreate, request: Request) -> Dict[str, Any]:
    """整排创建。单条失败只记进 errors，不影响其他槽位 ——
    40 个槽位不能因为第 17 个 IP 冲突就全废。"""
    user = _require_admin(request)
    payload: Dict[str, Any] = {
        "env": body.env,
        "suite": body.suite or "",
        "enabled": body.enabled,
        "rack": body.rack or "A",
        "note": body.note or "",
        "_per_row": body.per_row or 0,
        "_ip_step": body.ip_step,
        "os_ip": body.os_ip or "",
    }
    pattern = body.name_pattern or "{id}"
    payload["name"] = ""
    try:
        res = profiles.bulk_create(
            start_slot=body.start_slot, count=body.count, payload=payload,
            id_prefix=body.id_prefix, start_seq=body.start_seq,
            operator=user.get("username") or "")
    except (profiles.ProfileError, dut_store.StoreError) as exc:
        raise _err(400, "INVALID_DUT", str(exc))
    # {code}/{id} 的替换在数据层拿不到生成后的编号，这里回填一次展示名
    fixed = 0
    for item in res["created"]:
        want = (pattern.replace("{code}", item.get("slot_code") or "")
                       .replace("{id}", item.get("dut_id") or ""))
        if want and want != item.get("name"):
            try:
                profiles.update_profile(item["dut_id"], {"name": want},
                                        operator=user.get("username") or "")
                fixed += 1
            except profiles.ProfileError:
                pass
    res["renamed"] = fixed
    return res


@app.post("/api/duts/import")
def api_import_duts(request: Request, overwrite: bool = Query(False)) -> Dict[str, Any]:
    """把 config/dut_profiles/*.yaml 导入数据库（迁移 / 拷机用）。"""
    user = _require_admin(request)
    res = profiles.import_from_yaml(operator=user.get("username") or "",
                                    overwrite=overwrite)
    auth.audit("dut.import", actor=user.get("username") or "",
               actor_role=user.get("role") or "", target="yaml",
               detail=f"created={res.get('created')} overwrite={overwrite}",
               ip=_client_ip(request))
    return res


@app.get("/api/duts/export")
def api_export_duts(request: Request,
                    plain: bool = Query(False, description="true=导出明文密码（默认密文）")) -> Response:
    """导出全部档案为 JSON（**含密码**，仅 admin）。

    默认导出密文：备份文件会被拷来拷去，明文等于把现场所有口令撒出去。
    换机器部署时把 `data/.mpwy_key` 或 `MOC_SECRET_KEY` 一起带过去即可解密。
    """
    _require_admin(request)
    data = profiles.export_yaml(plain=plain)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    suffix = "plain" if plain else "enc"
    return Response(
        content=json.dumps(data, ensure_ascii=False, indent=2),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition":
                 f'attachment; filename="dut_profiles_{suffix}_{stamp}.json"'},
    )


@app.get("/api/security/key")
def api_key_info(request: Request) -> Dict[str, Any]:
    """密钥状态（不含密钥本身）。换机器部署后用它核对指纹是否一致。"""
    _require_admin(request)
    return secret.key_info()


@app.put("/api/duts/{dut_id}")
def api_update_dut(dut_id: str, body: DutUpdate, request: Request) -> Dict[str, Any]:
    user = _require_admin(request)
    payload = body.model_dump(exclude_unset=True)
    if not payload:
        raise _err(400, "EMPTY_PATCH", "没有要修改的字段")
    try:
        item = profiles.update_profile(dut_id, payload,
                                       operator=user.get("username") or "")
    except profiles.ProfileError as exc:
        raise _err(400, "INVALID_DUT", str(exc))
    auth.audit("dut.update", actor=user.get("username") or "",
               actor_role=user.get("role") or "", target=dut_id,
               detail=",".join(sorted(payload)), ip=_client_ip(request))
    return {"dut": item}


@app.post("/api/duts/{dut_id}/restore")
def api_restore_dut(dut_id: str, request: Request) -> Dict[str, Any]:
    user = _require_admin(request)
    try:
        ok = profiles.restore_profile(dut_id, operator=user.get("username") or "")
    except profiles.ProfileError as exc:
        raise _err(400, "INVALID_DUT", str(exc))
    if not ok:
        raise _err(404, "DUT_NOT_FOUND", f"没有可恢复的退役机位: {dut_id}")
    auth.audit("dut.restore", actor=user.get("username") or "",
               actor_role=user.get("role") or "", target=dut_id,
               detail="", ip=_client_ip(request))
    return {"dut": profiles.public_profile(dut_id)}


@app.delete("/api/duts/{dut_id}")
def api_delete_dut(dut_id: str, request: Request,
                   hard: bool = Query(False, description="true=物理删除（仅限从未跑过测试）")) -> Dict[str, Any]:
    """默认退役（软删除，保留历史关联）；hard=true 才物理删除。"""
    user = _require_admin(request)
    try:
        raw = profiles.get_profile(dut_id)
    except profiles.ProfileError as exc:
        if not hard:
            raise _err(404, "DUT_NOT_FOUND", str(exc))
        raw = {"os_ip": ""}
    os_ip = (raw.get("os_ip") or "").strip()
    active = runs.get_active_run(os_ip=os_ip) if os_ip else None
    if active:
        raise _err(409, "DUT_BUSY",
                   f"{dut_id} 正在执行 run {active['id']}，先停止再操作")
    try:
        if hard:
            ok = profiles.delete_profile(dut_id)
        else:
            ok = profiles.retire_profile(dut_id, operator=user.get("username") or "")
    except profiles.ProfileError as exc:
        raise _err(400, "INVALID_DUT", str(exc))
    if not ok:
        raise _err(404, "DUT_NOT_FOUND", f"机位不存在: {dut_id}")
    auth.audit("dut.delete" if hard else "dut.retire",
               actor=user.get("username") or "", actor_role=user.get("role") or "",
               target=dut_id, detail="hard" if hard else "soft", ip=_client_ip(request))
    return {"ok": True, "dut_id": dut_id, "hard": hard}


@app.get("/api/rack")
def api_rack() -> Dict[str, Any]:
    """机架尺寸 + 槽位占用情况。看板据此画满格子（空槽位也要显示）。"""
    cfg = dut_store.get_settings()
    used = dut_store.used_slots(cfg["name"])
    total = cfg["rows"] * cfg["cols"]
    return {
        **cfg,
        "total": total,
        "used": len(used),
        "free": max(0, total - len(used)),
        "slots": used,
    }


@app.put("/api/rack")
def api_save_rack(body: RackConfig, request: Request) -> Dict[str, Any]:
    user = _require_admin(request)
    cfg = dut_store.save_settings(rows=body.rows, cols=body.cols, name=body.name)
    auth.audit("rack.save", actor=user.get("username") or "",
               actor_role=user.get("role") or "",
               target=cfg.get("name") or "",
               detail=f"{cfg.get('rows')}x{cfg.get('cols')}",
               ip=_client_ip(request))
    return cfg


# ==================== 账号管理（网页建号） ====================
#
# 账号创建的正规入口就是这里，CLI 降级为救急通道（需本机 token）。
# 管理半径：owner 可管 admin/operator/viewer；admin 只能管 operator/viewer；
# owner 角色本身**永不被 Web 管理**（否则 admin 可以给自己提权，分级失效）。


class UserCreate(BaseModel):
    username: str = Field(..., description="登录名，2~32 位")
    password: str = Field(..., description="初始密码，首次登录建议立即修改")
    role: str = Field(default="operator", description="admin / operator / viewer")


class UserPatch(BaseModel):
    """改角色或启停。**只传要改的字段**，未传的不动。"""

    role: Optional[str] = None
    enabled: Optional[bool] = None


class UserPassword(BaseModel):
    password: str = Field(..., description="新密码")


def _client_ip(request: Request) -> str:
    return (request.client.host if request.client else "") or ""


def _require_user_admin(request: Request) -> Dict[str, Any]:
    """能进账号管理页：owner / admin。"""
    user = _current_user(request)
    if not auth.can_admin(user):
        raise _err(403, "FORBIDDEN", "需要管理员或开发者权限")
    return user or {}


@app.get("/api/users")
def api_users(request: Request) -> Dict[str, Any]:
    """账号列表。永不返回 pwd_hash / pwd_salt（auth 层已剔除）。"""
    user = _require_user_admin(request)
    items = auth.list_users()
    allowed = auth.manageable_roles(user)
    for it in items:
        # 自己不能改自己；owner 行对 admin 显示为"不可管理"
        it["manageable"] = bool(auth.can_manage(user, it.get("role") or "",
                                                target_name=it.get("username") or ""))
        it["is_self"] = (it.get("username") == user.get("username"))
    return {"total": len(items), "users": items,
            "manageable_roles": list(allowed)}


@app.post("/api/users", status_code=201)
def api_create_user(body: UserCreate, request: Request) -> Dict[str, Any]:
    user = _require_user_admin(request)
    role = (body.role or "operator").strip()
    # 管理半径决定能建什么：owner 半径含 owner/admin/operator/viewer，
    # admin 半径只有 operator/viewer。不再单独硬拦 owner ——
    # 那条拦截会让 owner 也只能回服务器敲命令，与"网页是主入口"矛盾。
    if role not in auth.manageable_roles(user):
        raise _err(403, "FORBIDDEN",
                   f"你的角色只能创建 {list(auth.manageable_roles(user))}，不能创建 {role}")
    if role == "owner" and not auth.can_create_admin(user):
        # can_create_admin 目前只有 owner，这里等价于"只有 owner 能建 owner"
        raise _err(403, "FORBIDDEN", "只有开发者（owner）可以创建开发者账号")
    try:
        item = auth.create_user(body.username, body.password, role)
    except auth.AuthError as exc:
        raise _err(400, "INVALID_USER", str(exc))
    auth.audit("user.create", actor=user.get("username") or "",
               actor_role=user.get("role") or "", target=item["username"],
               detail=f"role={role}", ip=_client_ip(request))
    return {"user": item}


@app.put("/api/users/{username}")
def api_update_user(username: str, body: UserPatch, request: Request) -> Dict[str, Any]:
    user = _require_user_admin(request)
    target = auth.get_user_by_name(username)
    if not target:
        raise _err(404, "USER_NOT_FOUND", f"账号不存在: {username}")
    payload = body.model_dump(exclude_unset=True)
    if not payload:
        raise _err(400, "EMPTY_PATCH", "没有要修改的字段")
    if "role" in payload and payload["role"] not in auth.ROLES:
        raise _err(400, "INVALID_ROLE", f"role 非法，可选 {auth.ROLES}")
    if not auth.can_manage(user, target.get("role") or "",
                           new_role=payload.get("role"),
                           target_name=target.get("username") or ""):
        raise _err(403, "FORBIDDEN",
                   "不能管理该账号（可能是自己、同级、上级，或 owner）")

    # 同上：把唯一 owner 降级也走不到（自己动不了自己），留作兜底
    if (payload.get("role") and target.get("role") == "owner"
            and payload["role"] != "owner"
            and auth.count_owners(exclude=username) == 0):
        raise _err(409, "LAST_OWNER",
                   "这是唯一的开发者账号，不能改成其它角色；请先创建另一个 owner")

    changes = []
    if payload.get("role") and payload["role"] != target.get("role"):
        auth.set_role(username, payload["role"])
        changes.append(f"role: {target.get('role')} -> {payload['role']}")
    if "enabled" in payload and bool(payload["enabled"]) != bool(target.get("enabled")):
        auth.set_enabled(username, bool(payload["enabled"]))
        changes.append(f"enabled: {target.get('enabled')} -> {bool(payload['enabled'])}")
    if changes:
        auth.audit("user.update", actor=user.get("username") or "",
                   actor_role=user.get("role") or "", target=username,
                   detail="; ".join(changes), ip=_client_ip(request))
    return {"user": auth.get_user_by_name(username)}


@app.post("/api/users/{username}/password")
def api_reset_user_password(username: str, body: UserPassword,
                            request: Request) -> Dict[str, Any]:
    """重置密码（会踢掉该账号所有会话）。改**自己的**密码走另一条路，
    这里必须带原密码校验，见 api_change_my_password。
    """
    user = _require_user_admin(request)
    target = auth.get_user_by_name(username)
    if not target:
        raise _err(404, "USER_NOT_FOUND", f"账号不存在: {username}")
    if not auth.can_manage(user, target.get("role") or "",
                           target_name=target.get("username") or ""):
        raise _err(403, "FORBIDDEN", "不能重置该账号的密码（自己改密码请在右上角操作）")
    if len(body.password or "") < 6:
        raise _err(400, "WEAK_PASSWORD", "密码至少 6 位")
    ok = auth.set_password(username, body.password)
    if not ok:
        raise _err(404, "USER_NOT_FOUND", f"账号不存在: {username}")
    auth.audit("user.reset_password", actor=user.get("username") or "",
               actor_role=user.get("role") or "", target=username,
               detail="by admin", ip=_client_ip(request))
    return {"ok": True, "username": username}


@app.delete("/api/users/{username}")
def api_delete_user(username: str, request: Request) -> Dict[str, Any]:
    """**物理删除**账号（含全部会话），数据库不留记录。

    权限与管理半径一致：不能删自己、不能删 owner、admin 删不了 admin。
    审计里留一行 —— 账号没了，但"谁在什么时候删了谁"必须查得到。
    """
    user = _require_user_admin(request)
    target = auth.get_user_by_name(username)
    if not target:
        raise _err(404, "USER_NOT_FOUND", f"账号不存在: {username}")
    if not auth.can_manage(user, target.get("role") or "",
                           target_name=target.get("username") or ""):
        raise _err(403, "FORBIDDEN",
                   "不能删除该账号（可能是自己、同级、上级，或 owner）；"
                   "人员离职但需保留追溯请改用「停用」")
    # 双保险：删掉最后一个 owner 会让平台永久失去全权账号（连网页都建不了 owner）。
    # 正常情况下走不到这里 —— "不能删自己" + "admin 碰不到 owner" 已经挡住了
    # 所有能删到最后一个 owner 的路径。留着是为了将来放宽管理半径时兜底。
    if target.get("role") == "owner" and auth.count_owners(exclude=username) == 0:
        raise _err(409, "LAST_OWNER",
                   "这是唯一的开发者账号，不能删除；请先创建另一个 owner 再操作")
    ok = auth.delete_user(username)
    if not ok:
        raise _err(404, "USER_NOT_FOUND", f"账号不存在: {username}")
    auth.audit("user.delete", actor=user.get("username") or "",
               actor_role=user.get("role") or "", target=username,
               detail=f"role={target.get('role')} 物理删除", ip=_client_ip(request))
    return {"ok": True, "username": username, "deleted": True}


class MyPassword(BaseModel):
    old_password: str
    new_password: str


@app.post("/api/auth/password")
def api_change_my_password(body: MyPassword, request: Request) -> Dict[str, Any]:
    """改自己的密码：必须验原密码，改完踢掉其它设备上的会话。"""
    user = _current_user(request) or {}
    try:
        auth.authenticate(user.get("username") or "", body.old_password or "")
    except auth.AuthError:
        raise _err(400, "BAD_OLD_PASSWORD", "原密码不正确")
    if len(body.new_password or "") < 6:
        raise _err(400, "WEAK_PASSWORD", "密码至少 6 位")
    auth.set_password(user.get("username") or "", body.new_password)
    auth.audit("user.change_own_password", actor=user.get("username") or "",
               actor_role=user.get("role") or "", target=user.get("username") or "",
               detail="self", ip=_client_ip(request))
    return {"ok": True, "relogin_required": True}


@app.get("/api/audit")
def api_audit(request: Request, limit: int = Query(default=100, ge=1, le=500),
              target: str = Query(default=""), actor: str = Query(default="")
              ) -> Dict[str, Any]:
    """操作审计（最近 N 条）。账号与配置变更都落在这里。"""
    _require_user_admin(request)
    items = auth.list_audit(limit=limit, target=target, actor=actor)
    return {"total": len(items), "items": items}


@app.post("/api/runs", status_code=201)
def api_create_run(body: RunCreate, request: Request) -> Dict[str, Any]:
    """发起一轮测试。立即返回 run_id，实际执行在后台线程 + 子进程。"""
    user = _current_user(request)
    if not auth.can_run(user):
        raise _err(403, "FORBIDDEN", "无发起测试权限（需要 operator 及以上角色）")

    try:
        run = run_manager.submit_run(
            dut_id=body.dut_id,
            suite=body.suite or "",
            sn=body.sn or "",
            test_mode=body.test_mode,
            stages=body.stages,
            kk_version=body.kk_version or "",
            test_ids=body.test_ids,
            # 操作人以登录态为准，前端传的 operator 仅在未登录场景（不会发生）下兜底
            operator=(user or {}).get("username") or body.operator or "",
            skip_env_check=body.skip_env_check,
        )
    except run_manager.RunRequestError as exc:
        raise _err(400, "INVALID_RUN_REQUEST", str(exc))
    except planner.PlanError as exc:
        raise _err(400, "PLAN_ERROR", str(exc))
    except ValueError as exc:
        raise _err(409, "DUT_BUSY", str(exc))
    return {
        "run_id": run["id"],
        "status": run["status"],
        "dut_id": run["dut_id"],
        "suite": run["suite"],
        "plan_suite": run.get("plan_suite"),
        "stages": run["stages"],
    }


# ==================== 批次（Lot）：老化架整批上架 ====================

class LotCreate(BaseModel):
    """一次提交 N 台 DUT 作为一个批次。

    与单台提交的区别只在「分组」：每台仍然是一条独立的 run，
    执行链完全复用，批次只负责把它们捆在一起追踪。
    """

    dut_ids: List[str] = Field(..., description="本次上架的机位/槽位列表")
    sns: Optional[Dict[str, str]] = Field(
        default=None, description="{dut_id: SN}，formal 模式下每台各自的 SN")
    name: Optional[str] = Field(default=None, description="批次名，为空自动按时间生成")
    suite: Optional[str] = Field(default=None, description="不填则用各机位 profile 的默认 suite")
    test_mode: str = Field(default="formal", description="formal | debug")
    stages: Optional[List[str]] = Field(default=None, description="默认 ['fct']")
    kk_version: Optional[str] = Field(default=None, description="moc15 | moc20")
    test_ids: Optional[List[str]] = Field(default=None, description="为空表示跑 testplan 全部启用项")
    skip_env_check: bool = Field(default=False, description="跳过 FCT 前置环境检查")
    note: Optional[str] = Field(default=None, description="备注，如班次/工单号")


@app.post("/api/lots", status_code=201)
def api_create_lot(body: LotCreate, request: Request) -> Dict[str, Any]:
    """整批提交。单台失败不影响其他机位，失败原因逐条返回。

    这里刻意不做「一台失败就整批回滚」：40 槽位现场经常出现个别机位
    未插板/网络未就绪，为了 2 台把另外 38 台打回去不划算。
    """
    user = _current_user(request)
    if not auth.can_board(user):
        raise _err(403, "FORBIDDEN",
                   "整批提交属于槽位看板操作，仅管理员与开发者可用；"
                   "工程师可在「单台测试」页发起单台测试")

    # 去重但保序：前端可能勾选重复，顺序保留便于对照槽位表
    seen = set()
    dut_ids = []
    for d in body.dut_ids or []:
        d = (d or "").strip()
        if d and d not in seen:
            seen.add(d)
            dut_ids.append(d)
    if not dut_ids:
        raise _err(400, "INVALID_LOT", "dut_ids 不能为空")
    if len(dut_ids) > 200:
        raise _err(400, "INVALID_LOT", "单批最多 200 台")

    operator = (user or {}).get("username") or ""
    name = (body.name or "").strip() or \
        f"批次 {time.strftime('%Y-%m-%d %H:%M')}（{len(dut_ids)} 台）"

    lot = lots.create_lot(
        name=name, suite=body.suite or "", test_mode=body.test_mode,
        stages=body.stages, kk_version=body.kk_version or "",
        operator=operator, expected=len(dut_ids), note=body.note or "",
    )

    created: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    errors: List[Dict[str, str]] = []

    # 两段式编排：同时要 FCT 和 KK 时，**先只提交 FCT**。
    # FCT 全批跑完后由 lot_orchestrator 挑出合格机位再提交 KK，
    # 避免坏板白跑 9 小时。单跑 KK 或单跑 FCT 的批次按原样提交。
    stage_list = [s for s in (body.stages or ["fct"]) if s]
    two_phase = "fct" in stage_list and "kk" in stage_list
    submit_stages = ["fct"] if two_phase else stage_list

    for did in dut_ids:
        try:
            run = run_manager.submit_run(
                dut_id=did,
                suite=body.suite or "",
                sn=(body.sns or {}).get(did, ""),
                test_mode=body.test_mode,
                stages=submit_stages,
                kk_version=body.kk_version or "",
                test_ids=body.test_ids,
                operator=operator,
                skip_env_check=body.skip_env_check,
                lot_id=lot["id"],
            )
            created.append({"run_id": run["id"], "dut_id": did})
        except runs.DutBusyError as exc:
            # 正被占用的机位：跳过即可，不是配置错误，不该阻断整批
            skipped.append({
                "dut_id": did,
                "reason": str(exc),
                "holder_run": getattr(exc, "holder_run", ""),
            })
        except Exception as exc:
            errors.append({"dut_id": did, "message": str(exc)})

    if not created:
        # 一台都没提交成功：批次没有意义，删掉并整体报错
        lots.delete_lot(lot["id"])
        if skipped and not errors:
            raise _err(409, "ALL_DUTS_BUSY",
                       f"所选的 {len(skipped)} 台机位全部正在执行测试，未创建批次。"
                       f"请等它们结束，或先从看板停止对应任务。")
        detail = "；".join(
            f"{e['dut_id']}: {e['message']}" for e in (errors or skipped)[:5])
        raise _err(400, "LOT_REJECTED", f"所有机位都提交失败：{detail}")

    lot = lots.refresh_lot(lot["id"])
    # 用户没指定名字时按实际成功台数命名（提交阶段可能有几台失败）
    if not (body.name or "").strip():
        name = f"批次 {time.strftime('%Y-%m-%d %H:%M')}（{len(created)} 台）"
        lots.rename_lot(lot["id"], name)
        lot["name"] = name
    return {
        "lot_id": lot["id"],
        "name": lot["name"],
        "status": lot["status"],
        "created": created,
        "skipped": skipped,
        "errors": errors,
        "counts": lot.get("counts", {}),
        # 两段式批次：本次只提交了 FCT，KK 等 FCT 全批结束后自动开始
        "phase": lot.get("phase"),
        "deferred_stages": ["kk"] if two_phase else [],
    }


@app.get("/api/lots")
def api_list_lots(
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Dict[str, Any]:
    data = lots.list_lots(limit=limit, offset=offset)
    data["summary"] = lots.lots_summary()
    return data


@app.get("/api/lots/{lot_id}")
def api_get_lot(lot_id: str) -> Dict[str, Any]:
    lot = lots.get_lot(lot_id)
    if lot is None:
        raise _err(404, "LOT_NOT_FOUND", f"批次不存在: {lot_id}")
    # 详情页每次都刷新一次：单页一次写，代价可接受，换来状态即时准确
    lot = lots.refresh_lot(lot_id)
    for r in lot.get("runs", []):
        if r.get("error_msg"):
            r["error_msg"] = _strip_ansi(r["error_msg"])
    return lot


#: 日志里用例的起止标记（TestRunner 固定格式）
_CASE_START_RE = re.compile(r"Run Case\s*:\s*(\S+)\s+TEST,\s*case id\s*->\s*([\w-]+)")
_CASE_END_RE = re.compile(r"Finish Case\s*:\s*(\S+)\s+TEST,\s*case id\s*->\s*([\w-]+)")

#: 只读日志末尾这么多字节。KK 单份日志可达 6MB，整份解析会让列表接口卡死
_TAIL_SCAN_BYTES = 16 * 1024


def _latest_stage_log(run_id: str) -> Optional[Path]:
    """该 run 最近被写入的阶段日志。"""
    d = BASE_DIR / "logs" / "runs" / run_id
    if not d.exists():
        return None
    files = [p for p in d.glob("*.log") if p.is_file()]
    if not files:
        return None
    try:
        return max(files, key=lambda p: p.stat().st_mtime)
    except OSError:
        return None


def _parse_current_case(text: str) -> str:
    """从日志片段里解析"正在执行哪个用例"。纯函数，便于单测。"""
    last_start = None
    last_end = -1
    for m in _CASE_START_RE.finditer(text):
        last_start = (m.start(), m.group(1), m.group(2))
    for m in _CASE_END_RE.finditer(text):
        last_end = m.start()

    # 最后一条 Run 晚于最后一条 Finish → 这一个还在跑
    if last_start and last_start[0] > last_end:
        return f"{last_start[1]} ({last_start[2]})"
    return ""


def _current_case(run_id: str) -> str:
    """从日志尾部推断"正在执行哪个用例"，格式 `DEMO_PASS (D-1)`。

    读不到一律返回空串 —— 这是展示性信息，绝不能因为解析失败影响接口。
    """
    path = _latest_stage_log(run_id)
    if path is None:
        return ""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            f.seek(max(0, size - _TAIL_SCAN_BYTES))
            chunk = f.read()
        text, _ = log_decode.decode_chunk(chunk, final=True)
    except OSError:
        return ""
    return _parse_current_case(text)


@app.get("/api/runs")
def api_list_runs(
    request: Request,
    dut_id: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Dict[str, Any]:
    if status and status not in runs.RunStatus.ALL:
        raise _err(400, "INVALID_STATUS",
                   f"status 取值非法，可选: {', '.join(runs.RunStatus.ALL)}")
    items = runs.list_runs(dut_id=dut_id, status=status, limit=limit, offset=offset)
    for it in items:
        if it.get("error_msg"):
            it["error_msg"] = _strip_ansi(it["error_msg"])
    # 带上"这轮解析出多少测试项"，前端据此优先挑选可分析的轮次做对比
    counts = run_items.count_items_for_runs([it["id"] for it in items])
    for it in items:
        it["items_count"] = counts.get(it["id"], 0)
        # 只有正在跑的才需要"当前用例"，历史轮次读了也是空的，白费 IO
        if it.get("status") == runs.RunStatus.RUNNING:
            it["current_test"] = _current_case(it["id"])
        _redact_run(_current_user(request), it)
    return {
        "total": runs.count_runs(dut_id=dut_id, status=status),
        "limit": limit, "offset": offset, "runs": items,
    }


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: str, request: Request) -> Dict[str, Any]:
    run = runs.get_run_with_stages(run_id)
    if run is None:
        raise _err(404, "RUN_NOT_FOUND", f"run 不存在: {run_id}")
    if run.get("error_msg"):
        run["error_msg"] = _strip_ansi(run["error_msg"])
    if run.get("status") == runs.RunStatus.RUNNING:
        run["current_test"] = _current_case(run_id)
    run["reports"] = _report_files(run.get("report_dir") or "")
    run["in_flight"] = run_manager.is_active(run_id)
    return _redact_run(_current_user(request), run)


@app.post("/api/runs/{run_id}/stop")
def api_stop_run(run_id: str, request: Request) -> Dict[str, Any]:
    user = _current_user(request)
    if not auth.can_run(user):
        raise _err(403, "FORBIDDEN", "无停止任务权限（需要 operator 及以上角色）")
    run = runs.get_run(run_id)
    if run is None:
        raise _err(404, "RUN_NOT_FOUND", f"run 不存在: {run_id}")
    if run["status"] not in runs.RunStatus.ACTIVE:
        raise _err(409, "RUN_NOT_ACTIVE", f"run 已是终态: {run['status']}")
    ok = run_manager.stop_run(run_id)
    return {"ok": ok, "run_id": run_id, "message": "已请求停止，子进程将被强制终止"}


@app.post("/api/runs/{run_id}/resume")
def api_resume_run(run_id: str, request: Request) -> Dict[str, Any]:
    """KK 断点续跑：接管 DUT 上仍在运行的 KK，不重新开始一轮老化。

    只对被中断（interrupted）且含 KK 阶段的 run 生效。
    MOC2.0 的 KK 要 9~10 小时，平台重启后 DUT 上的进程其实还活着，
    这时重新跑一遍等于白等一晚。
    """
    user = _current_user(request)
    if not auth.can_run(user):
        raise _err(403, "FORBIDDEN", "无续跑权限（需要 operator 及以上角色）")
    try:
        run = run_manager.resume_run(run_id)
    except run_manager.RunRequestError as exc:
        raise _err(400, "RESUME_REJECTED", str(exc))
    return {
        "run_id": run["id"],
        "status": run["status"],
        "resume": run.get("resume"),
        "message": "已重新提交，KK 阶段将以 --kk-resume 接管 DUT 上已有进程",
    }


def _align_to_line_start(path: Path, approx: int) -> int:
    """把起始偏移挪到"下一个换行之后"，避免从半个字符 / 半行开始显示。

    UTF-8 汉字 3 字节、GBK 汉字 2 字节，直接从一个估算位置开读很可能落在字符
    中间，解出来开头就是替换字符。换行后必然是字符边界。
    """
    if approx <= 0:
        return 0
    base = max(0, approx - 1)
    try:
        with open(path, "rb") as f:
            f.seek(base)
            window = f.read(8192)
    except OSError:
        return approx
    idx = window.find(b"\n")
    if idx < 0:
        return approx
    return base + idx + 1


@app.get("/api/runs/{run_id}/logs")
def api_run_logs(
    run_id: str,
    stage: str = Query(default="fct"),
    offset: int = Query(default=0, ge=0),
    tail: int = Query(default=0, ge=0, le=2 * 1024 * 1024,
                      description="只看末尾 N 字节（仅 offset=0 时生效），用于大日志首屏"),
) -> Dict[str, Any]:
    """增量拉取某阶段日志（按字节偏移）。

    tail>0 且 offset=0 时，从"文件末尾往前 tail 字节、并对齐到行首"开始返回，
    用于 KK 那种单文件 5 MB 以上的日志：首屏只渲染末尾一段，避免浏览器卡死。
    返回里的 start_offset / truncated 供前端判断是否需要"加载全部"。
    """
    run = runs.get_run(run_id)
    if run is None:
        raise _err(404, "RUN_NOT_FOUND", f"run 不存在: {run_id}")

    path = _stage_log_path(run_id, stage)
    finished = run["status"] in runs.RunStatus.TERMINAL
    if not path.exists():
        return {"stage": stage, "content": "", "next_offset": offset,
                "start_offset": offset, "truncated": False, "finished": finished}

    size = path.stat().st_size
    start = offset
    if tail and offset == 0 and size > tail:
        start = _align_to_line_start(path, size - tail)

    if start >= size:
        return {"stage": stage, "content": "", "next_offset": size,
                "start_offset": start, "truncated": start > 0, "finished": finished}

    with open(path, "rb") as f:
        f.seek(start)
        chunk = f.read()

    content, consumed = _decode_log_chunk(chunk, final=finished)
    if consumed == 0:
        # 只读到半行（还没有换行），下次再来
        return {"stage": stage, "content": "", "next_offset": start,
                "start_offset": start, "truncated": start > 0, "finished": finished}

    return {
        "stage": stage,
        "content": content,
        "next_offset": start + consumed,
        "start_offset": start,
        "truncated": start > 0,
        "finished": finished,
    }


@app.get("/api/runs/{run_id}/stream")
def api_run_stream(
    run_id: str,
    stage: str = Query(default="fct"),
    offset: int = Query(default=0, ge=0),
) -> StreamingResponse:
    """SSE 增量推送阶段日志，任务结束后推送 finished 事件并关闭。

    断线重连带上一轮的 next_offset 即可续传，不丢内容。
    """
    run = runs.get_run(run_id)
    if run is None:
        raise _err(404, "RUN_NOT_FOUND", f"run 不存在: {run_id}")

    path = _stage_log_path(run_id, stage)

    def gen():
        pos = max(0, offset)
        started = time.time()
        while True:
            cur = runs.get_run(run_id)
            terminal = cur is None or cur["status"] in runs.RunStatus.TERMINAL

            raw = b""
            if path.exists():
                try:
                    size = path.stat().st_size
                    if pos < size:
                        with open(path, "rb") as f:
                            f.seek(pos)
                            raw = f.read()
                except OSError:
                    raw = b""

            # final=terminal：任务已结束就把没有换行的最后一行也一起吐出来
            content, consumed = _decode_log_chunk(raw, final=terminal)
            if consumed:
                pos += consumed
                payload = {"stage": stage, "content": content, "next_offset": pos}
                yield "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"

            if terminal and not consumed:
                done = {"status": cur["status"] if cur else "unknown",
                        "next_offset": pos,
                        "report_dir": (cur or {}).get("report_dir") or "",
                        "reports": _report_files((cur or {}).get("report_dir") or "")}
                yield "event: finished\ndata: " + json.dumps(done, ensure_ascii=False) + "\n\n"
                break

            if time.time() - started > STREAM_MAX_SECONDS:
                yield "event: timeout\ndata: {}\n\n"
                break

            time.sleep(STREAM_INTERVAL)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/runs/{run_id}/items")
def api_run_items(run_id: str) -> Dict[str, Any]:
    """该轮的测试项级结果（由阶段日志解析入库）。"""
    run = runs.get_run(run_id)
    if run is None:
        raise _err(404, "RUN_NOT_FOUND", f"run 不存在: {run_id}")
    items = run_items.get_run_items(run_id)
    if not items:
        # 老轮次可能还没回填；现场解析一次，避免前端看到空表
        for stage in run.get("stages") or ["fct"]:
            run_items.parse_and_save_log(run_id, stage, _stage_log_path(run_id, stage))
        items = run_items.get_run_items(run_id)
    return {"run_id": run_id, "total": len(items), "items": items}


# ==================== 日志保留 ====================

@app.get("/api/logs/retention")
def api_retention_status() -> Dict[str, Any]:
    """查看保留策略与当前日志占用。"""
    logs_dir = BASE_DIR / "logs"
    total = 0
    count = 0
    try:
        for p in logs_dir.rglob("*"):
            if p.is_file():
                count += 1
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    st = log_retention.status()
    st["log_files"] = count
    st["log_size_mb"] = round(total / 1048576, 1)
    return st


@app.post("/api/logs/sweep")
def api_logs_sweep(
    days: int = Query(default=0, ge=0, le=3650,
                      description="保留天数，0 表示用配置值"),
    dry_run: bool = Query(default=True, description="只统计不删除"),
    request: Request = None,
) -> Dict[str, Any]:
    """手动清理日志。默认 dry_run=true，先看会删什么再决定。"""
    user = _current_user(request)
    if not auth.can_admin(user):
        raise _err(403, "FORBIDDEN", "需要管理员权限")
    return log_retention.sweep(days=days or None, dry_run=dry_run)


@app.get("/api/stats/items")
def api_stats_items(
    dut_id: Optional[str] = Query(default=None, description="按 DUT 过滤"),
    days: int = Query(default=90, ge=0, le=3650, description="统计最近 N 天，0=全部"),
) -> Dict[str, Any]:
    """按测试项聚合失败率，用于"到底哪几项在反复挂"。"""
    items = run_items.stats_by_item(dut_id=dut_id, days=days)
    return {"dut_id": dut_id, "days": days, "total": len(items), "items": items}


@app.get("/api/stats/compare")
def api_stats_compare(
    a: str = Query(..., description="基准轮次 run_id"),
    b: str = Query(..., description="对比轮次 run_id"),
) -> Dict[str, Any]:
    """对比两轮的测试项结果（修完之后有没有变好）。"""
    for rid in (a, b):
        if runs.get_run(rid) is None:
            raise _err(404, "RUN_NOT_FOUND", f"run 不存在: {rid}")
    return run_items.compare_runs(a, b)


@app.get("/api/runs/{run_id}/report")
def api_run_report(
    run_id: str,
    name: str = Query(default="test_report.html"),
) -> FileResponse:
    """打开该轮生成的报告 HTML（默认 FCT 的 test_report.html）。"""
    run = runs.get_run(run_id)
    if run is None:
        raise _err(404, "RUN_NOT_FOUND", f"run 不存在: {run_id}")
    report_dir = (run.get("report_dir") or "").strip()
    if not report_dir:
        raise _err(404, "REPORT_NOT_READY", "报告尚未生成（任务可能未结束或未产出报告）")

    base = (BASE_DIR / report_dir).resolve()
    target = (base / name).resolve()
    # 防目录穿越
    if base not in target.parents and target != base:
        raise _err(400, "INVALID_REPORT_NAME", "报告文件名非法")
    if not target.exists() or not target.is_file():
        raise _err(404, "REPORT_NOT_FOUND", f"报告文件不存在: {name}")
    return FileResponse(str(target), media_type="text/html")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app:app",
        host=os.environ.get("API_HOST", "0.0.0.0"),
        port=int(os.environ.get("API_PORT", "8000")),
        reload=False,
    )