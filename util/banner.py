from config.settings import PLATFORM_NAME, BUILD_VERSION, COPYRIGHT
from Log.logger import logger
from config.result import Result

# ==================== 顶部横幅的字母画 ====================
# 每个字母固定 7 行、宽 9 列，字母之间用 3 个空格连接，整体在 86 列宽的框内居中。
# 想改字（比如换回 MOC 或换成别的词），只改 _WORD 即可；
# 词里出现 _LETTERS 没有的字符会直接报错，避免静默输出错位的图案。

_LETTERS = {
    "T": (
        "#########",
        "#########",
        "   ###   ",
        "   ###   ",
        "   ###   ",
        "   ###   ",
        "   ###   ",
    ),
    "E": (
        "#########",
        "#########",
        "###      ",
        "#######  ",
        "###      ",
        "#########",
        "#########",
    ),
    "S": (
        "  #######",
        " ########",
        "###      ",
        " ####### ",
        "      ###",
        "######## ",
        " ####### ",
    ),
}

#: 横幅上显示的字母画内容
_WORD = "TEST"

_BANNER_WIDTH = 86


def _render_word(word: str = _WORD) -> list:
    """把 _WORD 渲染成多行字符画（每行已按 86 列居中）。"""
    missing = sorted({ch for ch in word if ch not in _LETTERS})
    if missing:
        raise ValueError(f"横幅字母画里没有这些字符: {missing}（请在 _LETTERS 中补充）")

    rows = []
    height = len(next(iter(_LETTERS.values())))
    for i in range(height):
        rows.append("   ".join(_LETTERS[ch][i] for ch in word))
    return rows


def print_banner():
    C = "\033[96m"
    R = "\033[0m"
    W = _BANNER_WIDTH

    lines = [f"{C}********************************** Platform INFO **************************************{R}",
             f"{C}{' ' * W}{R}"]

    for row in _render_word():
        lines.append(f"{C}{row.center(W)}{R}")

    lines.append(f"{C}{' ' * W}{R}")
    for text in (f"Test Platform : {PLATFORM_NAME}",
                 f"Build Version : {BUILD_VERSION}",
                 f"# {COPYRIGHT} #"):
        lines.append(f"{C}{text.center(W)}{R}")
    lines.append(f"{C}{'*' * 88}{R}")

    for line in lines:
        logger.info(line)


# ==================== 汇总横幅的字母画 ====================
# 与顶部横幅同一套思路：每个字母固定 11 行、宽 9 列，第 i 行由各字母的第 i 行
# 拼接而成，因此每行**字符宽度严格一致**，在任何等宽字体下都不会错位。
# 旧版本是手敲空格的 11 行字符串，实测行宽在 66~76 之间浮动，终端里看就是歪的；
# 再用 X 填充，整块看起来非常接近乱码。
# 用 # 而不是色块字符，是因为日志要能被 GBK 终端正常显示。

_SUMMARY_WIDTH = 90

_BIG_GLYPHS = {
    "F": ("#########", "#########", "###      ", "###      ", "###      ",
          "#######  ", "#######  ", "###      ", "###      ", "###      ", "###      "),
    "A": ("   ###   ", "  #####  ", " ### ### ", "###   ###", "###   ###",
          "#########", "#########", "###   ###", "###   ###", "###   ###", "###   ###"),
    "I": ("#########", "#########", "   ###   ", "   ###   ", "   ###   ",
          "   ###   ", "   ###   ", "   ###   ", "   ###   ", "   ###   ", "#########"),
    "L": ("###      ", "###      ", "###      ", "###      ", "###      ",
          "###      ", "###      ", "###      ", "###      ", "###      ", "#########"),
    "P": ("######## ", "#########", "###   ###", "###   ###", "###   ###",
          "#########", "######## ", "###      ", "###      ", "###      ", "###      "),
    "S": (" ####### ", "######## ", "###      ", "###      ", "###      ",
          " ####### ", "  #######", "      ###", "      ###", "###   ###", " ####### "),
}


def _render_big(word, gap=3):
    """把单词渲染成等宽字符画行（每行长度相同，可直接居中）。"""
    glyphs = []
    for ch in word:
        g = _BIG_GLYPHS.get(ch)
        if g is None:
            raise ValueError("汇总横幅字母画里没有字符: %r" % (ch,))
        if len(set(len(row) for row in g)) != 1:
            raise ValueError("字母 %r 的字形内各行宽度不一致" % (ch,))
        glyphs.append(g)
    if len(set(len(g) for g in glyphs)) != 1:
        raise ValueError("参与拼接的字母字形高度不一致")
    sep = " " * gap
    rows = [sep.join(g[i] for g in glyphs) for i in range(len(glyphs[0]))]
    return [row.center(_SUMMARY_WIDTH) for row in rows]


def print_summary_and_banner(all_results):
    C = "\033[96m"; R = "\033[0m"; G = "\033[92m"; Y = "\033[93m"; RED = "\033[91m"
    logger.info(f"{C}测试结果汇总：{R}")
    for cid, mod, status, msg, dur in all_results:
        if status == Result.PASS: color = G
        elif status in (Result.FAIL, Result.ERROR): color = RED
        elif status == Result.SKIP: color = Y
        else: color = R
        logger.info(f"{color}\t({cid}) {mod} ==> {status}    [耗时: {dur:.2f}s]{R}")

    has_fail = any(s in (Result.FAIL, Result.ERROR) for _,_,s,_,_ in all_results)
    bc = RED if has_fail else G
    word = "FAIL" if has_fail else "PASS"
    label = "TEST COMPLETED" if has_fail else "ALL TESTS PASSED"
    rule = "=" * _SUMMARY_WIDTH

    banner = f"\n{bc}{rule}{R}\n{bc}{label.center(_SUMMARY_WIDTH)}{R}\n{bc}{rule}{R}\n"
    art = "".join(f"{bc}{row}{R}\n" for row in _render_big(word))
    banner += art
    banner += f"{bc}{rule}{R}\n{bc}{label.center(_SUMMARY_WIDTH)}{R}\n{bc}{rule}{R}\n"
    for line in banner.strip().splitlines():
        logger.info(line)