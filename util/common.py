import time, threading
from functools import wraps
from Log.logger import logger

def timeit(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        start = time.time()
        result = func(*args, **kwargs)
        logger.info(f"{func.__name__} 执行耗时: {time.time()-start:.3f}s")
        return result
    return wrapper

_local = threading.local()
def set_case_logger(lg): _local.case_logger = lg
def get_case_logger(): return getattr(_local, 'case_logger', logger)
def clear_case_logger():
    if hasattr(_local, 'case_logger'): del _local.case_logger