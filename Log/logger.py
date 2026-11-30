import logging, os, re, sys
from datetime import datetime
from pathlib import Path
from config.settings import LOG_DIR

_FMT = logging.Formatter("[%(asctime)s][%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

#: 终端颜色控制码（CSI/OSC/双字节转义）
_ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-Z\\-_]"
)


class _StripAnsiFilter(logging.Filter):
    """文件 handler 专用：落地前剥掉 ANSI 颜色码。

    颜色只对控制台有意义。之前彩色 banner 的 `\\033[96m` 被原样写进日志文件，
    用编辑器/浏览器打开就是 `←[96m … ←[0m` 一堆噪声，还会把字符画的行宽搅乱。
    控制台 handler 不加这个过滤器，颜色照旧。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        if "\x1b" in msg:
            record.msg = _ANSI_RE.sub("", msg)
            record.args = ()
        return True


def _new_file_handler(path, level=logging.INFO) -> logging.FileHandler:
    """统一的文件 handler：UTF-8 + 追加 + 剥 ANSI。"""
    fh = logging.FileHandler(path, encoding="utf-8", mode="a")
    fh.setLevel(level)
    fh.setFormatter(_FMT)
    fh.addFilter(_StripAnsiFilter())
    return fh


def setup_logger(name="AutoTest", level=logging.INFO, log_file=None, console=True):
    logger = logging.getLogger(name)
    logger.setLevel(level)
    if not logger.handlers:
        if console:
            ch = logging.StreamHandler(); ch.setLevel(level); ch.setFormatter(_FMT)
            # stdout 被重定向到文件/管道时（平台跑测、CI、服务后台）不要颜色：
            # 这些 ANSI 会原样落进 fct.log，用编辑器打开就是一串 "←[96m"，
            # 行宽也被撑乱。只有真的在终端里（isatty）才保留彩色。
            if not (hasattr(sys.stdout, "isatty") and sys.stdout.isatty()):
                ch.addFilter(_StripAnsiFilter())
            logger.addHandler(ch)
        if log_file is None:
            os.makedirs(LOG_DIR, exist_ok=True)
            log_file = LOG_DIR / "test.log"
        logger.addHandler(_new_file_handler(log_file, level))
    return logger

logger = setup_logger()

# 当前轮次日志目录。模块顶层只初始化一次，之后由 set_run_log_dir() 更新，
# 读取统一走 get_run_log_dir()，避免“顶层定义 + 函数内 global 重定义”导致
# 每次 import 都被重置、且读取方直接依赖可变全局变量的隐患。
_run_log_dir = LOG_DIR

def get_run_log_dir():
    """返回当前轮次日志目录。"""
    return _run_log_dir

def set_run_log_dir(run_dir):
    """将日志输出目录切换到指定轮次目录（logs/<MOC版本>_runs/<时间戳>），并重建主 logger 文件 handler。
    调用前已产生的日志仍保留在原 test.log。"""
    global _run_log_dir
    run_dir = Path(run_dir)
    os.makedirs(run_dir, exist_ok=True)
    _run_log_dir = run_dir
    for h in list(logger.handlers):
        if isinstance(h, logging.FileHandler):
            logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass
    logger.addHandler(_new_file_handler(run_dir / "test.log", logger.level))
    return run_dir

_module_loggers = {}
def _case_log_path(module_name, case_id):
    return get_run_log_dir() / f"{module_name}_{case_id}.log"

def get_case_logger(module_name, case_id):
    run_dir = get_run_log_dir()
    key = (module_name, case_id, str(run_dir))
    if key not in _module_loggers:
        os.makedirs(run_dir, exist_ok=True)
        name = f"{module_name}_{case_id}"
        lg = logging.getLogger(name)
        lg.setLevel(logging.DEBUG)
        # 同名字 logger 可能已被上一轮次使用，重建 file handler 指向当前轮次目录
        for h in list(lg.handlers):
            if isinstance(h, logging.FileHandler):
                lg.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass
        lg.addHandler(_new_file_handler(_case_log_path(module_name, case_id), logging.DEBUG))
        _module_loggers[key] = lg
    return _module_loggers[key]

# 主 logger 临时挂载的 case 文件 handler（用于补全 case 日志内容）
_case_handler = None

def attach_case_handler(module_name, case_id):
    """
    将主 logger（用例脚本使用的 logger）内容同时写入 case 日志文件，
    修复 case 文件 0 字节问题。用例结束后须调用 detach_case_handler()。
    
    """
    global _case_handler
    detach_case_handler()
    os.makedirs(get_run_log_dir(), exist_ok=True)
    fh = _new_file_handler(_case_log_path(module_name, case_id), logging.DEBUG)
    logger.addHandler(fh)
    _case_handler = fh

def detach_case_handler():
    """
    移除主 logger 上的 case 文件 handler。

    """
    global _case_handler
    if _case_handler is not None:
        logger.removeHandler(_case_handler)
        try:
            _case_handler.close()
        except Exception:
            pass
        _case_handler = None


def write_case_log(module_name, case_id, line):
    """
    主进程侧向 case 日志文件补记一行（用于超时/异常提示）。

    用例日志本身由子进程内 attach_case_handler 写入；但用例被超时强杀时
    子进程来不及写日志，由主进程在此补记。主进程对同一 case 只会补记
    一次，无并发竞态。

    """
    try:
        path = _case_log_path(module_name, case_id)
        os.makedirs(path.parent, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write("[%s][INFO] %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), line))
    except Exception:
        pass