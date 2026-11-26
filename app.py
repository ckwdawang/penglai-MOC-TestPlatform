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

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import auth
import log_decode
import planner
import profiles
import run_items
import run_manager
import runs
from db import (DB_PATH, count_tasks, get_task, init_db, list_tasks,
                reset_incomplete_tasks)
from executor import (DEFAULT_ENV, MAX_WORKERS, TASK_TIMEOUT_DEFAULT,
                      get_executor, pool_stats, shutdown_executor, submit_task,
                      task_log_path)
from models import TaskStatus, is_terminal
from tests_registry import list_tests

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"

_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9\-.]{0,253})$")


# ============================ 生命周期 ============================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动：建表 → 纠正遗留任务 → 预热线程池；停机：关闭线程池与在跑 run。"""
    path = init_db()
    runs.init_runs_db()
    run_items.init_run_items_db()
    auth.init_auth_db()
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
    yield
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
    if path in PUBLIC_EXACT or path.startswith("/web"):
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
def api_list_tests() -> Dict[str, Any]:
    """列出已注册测试项。"""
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
def api_suites() -> Dict[str, Any]:
    """可选 suite 列表（排除临时 suite）。"""
    items = planner.list_suites()
    return {"total": len(items), "suites": items}


@app.get("/api/plan")
def api_plan(suite: str = Query(..., description="suite 名，如 v2.0")) -> Dict[str, Any]:
    """该 suite 的 testplan 测试项清单（供勾选）。"""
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


@app.get("/api/duts")
def api_duts() -> Dict[str, Any]:
    """DUT 列表 + 当前占用情况。密码字段绝不返回。"""
    items = profiles.list_profiles()
    for item in items:
        active = runs.get_active_run(os_ip=item["os_ip"]) if item["os_ip"] else None
        item["busy"] = bool(active)
        item["active_run"] = active["id"] if active else None
        item["active_status"] = active["status"] if active else None
    return {"total": len(items), "duts": items}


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


@app.get("/api/runs")
def api_list_runs(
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
    return {
        "total": runs.count_runs(dut_id=dut_id, status=status),
        "limit": limit, "offset": offset, "runs": items,
    }


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: str) -> Dict[str, Any]:
    run = runs.get_run_with_stages(run_id)
    if run is None:
        raise _err(404, "RUN_NOT_FOUND", f"run 不存在: {run_id}")
    if run.get("error_msg"):
        run["error_msg"] = _strip_ansi(run["error_msg"])
    run["reports"] = _report_files(run.get("report_dir") or "")
    run["in_flight"] = run_manager.is_active(run_id)
    return run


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