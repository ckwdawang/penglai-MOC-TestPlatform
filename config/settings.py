import os, sys, yaml, re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"
ENV_DIR = BASE_DIR / "config" / "env"
SUITE_DIR = BASE_DIR / "config" / "suites"

# 默认 FCT 计划(兼容旧调用,即 config/test_plan.yaml)
TEST_PLAN_FILE = BASE_DIR / "config" / "test_plan.yaml"
# 默认用例目录(与 config/test_plan.yaml 的 J43 MOC 1.5 用例一致)
TESTCASE_DIR = BASE_DIR / "MOC1_5_FCT"
SUITE_NAME = None


def _cli_arg(name):
    """从 sys.argv 读取形如 --name value 的参数,不存在返回 None"""
    if name in sys.argv:
        idx = sys.argv.index(name)
        if idx + 1 < len(sys.argv):
            return sys.argv[idx + 1]
    return None


def _load_env_from_path(env_path):
    """从指定路径加载 env 配置并展平为一维 dict(供用例直接读取)"""
    env_path = Path(env_path)
    if not env_path.exists():
        return {}
    with open(env_path, 'r', encoding='utf-8') as f:
        raw = yaml.safe_load(f)
    def replace_env(match):
        return os.environ.get(match.group(1), "")
    def _sub(v):
        if isinstance(v, str):
            return re.sub(r'\$\{(\w+)\}', replace_env, v)
        if isinstance(v, dict):
            return {k: _sub(x) for k, x in v.items()}
        return v
    raw = _sub(raw)
    config = {}
    for k, v in raw.items():
        config[k] = v

    # ===== devices 结构展开为平铺 key(兼容旧用例直接读取)=====
    _devices = config.get("devices") or {}
    _bmc = _devices.get("bmc") or {}
    if _bmc.get("host"): config["ssh_host"] = _bmc["host"]
    if _bmc.get("user"): config["ssh_user"] = _bmc["user"]
    if "pass" in _bmc: config["ssh_pass"] = _bmc["pass"]
    if _bmc.get("serial_port"): config["bmc_serial_port"] = _bmc["serial_port"]
    if _bmc.get("serial_baud"): config["bmc_serial_baud"] = _bmc["serial_baud"]
    _os_dev = _devices.get("os") or {}
    if _os_dev.get("host"): config["ssh_oshost"] = _os_dev["host"]
    if _os_dev.get("user"): config["ssh_osuser"] = _os_dev["user"]
    if "pass" in _os_dev: config["ssh_ospass"] = _os_dev["pass"]
    if _os_dev.get("serial_port"): config["cpu_serial_port"] = _os_dev["serial_port"]
    if _os_dev.get("serial_baud"): config["cpu_serial_baud"] = _os_dev["serial_baud"]
    _pc = _devices.get("pc") or {}
    if _pc.get("host"): config["pc_host"] = _pc["host"]
    if _pc.get("user"): config["pc_user"] = _pc["user"]
    if "pass" in _pc: config["pc_pass"] = _pc["pass"]
    if "local" in _pc: config["pc_local"] = _pc["local"]

    # ===== baseline / global_tools 分区展开为平铺 key(兼容旧用例直接读取)=====
    for _section in ("baseline", "global_tools"):
        for _k, _v in (config.get(_section) or {}).items():
            config[_k] = _v
    return config


def set_env_file(env_path):
    """多DUT模式: 运行时覆盖 ENV_CONFIG(子进程中调用)"""
    global ENV_CONFIG
    ENV_CONFIG = _load_env_from_path(env_path)


# ==================== Suite 选择(--suite,优先级高于 --env)====================
_SUITE_CFG = {}
_suite_arg = _cli_arg("--suite")
if _suite_arg:
    SUITE_NAME = _suite_arg
    _suite_file = SUITE_DIR / f"{SUITE_NAME}.yaml"
    if _suite_file.exists():
        with open(_suite_file, 'r', encoding='utf-8') as f:
            _SUITE_CFG = yaml.safe_load(f) or {}
        # suite 联动: 切换 test_plan / testcase_dir(路径相对项目根)
        if _SUITE_CFG.get("test_plan"):
            TEST_PLAN_FILE = BASE_DIR / "config" / _SUITE_CFG["test_plan"]
        if _SUITE_CFG.get("testcase_dir"):
            TESTCASE_DIR = BASE_DIR / _SUITE_CFG["testcase_dir"]
    else:
        print(f"[settings] 警告: suite '{SUITE_NAME}' 配置文件不存在: {_suite_file}, 使用默认配置")
        SUITE_NAME = None

# 环境选择: --env-file 环境变量(多DUT模式) > --suite 的 env 字段 > --env 参数 > "dev"
_env_file_override = os.environ.get('MOC_ENV_FILE')
if _env_file_override:
    ENV = "dut_pool"
    ENV_CONFIG = _load_env_from_path(_env_file_override)
