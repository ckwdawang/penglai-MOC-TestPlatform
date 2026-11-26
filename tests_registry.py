#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试项注册表（显式字典，不做自动扫描）

每项字段：
  - test_id      : 对外唯一 ID（API 里用的那个）
  - name         : 展示名
  - func         : 用例入口的惰性引用（LazyFunc，调用时才 import）
  - timeout      : 用例建议超时（秒），作为任务超时下限参考
  - description  : 说明
  - package      : 用例所在目录（MOC1_5_FCT / MOC2_0_FCT）
  - env          : 基础 env 名（对应 config/env/<env>.yaml），dut_ip 会覆盖其 devices.os.host
  - destructive  : True 表示会改变 DUT 状态（写 FRU / 改 RTC / 清 SEL / 刷固件等）

为什么 func 用惰性引用而不是直接 import：
  用例模块顶层会 `from config.settings import get_env_config`，而 settings 在 import 期
  就按 MOC_ENV_FILE 把 ENV_CONFIG 定死。API 主进程若提前 import 用例，会带着错误的
  env 缓存进入子进程，导致 dut_ip 不生效。因此注册表只记录 import 路径，真正 import
  发生在子进程设置 MOC_ENV_FILE 之后。

约定：只注册只读用例。会改 DUT 状态的用例见文件末尾注释，需负责人确认后再放开。
"""

import importlib
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


class LazyFunc:
    """用例入口的惰性可调用包装：target 形如 'MOC2_0_FCT.FRU_CHECK:run_test'。"""

    __slots__ = ("target",)

    def __init__(self, target: str):
        self.target = target

    def __repr__(self) -> str:
        return f"<LazyFunc {self.target}>"

    def resolve(self):
        """真正 import 并返回函数对象。只能在 env 就绪的进程里调用。"""
        module_path, _, attr = self.target.partition(":")
        module = importlib.import_module(module_path)
        return getattr(module, attr or "run_test")

    def __call__(self, *args, **kwargs):
        return self.resolve()(*args, **kwargs)


def _entry(package: str, module: str, test_id: str, name: str, timeout: int,
           description: str, env: str, destructive: bool = False) -> Dict[str, Any]:
    """构造一条注册项，减少重复字面量。"""
    return {
        "test_id": test_id,
        "name": name,
        "func": LazyFunc(f"{package}.{module}:run_test"),
        "timeout": timeout,
        "description": description,
        "package": package,
        "env": env,
        "destructive": destructive,
    }


# ============================ 注册表 ============================
# 说明：env=dev  → MOC2.0（config/env/dev.yaml）
#       env=j43  → MOC1.5（config/env/j43.yaml）
TESTS: Dict[str, Dict[str, Any]] = {}


def _register(entry: Dict[str, Any]) -> None:
    tid = entry["test_id"]
    if tid in TESTS:
        raise ValueError(f"测试项 test_id 重复注册: {tid}")
    TESTS[tid] = entry


# ---------- MOC 2.0（只读） ----------
_register(_entry(
    "MOC2_0_FCT", "FRU_CHECK", "FRU_CHECK", "FRU 信息校验", 10,
    "ipmitool fru print 0/1，校验 CPU/FPGA 板 FRU 必填字段齐全且非空",
    env="dev"))

_register(_entry(
    "MOC2_0_FCT", "I2C_Scan_Test", "I2C_SCAN", "I2C 总线扫描", 11,
    "扫描 MOC 板 I2C 总线，检查器件应答是否正常",
    env="dev"))

_register(_entry(
    "MOC2_0_FCT", "USB3_0_CHECK", "USB3_0_CHECK", "USB 3.0 设备检查", 15,
    "检查 USB 3.0 控制器与设备是否正常枚举",
    env="dev"))

_register(_entry(
    "MOC2_0_FCT", "CHECK_USER_LIST", "CHECK_USER_LIST", "BMC 用户列表检查", 15,
    "ipmitool user list，检查 BMC 用户配置是否与基线一致",
    env="dev"))

_register(_entry(
    "MOC2_0_FCT", "RTC_CLOCK_CHECK", "RTC_CLOCK_CHECK", "RTC 时间校验", 20,
    "读取 BMC RTC 时间并与 OS 时间比对，检查时间偏差是否超阈值",
    env="dev"))

# ---------- MOC 1.5（只读） ----------
_register(_entry(
    "MOC1_5_FCT", "SDR_DUMP_MOC", "SDR_DUMP_MOC", "SDR 传感器转储", 12,
    "ipmitool sdr list，导出并检查传感器状态（不在 ok/ns 的判异常）",
    env="j43"))

_register(_entry(
    "MOC1_5_FCT", "VPD_CHECK_FOR_CPU_BOARD", "VPD_CPU_BOARD", "CPU 板 VPD 校验", 10,
    "读取 CPU 板 FRU/VPD，校验关键字段与基线一致",
    env="j43"))

_register(_entry(
    "MOC1_5_FCT", "SCAN_PCI_DEVICE_SERVER_OS", "SCAN_PCI_SERVER_OS", "服务器 PCIe 设备扫描", 15,
    "在服务器 OS 侧 lspci，检查 MOC 卡与关键 PCIe 设备是否正常识别",
    env="j43"))


# ============================ 对外接口 ============================

def list_tests() -> List[Dict[str, Any]]:
    """列出全部测试项（不含 func 对象，可直接 JSON 序列化）。"""
    return [
        {
            "test_id": e["test_id"],
            "name": e["name"],
            "timeout": e["timeout"],
            "description": e["description"],
            "package": e.get("package", ""),
            "env": e.get("env", "dev"),
            "destructive": bool(e.get("destructive", False)),
        }
        for e in TESTS.values()
    ]


def get_test(test_id: str) -> Optional[Dict[str, Any]]:
    """按 test_id 取完整注册项（含 func），不存在返回 None。"""
    return TESTS.get(test_id)


def exists(test_id: str) -> bool:
    return test_id in TESTS


# ==================== 暂不注册：会改变 DUT 状态的用例 ====================
# 这些用例一旦通过 HTTP 暴露，一个 curl 就能改板子状态（清 SEL / 改 RTC /
# 写 FRU / 刷固件 / 点灯）。需负责人确认后再放开，并建议同时加鉴权。
#
# _register(_entry("MOC2_0_FCT", "UPDATE_BOARD_MFG_DATE", "UPDATE_BOARD_MFG_DATE", ...,
#                  destructive=True))          # 改写主板制造日期
# _register(_entry("MOC2_0_FCT", "RTC_CLOCK_SET_Mega",  "RTC_CLOCK_SET", ...,
#                  destructive=True))          # 修改 BMC RTC
# _register(_entry("MOC2_0_FCT", "LINUX_EXEC_DMESG_CLEAR", "DMESG_CLEAR", ...,
#                  destructive=True))          # 清 dmesg
# _register(_entry("MOC2_0_FCT", "LINUX_EXEC_SEL_CLEAR",   "SEL_CLEAR", ...,
#                  destructive=True))          # 清 SEL
# _register(_entry("MOC2_0_FCT", "LED_POWER_ON",  "LED_ON", ..., destructive=True))
# _register(_entry("MOC2_0_FCT", "LED_POWER_OFF", "LED_OFF", ..., destructive=True))
# _register(_entry("MOC2_0_FCT", "SSD_FW_CHECK", ...))            # 视实现可能只读，待确认
# _register(_entry("MOC1_5_FCT", "FPGA_IMAGE_CHECK_MOC", ..., destructive=True))
#   # 该用例会尝试 i2cset 写入 FPGA，写失败仅告警，属半写操作，暂不暴露
# _register(_entry("MOC1_5_FCT", "LINUX_EXEC_SEL_CLEAR", "SEL_CLEAR", ...,
#                  destructive=True))


if __name__ == "__main__":
    print(f"已注册 {len(TESTS)} 项测试：")
    for item in list_tests():
        print(f"  {item['test_id']:<18} {item['name']:<22} "
              f"timeout={item['timeout']:<4} env={item['env']:<5} {item['package']}")
