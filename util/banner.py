import os

from config.settings import PLATFORM_NAME, BUILD_VERSION, COPYRIGHT
from Log.logger import logger
from config.result import Result

# ==================== 点阵字形横幅 ====================
# 为什么用 ▮ + 全角空格（U+25AE + U+3000）：
#   等宽字体里 ASCII 空格比 # 窄、比例字体里 # 又比空格宽，
#   "用 # 拼字"在非等宽环境必然被拉歪（现场两次反馈的根因）。
#   实测这两个字符在 Arial / 微软雅黑 / Consolas / Segoe UI 里**都是 1 em**，
#   所以整幅字就是一个不会随字体漂移的方格网，任何查看器里都不变形。
#
# 注意：一个格子 = 1 个字符，但显示宽度是 2 列（等宽字体下也是 2 列），
# 居中必须按"显示宽度"算，不能用 str.center。

_INK = "▮"          # 实心竖块（1 em）
_BG = "\u3000"      # 全角空格（1 em，与 _INK 同宽）

#: 7 行大字形，用于开始横幅与最终结果
_FONT7 = {
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "E": ("#####", "#....", "####.", "#....", "#....", "#....", "#####"),
    "S": (".####", "#....", "#....", ".###.", "....#", "....#", "####."),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "A": ("..#..", ".#.#.", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
}

_WIDTH = 88
_GAP = 1            # 字母之间空 1 个格子

#: 每个 case 前面是否打印小字形。测试项很多（v2.0 有 33 项）时
#: 每个 case 占 5 行，日志会明显变长；设 MOC_CASE_GLYPH=0 可退回单行。
_CASE_GLYPH = os.environ.get("MOC_CASE_GLYPH", "1") != "0"


def _cell(ch: str) -> str:
    return _INK if ch == "#" else _BG


def _glyph_rows(word: str, font: dict) -> list:
    """把单词渲染成点阵行（未居中、未加文本）。"""
    missing = sorted({ch for ch in word if ch not in font})
    if missing:
        raise ValueError("字形表里没有这些字符: %s" % missing)
    height = len(next(iter(font.values())))
    rows = []
    for i in range(height):
        parts = ["".join(_cell(c) for c in font[ch][i]) for ch in word]
        rows.append((_BG * _GAP).join(parts))
    return rows


def _disp_width(text: str) -> int:
    """显示宽度：一个字形的格子占 2 列，其余按全角/半角估算。"""
    w = 0
    for ch in text:
        if ch in (_INK, _BG):
            w += 2
        else:
            w += 2 if ord(ch) > 0x2E7F and not ch.isascii() else 1
    return w


def _center(text: str, width: int = _WIDTH) -> str:
    pad = max(0, width - _disp_width(text))
    left = pad // 2
    return " " * left + text + " " * (pad - left)


def _rule(ch: str = "=") -> str:
    return ch * _WIDTH


def print_banner():
    """启动横幅：点阵 TEST + 平台信息。"""
    for row in _glyph_rows("TEST", _FONT7):
        logger.info(_center(row))
    logger.info(_center(""))
    logger.info(_center("TEST PLATFORM  ·  " + PLATFORM_NAME))
    logger.info(_center("Build Version : " + BUILD_VERSION))
    logger.info(_center("# " + COPYRIGHT + " #"))


def _case_line(word: str, text: str) -> list:
    """给单个 case 生成 7 行字形，文本接在中间行右侧。

    和大字用同一套 5x7 字模：4x5 的小字在 12px 下认不出来，
    多两行换"一眼能看清"是值得的。
    """
    rows = _glyph_rows(word, _FONT7)
    mid = len(rows) // 2
    rows[mid] = rows[mid] + _BG * 2 + text
    return rows


def _counts(all_results):
    c = {"PASS": 0, "FAIL": 0, "ERROR": 0, "SKIP": 0}
    for _cid, _mod, status, _msg, _dur in all_results:
        key = str(status).upper()
        if key in c:
            c[key] += 1
    c["TOTAL"] = len(all_results)
    return c


def print_case_result(cid, mod, status, dur):
    """单个 case 测完立刻打印它的结果字形。

    为什么要在这里打而不是等全部跑完：一轮 33 项可能要几十分钟，
    现场盯日志时想马上看到"这一项过了没有"，而不是等结尾的汇总表。
    """
    word = str(status).upper()
    if word not in ("PASS", "FAIL", "SKIP", "ERROR"):
        word = "FAIL"
    text = "(%s) %s    [耗时: %.2fs]" % (cid, mod, dur)
    if _CASE_GLYPH:
        for line in _case_line(word, text):
            logger.info(line)
    else:
        logger.info(text)


def print_summary_and_banner(all_results):
    """整轮结束：只打印最终结果的大字形 + 统计（单步字形已在执行时逐条打过）。"""
    c = _counts(all_results)
    has_fail = c["FAIL"] or c["ERROR"]
    result = "FAIL" if has_fail else "PASS"
    label = "TEST COMPLETED" if has_fail else "ALL TESTS PASSED"
    rate = (c["PASS"] / c["TOTAL"] * 100) if c["TOTAL"] else 0.0

    logger.info("")
    for row in _glyph_rows(result, _FONT7):
        logger.info(_center(row))
    logger.info("")
    logger.info(_center(label))
    logger.info(_center("PASS %d ｜ FAIL %d ｜ ERROR %d ｜ SKIP %d ｜ TOTAL %d ｜ 通过率 %.1f%%"
                        % (c["PASS"], c["FAIL"], c["ERROR"], c["SKIP"], c["TOTAL"], rate)))