else:
    ENV = (_SUITE_CFG.get("env") if _SUITE_CFG else None) or _cli_arg("--env") or "dev"
    ENV_CONFIG = _load_env_from_path(ENV_DIR / f"{ENV}.yaml")

# ==================== SN 扫码绑定配置 & FRU 注入 ====================
_SN_BIND_FILE = BASE_DIR / "config" / "sn_bind.yaml"


def _load_sn_bind_config():
    """加载 config/sn_bind.yaml; 文件不存在时返回空配置"""
    if not _SN_BIND_FILE.exists():
        return {}
    with open(_SN_BIND_FILE, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


SN_BIND_CFG = _load_sn_bind_config()


def get_sn_bind_config():
    return SN_BIND_CFG


def get_sn():
    """当前绑定的 SN(MOC_SN 环境变量, 由 run_test.py 绑定成功后设置)"""
    return os.environ.get("MOC_SN", "").strip()


def get_round_dir_name(stamp, sn=None):
    """轮次日志目录名: 已绑定 SN → <SN>_<时间戳>; 未绑定 → <时间戳>"""
    sn = get_sn() if sn is None else (sn or "").strip()
    return f"{sn}_{stamp}" if sn else stamp


# 扫码 SN 注入 FRU 字段(formal 模式绑定后经 MOC_FRU_SN 传给子进程)
_fru_sn = os.environ.get("MOC_FRU_SN", "").strip()
if _fru_sn:
    _fru_cfg = SN_BIND_CFG.get("fru_inject") or {}
    if _fru_cfg.get("enable", True):
        _fru_field = (_fru_cfg.get("field") or "MOCcard_SN").strip()
        ENV_CONFIG[_fru_field] = _fru_sn

def get_env_config():
    return ENV_CONFIG


def env_require(key, hint=None):
    """必填环境配置读取: 缺失/空值时抛出明确异常, 不回落到脚本内置默认值

    用例中所有设备地址/账号类配置统一走此函数, 保证只从 config/env/<env>.yaml 取值。
    历史上脚本内置默认地址(如 ssh_oshost 默认 192.168.1.110)会在配置缺失时静默连到
    另一台设备, 造成"假通过", 故不再提供地址类默认值。

    key:  展平后的配置键(如 ssh_oshost)
    hint: yaml 中的字段路径(如 devices.os.host), 仅用于报错提示
    """
    val = ENV_CONFIG.get(key)
    if val is None or (isinstance(val, str) and not val.strip()):
        where = f"config/env/{ENV}.yaml -> {hint}" if hint else f"config/env/{ENV}.yaml"
        raise ValueError(f"缺少必填环境配置 {key}: 请在 {where} 中配置")
    return val


def get_suite_info():
    """返回当前激活的 suite / 默认 FCT 计划信息(供 run_test.py 使用)"""
    return {
        "name": SUITE_NAME or "default",
        "display_name": (_SUITE_CFG.get("name") if _SUITE_CFG else None) or SUITE_NAME or "Default",
        "env": ENV,
        "test_plan": str(TEST_PLAN_FILE),
        "testcase_dir": str(TESTCASE_DIR),
    }


def get_test_log_dir(kind, version=None):
    """按 MOC 版本返回测试日志目录(四选一)。

    kind:   'runs'(FCT 轮次) / 'kk_run'(KK 轮次)
    version: 'v1.5'|'moc15'|'v2.0'|'moc20'|None
        - v1.5 / moc15 → logs/MOC1_5_runs 或 logs/MOC1_5_kk_run
        - v2.0 / moc20 → logs/MOC2_0_runs 或 logs/MOC2_0_kk_run
        - None         → 按当前 SUITE_NAME 判断, 无 suite 时按用例目录
                         (默认 MOC1_5_FCT → MOC1_5, 兼容旧调用)
    """
    if version in ('v1.5', 'moc15'):
        tag = 'MOC1_5'
    elif version in ('v2.0', 'moc20'):
        tag = 'MOC2_0'
    elif SUITE_NAME in ('v1.5', 'moc15'):
        tag = 'MOC1_5'
    elif SUITE_NAME in ('v2.0', 'moc20'):
        tag = 'MOC2_0'
    else:
        tag = 'MOC2_0' if 'MOC2_0' in Path(TESTCASE_DIR).name else 'MOC1_5'
    return LOG_DIR / f"{tag}_{kind}"

# 平台信息
PLATFORM_NAME = "penglai-testplatform"
BUILD_VERSION = "V4.0.1-offline"
COPYRIGHT = "Copyright©2025|penglai|Cloud Storage Computing Bussiness Group|Test Development Team"
