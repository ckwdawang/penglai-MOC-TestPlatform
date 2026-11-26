# -*- coding: utf-8 -*-
"""日志字节 → 展示文本的唯一入口。

被 app.py（网页日志流）与 run_items.py（测试项解析）共用，
避免两处各写一套导致行为漂移。

设计依据（三条硬约束）：

1. **新日志一定是 UTF-8**。run_runner.py 给子进程强制了
   PYTHONIOENCODING=utf-8，所以正常轮次的整个文件都能严格按 UTF-8 解码。
   既然整块能解，就**不该**再逐行去猜 —— 猜就有猜错的可能。

2. **历史日志存在混合编码**。2026-10 之前的轮次，文件头由本服务写入（UTF-8），
   正文由用户终端启动的子进程写入（GBK）。这类文件整块 UTF-8 会失败，
   只能逐行兜底。

3. **逐行兜底不能用"汉字个数"打分**。这是个已经踩过的坑：
   UTF-8 的「耗时」被按 GBK 误解成「鑰楁椂」——后者同样是 CJK 汉字，
   不仅不会被扣分，字数还比原文多一个，得分必然反超，于是整行乱码。
   改用两条更硬的判据：
     a. 若 UTF-8 严格可解，且其中**没有连续 2 个以上的拉丁扩展/音标字符**，
        直接判为 UTF-8。正常中文日志不会出现连续拉丁扩展字符，
        而 GBK 误解 UTF-8 时必然成片出现（如 "ģʽ"）。
     b. 否则再按 GB2312 可编码性打分：常用汉字 +3、生僻汉字 +1、异常字符 −2。
        UTF-8 误读产生的 mojibake 几乎都是生僻字（鑰、楁、椂、閲、囬、泦），
        而真正的中文日志用的是常用字，两者能拉开差距。

ANSI 转义也在这一层剥离：日志里的 \033[96m 来自平台自己的彩色 banner，
\x1b[1;32;40m 来自 DUT 命令的原始输出。终端里是颜色，网页 <pre> 里就是
[96m、[0m 这类碎片，看着和乱码一样。**只改展示，不动原始文件**。
"""

import re
from functools import lru_cache
from pathlib import Path
from typing import Tuple, Union

#: ANSI 控制序列：CSI（颜色/光标）、OSC（标题等）、其他双字节转义
ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"                 # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"        # OSC
    r"|\x1b[@-Z\\-_]"                            # 其他双字节转义
)


def strip_ansi(text: str) -> str:
    """剥除 ANSI 转义序列（颜色、光标、标题设置等）。"""
    return ANSI_RE.sub("", text)


@lru_cache(maxsize=8192)
def _is_gb2312(ch: str) -> bool:
    """该字符能否被 GB2312 编码 —— 近似判断"是不是常用汉字"。

    mojibake 的典型产物（鑰/楁/椂/閲/囬/泦）都是 GB2312 之外的生僻字。
    """
    try:
        ch.encode("gb2312")
        return True
    except UnicodeEncodeError:
        return False


def _is_odd_char(ch: str) -> bool:
    """拉丁扩展 / 音标区 / 替换字符 —— 正常中文日志里不会成片出现。"""
    o = ord(ch)
    return ch == "\ufffd" or 0x80 <= o <= 0x2FF


def _has_odd_run(text: str, min_len: int = 2) -> bool:
    """是否存在连续 min_len 个以上的异常字符。"""
    run = 0
    for ch in text:
        if _is_odd_char(ch):
            run += 1
            if run >= min_len:
                return True
        else:
            run = 0
    return False


def readability_score(text: str) -> int:
    """兜底打分：常用汉字 +3、生僻汉字 +1、异常字符 −2。

    仅在"UTF-8 疑似被误读"时使用，见模块文档第 3 条。
    """
    common = rare = odd = 0
    for ch in text:
        o = ord(ch)
        if 0x4E00 <= o <= 0x9FFF:
            if _is_gb2312(ch):
                common += 1
            else:
                rare += 1
        elif _is_odd_char(ch):
            odd += 1
    return common * 3 + rare - odd * 2


def decode_line(line: bytes) -> str:
    """单行解码（仅用于整块 UTF-8 失败的混合编码文件）。"""
    if not any(b > 127 for b in line):          # 纯 ASCII，两种编码等价
        return line.decode("ascii", errors="replace")

    candidates = []
    for enc in ("utf-8", "gbk"):
        try:
            candidates.append((enc, line.decode(enc)))
        except UnicodeDecodeError:
            continue

    if not candidates:
        return line.decode("utf-8", errors="replace")
    if len(candidates) == 1:
        return candidates[0][1]

    utf8_text = candidates[0][1]
    gbk_text = candidates[1][1]

    # 判据 a：UTF-8 解出来没有成片的拉丁扩展字符，就信 UTF-8。
    # 这能救回「©2025」「耗时」这类本来就合法的 UTF-8 行。
    if not _has_odd_run(utf8_text):
        return utf8_text

    # 判据 b：两种都可能失真，按常用字打分；打平优先 UTF-8
    return gbk_text if readability_score(gbk_text) > readability_score(utf8_text) else utf8_text


def decode_chunk(data: bytes, final: bool = False) -> Tuple[str, int]:
    """把一段日志字节解码成文本，返回 (文本, 实际消费的字节数)。

    增量读取的 chunk 很可能正好截断在多字节字符中间（UTF-8 汉字 3 字节、
    GBK 汉字 2 字节），直接解码会在末尾冒出替换字符。因此**只消费到最后一个
    完整行**，尾部半行留给下一次读取；仅在 final=True（任务已结束）时才连
    没有换行的末行一起消费。

    CRLF 归一为 LF；孤立的 \\r（进度条回退符）直接删除，避免凭空多出空行。
    """
    if not data:
        return "", 0

    if not final and not data.endswith(b"\n"):
        cut = data.rfind(b"\n")
        if cut < 0:
            return "", 0              # 还没有一整行，等下一轮再读
        use = data[:cut + 1]
    else:
        use = data

    # ① 整块严格 UTF-8 成功 → 直接采用，不做任何逐行猜测（覆盖全部新日志）
    try:
        text = use.decode("utf-8")
    except UnicodeDecodeError:
        # ② 混合编码的历史文件 → 逐行兜底
        text = "\n".join(decode_line(part) for part in use.split(b"\n"))

    text = strip_ansi(text)
    return text.replace("\r\n", "\n").replace("\r", ""), len(use)


def decode_file(path: Union[str, Path]) -> str:
    """整文件解码（供离线解析使用，如 run_items 回填）。读失败返回空串。"""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return ""
    text, _ = decode_chunk(raw, final=True)
    return text
