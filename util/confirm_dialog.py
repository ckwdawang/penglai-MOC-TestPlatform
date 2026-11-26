# -*- coding: utf-8 -*-
"""
人工确认弹窗
--------------
用于 FCT 测试项执行完成后的操作员目检确认(如 LED 灯状态确认)。
- 由 TestRunner 在用例执行完成后调用, 无限等待操作员选择, 必须确认后才进行下一步
- YES -> 保持 PASS; NO / 关闭窗口 -> FAIL
- 窗口初始尺寸读取 env 配置(如 config/env/dev.yaml)的 confirm_dialog 段(width/height),
  未配置时用缺省值; 运行中支持操作员拖动边框缩放(不硬编码锁定大小)
- 无 GUI 环境(如 Linux 无 DISPLAY / tkinter 缺失 / 并行线程内调用)自动降级为控制台输入确认
"""
from Log.logger import logger

DEFAULT_WIDTH = 520
DEFAULT_HEIGHT = 260


def _get_dialog_size():
    """窗口初始尺寸: 优先取 env 配置 confirm_dialog.width/height, 缺省 520x260"""
    try:
        from config.settings import get_env_config
        cfg = get_env_config().get("confirm_dialog") or {}
        width = int(cfg.get("width", DEFAULT_WIDTH))
        height = int(cfg.get("height", DEFAULT_HEIGHT))
    except Exception:
        width, height = DEFAULT_WIDTH, DEFAULT_HEIGHT
    return max(320, width), max(180, height)


def ask_yes_no(title, message, force_console=False):
    """
    弹出人工确认框(模态/置顶/无限等待)

    返回: (ok, reason)
        ok     : True=YES, False=NO/关闭/控制台否定
        reason : YES / NO / CLOSED / CONSOLE_YES / CONSOLE_NO
    """
    if force_console:
        return _console_ask(title, message, "当前环境要求控制台确认")

    try:
        import tkinter as tk
    except Exception as e:
        return _console_ask(title, message, f"tkinter 不可用: {e}")

    try:
        return _tk_ask(tk, title, message)
    except Exception as e:
        # 无 DISPLAY / TclError / 非主线程等 GUI 异常 -> 控制台回退
        return _console_ask(title, message, f"GUI 不可用: {e}")


def _tk_ask(tk, title, message):
    width, height = _get_dialog_size()
    result = {"ok": False, "reason": "CLOSED"}

    root = tk.Tk()
    root.withdraw()
    win = tk.Toplevel(root)
    win.title(title)
    win.attributes("-topmost", True)
    win.resizable(True, True)  # 允许操作员拖动调整大小
    screen_w, screen_h = win.winfo_screenwidth(), win.winfo_screenheight()
    pos_x = max(0, (screen_w - width) // 2)
    pos_y = max(0, (screen_h - height) // 2)
    win.geometry(f"{width}x{height}+{pos_x}+{pos_y}")

    label = tk.Label(win, text=message, justify="left", anchor="nw",
                     wraplength=width - 60, font=("Microsoft YaHei UI", 11),
                     padx=24, pady=20)
    label.pack(fill="both", expand=True)

    def choose(ok, reason):
        result["ok"] = ok
        result["reason"] = reason
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", lambda: choose(False, "CLOSED"))

    btn_frame = tk.Frame(win)
    btn_frame.pack(pady=(0, 18))
    tk.Button(btn_frame, text="YES", width=10, font=("Arial", 11, "bold"),
              command=lambda: choose(True, "YES")).pack(side="left", padx=14)
    tk.Button(btn_frame, text="NO", width=10, font=("Arial", 11, "bold"),
              command=lambda: choose(False, "NO")).pack(side="left", padx=14)

    win.grab_set()  # 模态: 阻止操作员在确认前操作其它界面
    win.focus_force()
    root.wait_window(win)
    root.destroy()
    return result["ok"], result["reason"]


def _console_ask(title, message, why):
    logger.warning(f"[人工确认] GUI 不可用({why}), 降级为控制台确认")
    print("=" * 66)
    print(f"[人工确认] {title}")
    print(message)
    print("=" * 66)
    try:
        answer = input("请输入 YES 或 NO 后回车: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    ok = answer in ("yes", "y")
    reason = "CONSOLE_YES" if ok else "CONSOLE_NO"
    return ok, reason
