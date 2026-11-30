import os, sys, time, yaml, importlib, traceback
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from Log.logger import logger, get_case_logger, set_run_log_dir, attach_case_handler, detach_case_handler, write_case_log
from config.settings import LOG_DIR, TEST_PLAN_FILE, TESTCASE_DIR, SUITE_NAME, get_test_log_dir, get_round_dir_name, get_sn
from config.result import Result
from util.report import generate_junit_report
from util.html_report import generate_html_report
from util.common import set_case_logger, clear_case_logger

# 说明：用例超时不再依赖 func_timeout（其底层用 SIGALRM，Windows 不可用、
# 线程内不可用），统一改为「独立子进程 + join(timeout) + terminate」方案，
# 见 run_module_test()。


def run_module_test(module_name, timeout_sec, case_id, run_dir):
    """
    在独立子进程中执行用例 run_test()，返回 (status, fail_msg)

    子进程方案一次性解决三个问题：
      1) 超时可强杀：不再依赖 func_timeout/SIGALRM（Windows 无 SIGALRM；
         Python 的 signal 只能在主线程使用），改用 p.join(timeout) + p.terminate()；
      2) 用例隔离：每个用例独立解释器，importlib 模块缓存与全局状态不残留；
      3) 日志竞态：attach/detach_case_handler 只在子进程内单线程使用，
         并行执行时不再互相污染。
    """
    import multiprocessing as mp

    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    p = ctx.Process(
        target=_case_worker,
        args=(module_name, case_id, str(run_dir), q),
        name=f"case-{case_id}-{module_name}",
    )
    p.start()

    # 超时控制：join(timeout)，timeout_sec 为 None 时不限制
    p.join(timeout_sec if timeout_sec is not None else None)

    if p.is_alive():
        p.terminate()
        p.join(5)
        msg = f"测试超时（{timeout_sec} 秒），用例进程已强制终止"
        logger.error(f"[{case_id}] {module_name} {msg}")
        write_case_log(module_name, case_id, f"[ERROR] {msg}")
        return Result.FAIL, msg

    try:
        status, msg = q.get(timeout=10)
    except Exception:
        status = Result.ERROR
        msg = f"用例子进程异常退出（exit code={p.exitcode}）"
        logger.error(f"[{case_id}] {module_name} {msg}")
        write_case_log(module_name, case_id, f"[ERROR] {msg}")
    return status, msg


def _case_worker(module_name, case_id, run_dir, q):
    """子进程入口：重建日志环境后执行单个用例 run_test()，结果放入队列。"""
    try:
        set_run_log_dir(run_dir)
    except Exception:
        pass

    case_logger = get_case_logger(module_name, case_id)
    set_case_logger(case_logger)
    # 主 logger（用例脚本使用）内容同时写入 case 日志文件；本函数只在子进程
    # 单线程内调用 attach/detach，并行执行时无全局 handler 竞态。
    attach_case_handler(module_name, case_id)

    start_time = time.time()
    status = Result.ERROR
    msg = "未知错误"

    try:
        # ========== 用例开始横幅 ==========
        logger.info("")
        logger.info("\033[96m========================================\033[0m")
        logger.info("########################## TEST CASE ##########################")
        logger.info(f"Run Case : {module_name} TEST, case id -> {case_id}")
        logger.info("################################################################")

        try:
            # 基于 TESTCASE_DIR 相对 BASE_DIR 计算 import 前缀
            # testcase/ → 'testcase'
            # testcase/FCT_Demo/ → 'testcase.FCT_Demo'
            # MOC1_5_FCT/ → 'MOC1_5_FCT'
            try:
                _rel = Path(TESTCASE_DIR).relative_to(BASE_DIR)
                _import_prefix = ".".join(_rel.parts)
            except ValueError:
                _import_prefix = Path(TESTCASE_DIR).name
            _import_path = f"{_import_prefix}.{module_name}"
            module = importlib.import_module(_import_path)
        except Exception:
            msg = f"导入模块失败: {_import_path}\n{traceback.format_exc()}"
            case_logger.error(msg)
            return

        if not hasattr(module, 'run_test') or not callable(module.run_test):
            msg = f"模块 {module_name} 未定义 run_test() 函数"
            case_logger.error(msg)
            return

        ret = module.run_test()
        if not isinstance(ret, (tuple, list)) or len(ret) != 2:
            msg = f"run_test() 返回值异常（应为 (Result, msg)，实际: {ret!r}）"
            case_logger.error(msg)
            status = Result.ERROR
        else:
            status, msg = ret

        valid = [Result.PASS, Result.FAIL, Result.ERROR, Result.SKIP]
        if status not in valid:
            msg = f"run_test() 返回非法状态: {status}"
            case_logger.error(msg)
            status = Result.ERROR
    except Exception:
        msg = f"未处理异常: {traceback.format_exc()}"
        case_logger.error(msg)
        status = Result.ERROR
    finally:
        # ========== 用例结束横幅 ==========
        logger.info("########################## TEST CASE END ######################")
        logger.info(f"Finish Case : {module_name} TEST, case id -> {case_id}")
        logger.info(f"Result : {status} | fail_msg: {msg} | Elapsed Time : {time.time() - start_time:.3f}s")
        logger.info("################################################################")
        clear_case_logger()
        detach_case_handler()
        try:
            q.put((status, msg))
        except Exception:
            pass


