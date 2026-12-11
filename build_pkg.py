#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kunlun 测试平台 pyc 封装脚本(方案 A,仿 kingkong compile_all.sh)
- 把源码目录编译为 .pyc,删除 .py 源码,打包成离线 zip
- 目标机需安装与打包机相同版本的 Python 3 + 依赖(paramiko/pyyaml 等)
用法:
    python3 build_pkg.py --src D:\\kunlun --out dist\\kunlun_linux.zip
    python3 build_pkg.py --src /home/tester/kunlun --out kunlun_pkg.zip [--keep-source]
参数:
    --src         源码目录(默认: 本脚本所在目录)
    --out         输出 zip 路径(默认: <src>/dist/kunlun_pkg_<时间戳>.zip)
    --keep-source 保留构建目录中的源码(默认删除,与金刚包一致)
"""

import argparse
import compileall
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

EXCLUDE_DIRS = {'.venv', '.git', '.idea', '__pycache__', 'dist', 'logs', 'runs',
                '.pytest_cache',
                # .git 的 pre-scrub 备份：里面是一整个 .git 目录（406 个文件），
                # 之前没排除，导致每次打包都把这坨备份塞进 zip
                '.git_pre_scrub_backup',
                # 文档备份目录（.doc_backup_<日期>），按前缀匹配，以后新增的也能覆盖
                '.doc_backup_'}
# replay_pid*.log 为 py-spy/调试过程残留日志,不入包
EXCLUDE_FILES = {'build_pkg.py', 'replay_*.log'}

# 打包后冒烟测试脚本(临时写入构建目录,验证 pyc-only 环境下 spawn 子进程执行用例机制正常)
SMOKE_SCRIPT = '''# -*- coding: utf-8 -*-
"""打包自检(临时文件,不入包): 验证 pyc 模块导入 + spawn 子进程用例执行。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _run():
    from Log.logger import set_run_log_dir
    from TestRunner import run_module_test

    run_dir = tempfile.mkdtemp(prefix="smoke_")
    set_run_log_dir(run_dir)
    status, msg = run_module_test("__smoke_case__", 5, "smoke001", run_dir)
    print("SMOKE_RESULT:", status, msg)
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(_run())
'''


def smoke_test(build_dir: Path) -> bool:
    """在 pyc-only 构建目录内做冒烟测试。

    覆盖目标机运行的两条关键路径:
      1) pyc 模块可导入(PathFinder/SourcelessFileLoader 加载 .pyc);
      2) 用例子进程化机制正常: multiprocessing spawn 拉起 _case_worker,
         经 Queue 回传 (status, msg)。
    测试用例使用临时写入的源码假用例(不入包),验证后清理。
    """
    smoke_py = build_dir / 'smoke_test.py'
    smoke_case = build_dir / 'testcase' / '__smoke_case__.py'
    try:
        smoke_py.write_text(SMOKE_SCRIPT, encoding='utf-8')
        smoke_case.write_text('def run_test():\n    return "PASS", "smoke-ok"\n', encoding='utf-8')
        proc = subprocess.run(
            [sys.executable, 'smoke_test.py'],
            cwd=str(build_dir), capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            print(f"[SMOKE] 失败 rc={proc.returncode}\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}")
            return False
        if 'SMOKE_RESULT: PASS' not in proc.stdout:
            print(f"[SMOKE] 结果异常\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}")
            return False
        print("[SMOKE] 通过: pyc 导入 + spawn 子进程用例执行正常")
        return True
    except Exception as e:
        print(f"[SMOKE] 执行异常: {e}")
        return False
    finally:
        for f in (smoke_py, smoke_case):
            try:
                f.unlink()
            except OSError:
                pass
        # 清理冒烟测试产生的编译缓存
        shutil.rmtree(build_dir / '__pycache__', ignore_errors=True)
        shutil.rmtree(build_dir / 'testcase' / '__pycache__', ignore_errors=True)


def build(src: Path, out_zip: Path, keep_source: bool, smoke: bool = True):
    tmp = Path(tempfile.mkdtemp(prefix='kunlun_pkg_'))
    build_dir = tmp / src.name
    print(f"[1/6] 复制源码 {src} -> {build_dir}")
    shutil.copytree(src, build_dir, ignore=shutil.ignore_patterns(
        *[d + '*' for d in EXCLUDE_DIRS], *[f for f in EXCLUDE_FILES]))

    print(f"[2/6] 编译 pyc (python {sys.version_info.major}.{sys.version_info.minor})")
    ok = compileall.compile_dir(str(build_dir), force=True, quiet=1, rx=re.compile(
        r'.*[/\\](\.venv|\.git|__pycache__|dist|logs)[/\\].*'))
    if not ok:
        print("编译存在失败, 继续处理...")

    ver = f"cpython-{sys.version_info.major}{sys.version_info.minor}"
    moved = 0
    for pyc_dir in list(build_dir.rglob('__pycache__')):
        for pyc in pyc_dir.glob(f'*.{ver}.pyc'):
            target = pyc_dir.parent / (pyc.name.replace(f'.{ver}.pyc', '.pyc'))
            shutil.move(str(pyc), str(target))
            moved += 1
        shutil.rmtree(pyc_dir, ignore_errors=True)
    print(f"    移动 {moved} 个 pyc 到源目录同级")

    if not keep_source:
        py_files = list(build_dir.rglob('*.py'))
        for f in py_files:
            f.unlink()
        print(f"[3/6] 删除 {len(py_files)} 个 .py 源码")
    else:
        print("[3/6] 保留源码(--keep-source)")

    if smoke:
        print(f"[4/6] 冒烟测试(验证 pyc 导入 + spawn 子进程执行, 解释器: {sys.executable})")
        if not smoke_test(build_dir):
            print("错误: 冒烟测试未通过, 产物可能无法在目标机运行, 终止打包。")
            print("      如确需跳过, 可加 --no-smoke; 但请先确认子进程化机制在目标环境可用。")
            shutil.rmtree(tmp, ignore_errors=True)
            sys.exit(1)
    else:
        print("[4/6] 跳过冒烟测试(--no-smoke)")

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    print(f"[5/6] 打包 -> {out_zip}")
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(build_dir.rglob('*')):
            if f.is_file():
                zf.write(f, f.relative_to(build_dir).as_posix())
    size_mb = out_zip.stat().st_size / 1024 / 1024
    print(f"[6/6] 完成: {out_zip} ({size_mb:.1f} MB)")

    shutil.rmtree(tmp, ignore_errors=True)
    return out_zip


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=str(Path(__file__).resolve().parent))
    ap.add_argument('--out', default='')
    ap.add_argument('--keep-source', action='store_true')
    ap.add_argument('--no-smoke', action='store_true', help='跳过打包后冒烟测试(默认开启)')
    args = ap.parse_args()

    src = Path(args.src).resolve()
    if not src.is_dir():
        print(f"错误: 源码目录不存在 {src}")
        sys.exit(1)
    out_zip = Path(args.out).resolve() if args.out else (
        src / 'dist' / f"kunlun_pkg_{time.strftime('%Y%m%d_%H%M%S')}.zip")

    zip_path = build(src, out_zip, args.keep_source, smoke=not args.no_smoke)
    print(f"\n打包成功: {zip_path}")


if __name__ == '__main__':
    main()