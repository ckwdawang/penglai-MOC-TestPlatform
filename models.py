#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数据模型与常量（API 服务层）

职责：
  - 任务状态 / 结果的常量定义与归一化
  - Task 数据类：严格对应 SQLite tasks 表的 8 个字段
  - TestSpec 数据类：测试项注册表项的类型化视图

约束：本模块不得 import config.settings / Log.logger 等平台运行时模块，
      以保证在 API 主进程（无 suite 上下文）与子进程中都能安全 import。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Optional


class TaskStatus:
    """任务生命周期状态。

    流转：PENDING -> RUNNING -> (PASS|FAIL|ERROR|SKIP)

    注意：终态直接复用结果值，因此 status 既是"生命周期"也是"最终结论"，
    result 列同步写入同一值，便于 SQL 按 status 直接过滤历史。
    """

    PENDING = "pending"
    RUNNING = "running"
    PASS = "pass"
    FAIL = "fail"
    ERROR = "error"
    SKIP = "skip"

    #: 终态集合（轮询据此判断 finished=true）
    TERMINAL = (PASS, FAIL, ERROR, SKIP)
    ALL = (PENDING, RUNNING) + TERMINAL


#: 平台用例返回值（config.result.Result，字符串）到 API 结果值的映射。
#: SKIP 单独保留，不并入 pass/fail —— 把"未测"说成"通过"或"失败"都会误导排障。
RESULT_MAP = {
    "PASS": TaskStatus.PASS,
    "FAIL": TaskStatus.FAIL,
    "ERROR": TaskStatus.ERROR,
    "SKIP": TaskStatus.SKIP,
}


def normalize_result(raw: Any) -> str:
    """把 run_test() 的返回值归一化为 API 结果值。

    容错处理：大小写不一致、返回 None、返回未知字符串一律记 error。
    """
    if raw is None:
        return TaskStatus.ERROR
    key = str(raw).strip().upper()
    return RESULT_MAP.get(key, TaskStatus.ERROR)


def is_terminal(status: Optional[str]) -> bool:
    """是否为终态（用于日志接口的 finished 判定）。"""
    return status in TaskStatus.TERMINAL


@dataclass
class Task:
    """一条测试任务记录，字段与 tasks 表一一对应。"""

    id: str
    test_id: str
    dut_ip: str
    status: str = TaskStatus.PENDING
    result: Optional[str] = None
    message: Optional[str] = None
    created_at: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None

    _FIELDS = (
        "id", "test_id", "dut_ip", "status", "result",
        "message", "created_at", "started_at", "finished_at",
    )

    @classmethod
    def from_row(cls, row: Any) -> "Task":
        """由 sqlite3.Row / dict 构造。"""
        data = dict(row)
        return cls(
            id=data.get("id"),
            test_id=data.get("test_id"),
            dut_ip=data.get("dut_ip"),
            status=data.get("status") or TaskStatus.PENDING,
            result=data.get("result"),
            message=data.get("message"),
            created_at=data.get("created_at"),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {f: getattr(self, f) for f in self._FIELDS}


@dataclass
class TestSpec:
    """注册表中的一项测试。

    必需字段：test_id / name / func / timeout / description
    可选字段：package（用例所在目录）/ env（基础 env 名）/ destructive（是否改 DUT 状态）
    """

    test_id: str
    name: str
    func: Any                      # LazyFunc：真正的 run_test 惰性引用
    timeout: Optional[int]
    description: str
    package: str = ""
    env: str = "dev"
    destructive: bool = False
    target: str = ""               # "包名.模块名"，子进程据此 import

    def public(self) -> Dict[str, Any]:
        """对外暴露给 /api/tests 的结构：不包含 func / target，避免泄露内部对象。"""
        return {
            "test_id": self.test_id,
            "name": self.name,
            "timeout": self.timeout,
            "description": self.description,
            "package": self.package,
            "env": self.env,
            "destructive": self.destructive,
        }