def execute_single_test(item, test_id, run_dir):
    """
    执行一个测试项，返回 (case_id, module, status, msg, duration)
    """
    module_name = item['module']
    case_id = item['id']

    # 超时处理
    timeout_raw = item.get('timeout', None)
    if timeout_raw == "NA" or timeout_raw is None:
        timeout_sec = None
    else:
        try:
            timeout_sec = float(timeout_raw)
        except ValueError:
            timeout_sec = None


    retry = int(item.get('retry', 0))
    max_attempts = retry + 1

    final_status = Result.FAIL
    final_msg = ""
    start_time = time.time()

    # 交互用例在离线模式下直接跳过（标记为 SKIP）
    if item.get('interaction') and item.get('interaction_id'):
        logger.info(f"离线模式：跳过交互用例 [{case_id}] {module_name}")
        return case_id, module_name, Result.SKIP, "离线模式跳过交互", 0

    # 普通执行（可能带重试）
    for attempt in range(1, max_attempts + 1):
        if attempt > 1:
            logger.info(f"--- [{case_id}] 第 {attempt} 次重试 {module_name} ---")
        status, msg = run_module_test(module_name, timeout_sec, case_id, run_dir)
        if status == Result.PASS or status == Result.ERROR:
            final_status = status
            final_msg = msg
            break
        final_status = status
        final_msg = msg

    # ========== 人工确认(弹窗) ==========
    # 仅在用例执行 PASS 时触发; 命令失败/异常不弹窗, 保持原 FAIL/ERROR 结果。
    # 弹窗在用例子进程之外执行, 不受用例 timeout 限制, 无限等待操作员确认。
    # YES -> 保持 PASS; NO / 关闭窗口 -> FAIL。并行线程内无法弹 tkinter, 自动降级控制台确认。
    confirm_cfg = item.get('confirm') or {}
    if final_status == Result.PASS and confirm_cfg:
        import threading
        from util.confirm_dialog import ask_yes_no
        title = confirm_cfg.get('title') or f"[{case_id}] {module_name} 人工确认"
        message = confirm_cfg.get('message') or \
            f"用例 [{case_id}] {module_name} 执行完成，请确认结果。\nYES=正常(PASS) / NO=异常(FAIL)"
        non_main_thread = threading.current_thread() is not threading.main_thread()
        if non_main_thread:
            logger.warning(f"[{case_id}] 并行执行中无法弹出 GUI 确认框，降级为控制台确认")
        logger.info(f"[{case_id}] 等待人工确认: {title}")
        ok, reason = ask_yes_no(title, message, force_console=non_main_thread)
        logger.info(f"[{case_id}] 人工确认结果: {reason} -> {'PASS' if ok else 'FAIL'}")
        write_case_log(module_name, case_id,
                       f"[CONFIRM] 人工确认: {reason} -> {'PASS' if ok else 'FAIL'}")
        final_msg = f"{final_msg}; 人工确认: {reason}"
        if not ok:
            final_status = Result.FAIL

    duration = time.time() - start_time
    return case_id, module_name, final_status, final_msg, duration


def execute_plan():
    """
    主执行流程：解析 YAML，分组，按序或并行执行，生成报告
    """
    test_start_time = datetime.now()
    if not TEST_PLAN_FILE.exists():
        logger.error(f"测试计划文件不存在: {TEST_PLAN_FILE}")
        sys.exit(1)

    with open(TEST_PLAN_FILE, 'r', encoding='utf-8') as f:
        config = yaml.safe_load(f)

    tests = config.get('tests', [])
    if not tests:
        logger.warning("测试计划为空！")
        sys.exit(0)

    # 处理 id：转为字符串，并检查唯一性
    for item in tests:
        if 'id' not in item:
            item['id'] = item['module']
        item['id'] = str(item['id'])

    ids = [item['id'] for item in tests]
    if len(ids) != len(set(ids)):
        logger.error("测试计划中存在重复的 id，请修改配置文件！")
        sys.exit(1)

    # 按 parallel 字段分组
    groups = []
    current_group = []
    current_parallel = None
    for item in tests:
        is_parallel = item.get('parallel', False)
        if current_parallel is None:
            current_group.append(item)
            current_parallel = is_parallel
        elif is_parallel == current_parallel:
            current_group.append(item)
        else:
            groups.append((current_parallel, current_group))
            current_group = [item]
            current_parallel = is_parallel
    if current_group:
        groups.append((current_parallel, current_group))

    # 离线模式标识
    test_id = "offline_demo"

    # ★ 打印平台横幅
    from util.banner import print_banner
    print_banner()

    # ★ 创建本轮次归档目录 logs/<MOC版本>_runs/<开始时间戳>/，本轮全部 log 与报告均写入其中
    # 版本由 --suite 决定: v1.5→MOC1_5_runs, v2.0→MOC2_0_runs, 无 suite→默认 MOC1_5_runs
    # 已扫码绑定 SN(formal 模式)时目录名带 SN 前缀; 时间戳优先用 run_test.py 透传的 MOC_RUN_ID
    os.makedirs(LOG_DIR, exist_ok=True)
    _run_stamp = os.environ.get("MOC_RUN_ID", "").strip() or test_start_time.strftime("%Y-%m-%d_%H-%M-%S")
    run_dir = set_run_log_dir(get_test_log_dir('runs') / get_round_dir_name(_run_stamp))
    logger.info(f"本轮日志目录: {run_dir}")

    logger.info(f"==================== 自动化测试开始 (离线模式) ====================")
    logger.info(f"开始时间: {test_start_time.strftime('%Y-%m-%d %H:%M:%S')}")

    # 单步结果字形：每测完一个 case 立刻打印，不用等整轮结束
    from util.banner import print_case_result

    all_results = []
    final_exit_code = 0
    stop_all = False

    for is_parallel, group in groups:
        if stop_all:
            break

        if is_parallel:
            logger.info("进入并行执行组: " + ", ".join(
                [f"{i['id']}({i['module']})" for i in group]))
            with ThreadPoolExecutor(max_workers=len(group)) as executor:
                future_to_item = {}
                for item in group:
                    if not item.get('enable', True):
                        logger.info(f"[跳过] {item['id']} ({item['module']}) (enable=false)")
                        all_results.append((item['id'], item['module'], Result.SKIP, "disabled", 0))
                        print_case_result(item['id'], item['module'], Result.SKIP, 0)
                        continue
                    future = executor.submit(execute_single_test, item, test_id, run_dir)
                    future_to_item[future] = item

                for future in as_completed(future_to_item):
                    item = future_to_item[future]
                    res = future.result()
                    all_results.append(res)
                    cid, mod, status, msg, dur = res
                    logger.info(f"[结果] [{cid}] {mod} -> {status}, fail_msg: {msg} (耗时 {dur:.2f}s)")
                    print_case_result(cid, mod, status, dur)
                    if status in (Result.FAIL, Result.ERROR):
                        final_exit_code = 1
                        if not item.get('fail_continue', False):
                            logger.warning(f"[{cid}] 失败且 fail_continue=false，停止执行后续所有用例")
                            stop_all = True
        else:
            for item in group:
                if not item.get('enable', True):
                    logger.info(f"[跳过] [{item['id']}] {item['module']} (enable=false)")
                    all_results.append((item['id'], item['module'], Result.SKIP, "disabled", 0))
                    print_case_result(item['id'], item['module'], Result.SKIP, 0)
                    continue

                res = execute_single_test(item, test_id, run_dir)
                all_results.append(res)
                cid, mod, status, msg, dur = res
                logger.info(f"[结果] [{cid}] {mod} -> {status}, fail_msg: {msg} (耗时 {dur:.2f}s)")
                print_case_result(cid, mod, status, dur)

                if status in (Result.FAIL, Result.ERROR):
                    final_exit_code = 1
                    if not item.get('fail_continue', False):
                        logger.warning(f"[{cid}] 失败且 fail_continue=false，停止执行后续所有用例")
                        stop_all = True
                        break

            if stop_all:
                break

    test_end_time = datetime.now()
    total_time = (test_end_time - test_start_time).total_seconds()

    # ========== 生成 JUnit XML 报告（写入本轮目录，并在 logs/ 根保留最新副本） ==========
    report_path = run_dir / "test_report.xml"
    generate_junit_report(all_results, str(report_path))
    logger.info(f"JUnit XML 报告已生成: {report_path}")

    # ========== 生成 HTML 报告 ==========
    html_path = run_dir / "test_report.html"
    test_info = {
        "project": os.getenv("PROJECT", "Ali MOC-FIX"),
        "product": os.getenv("PRODUCT", "MOC1.5&&2.0"),
        # 序列号: 优先取扫码绑定的 MOCcard_SN(MOC_SN 环境变量, 由 run_test.py 绑定后透传);
        # 未绑定(debug 模式)时回退手工 SN 环境变量, 最后 unknown
        "sn": get_sn() or os.getenv("SN", "") or "unknown",
        "start_time": test_start_time.strftime("%Y-%m-%d %H:%M:%S"),
        "end_time": test_end_time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_time": total_time
    }
    generate_html_report(all_results, str(html_path), test_info=test_info)
    logger.info(f"HTML 报告已生成: {html_path}")

    # 根目录保留最新报告副本，方便直接查看
    import shutil
    shutil.copy2(str(html_path), str(LOG_DIR / "test_report.html"))
    shutil.copy2(str(report_path), str(LOG_DIR / "test_report.xml"))

    # ========== 控制台汇总横幅 ==========
    from util.banner import print_summary_and_banner
    print_summary_and_banner(all_results)

    # ========== 统一关闭全部 SSH 长连接(测试结束) ==========
    from tool.session_manager import SessionManager
    SessionManager.close_all()
    logger.info("全部 SSH 长连接已统一关闭")

    logger.info(f"测试结束时间: {test_end_time.strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info(f"总耗时: {total_time:.2f}s")
    sys.exit(final_exit_code)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", type=str, default=None)
    parser.add_argument("--env-file", type=str, default=None,
                        help="动态 env 文件路径(多DUT模式, 覆盖 config/env/ 下的默认配置)")
    args = parser.parse_args()

    if args.env_file:
        from config.settings import set_env_file
        set_env_file(args.env_file)

    if args.suite:
        from config.settings import SUITE_DIR, BASE_DIR as SETTINGS_BASE_DIR
        import config.settings as _settings
        _suite_file = SUITE_DIR / f"{args.suite}.yaml"
        if _suite_file.exists():
            with open(_suite_file, 'r', encoding='utf-8') as f:
                _sc = yaml.safe_load(f) or {}
            _settings.SUITE_NAME = args.suite
            if _sc.get("test_plan"):
                _settings.TEST_PLAN_FILE = SETTINGS_BASE_DIR / "config" / _sc["test_plan"]
            if _sc.get("testcase_dir"):
                _settings.TESTCASE_DIR = SETTINGS_BASE_DIR / _sc["testcase_dir"]

    try:
        execute_plan()
    except KeyboardInterrupt:
        from tool.session_manager import SessionManager
        SessionManager.close_all()
        raise