# -*- coding: utf-8 -*-
"""基于黑名单的日志检查公共工具（TEST_SET 19 STATUS_CHECK 系列使用）"""

import re

# ==================== 各类黑名单定义（依据 moc1.5_2.0FCT1plan_marked.xlsx） ====================

# 1. dmesg 黑名单（BMC_DMESG_CHECK / OS_DMESG_CHECK 使用）
DMESG_BLACKLIST = [
    "NVRM: RmInitAdapter failed",
    "power predictive failure",
    "Power fault",
    "CMCI STORM",
    "XID 48", "XID 81", "XID 54", "XID 63", "XID 64", "XID 79",
    "XID 31", "XID 13", "XID 60", "XID 68", "XID 65", "XID 27",
    "XID 28", "XID 29", "XID 34", "XID 35", "XID 36", "XID 62",
    "XID 70", "XID 71", "XID 72", "XID 73", "XID 58", "XID 32",
    "XID 37", "XID 74",
    "Insufficient Power",
    "power cables",
    "GPU has fallen off the bus",
    "scsi hang",
    "Blocked for more than",
    "machine check events",
    "resetting link",
    "Media error",
    "uncorrectable double bit error",
    "I/O error",
    "FPDMA",
    "task abort",
    "correctable error",
    "Ata error",
    "Unrecovered read error",
    "Temperature above threshold",
    "transmit timed out",
]

# 2. message 黑名单（BMC_MESSAGE_CHECK / OS_MESSAGE_CHECK 使用）
MESSAGE_BLACKLIST = [
    "Power fault",
    "power predictive failure",
    "NVRM: RmInitAdapter failed",
    "XID 48", "XID 81", "XID 54", "XID 63", "XID 64", "XID 79",
    "XID 31", "XID 13", "XID 60", "XID 68", "XID 65", "XID 27",
    "XID 28", "XID 29", "XID 34", "XID 35", "XID 36", "XID 62",
    "XID 70", "XID 71", "XID 72", "XID 73", "XID 58", "XID 32",
    "XID 37", "XID 74",
    "Insufficient Power",
    "power cables",
    "GPU has fallen off the bus",
    "scsi hang",
    "Blocked for more than",
    "machine check events",
    "resetting link",
    "Media error",
    "I/O error",
    "FPDMA",
    "task abort",
    "uncorrectable double bit error",
    "correctable error",
    "Ata error",
    "Unrecovered read error",
    "Temperature above threshold",
    "transmit timed out",
    "hardware error",
    "buffer i/o error",
    "above  temperature",
    "pcie error",
    "hard resetting link",
]

# 3. SEL 黑名单（BMC_SEL_INFO_CHECK / OS_SEL_INFO_CHECK / SDR_DUMP_MEGA 使用）
SEL_BLACKLIST = [
    "Thermal Trip",
    "failure",
    "ERROR",
    "Processor missing",
    "mismatch",
    "battery low",
    "lost",
    "fault",
    "fail",
    "patrol scrub error",
    "single bit error",
    "going low",
    "single-bit ECC",
    "NMI",
    "Non-recoverable",
    "going high",
    "Redundancy Lost",
    "Correctable ECC",
    "Uncorrectable ECC",
    "error",
    "Critical",
    "degraded",
    "unavailable",
    "IERR",
    "CATERR",
    "MCERR",
]

# 4. alioem SEL 黑名单（BMC_Customoem_sel_CHECK 使用）
ALIOEM_SEL_BLACKLIST = [
    "Critical",
    "Major",
    "Minor",
]

# 5. SEL 白名单（BMC_SEL_INFO_CHECK / OS_SEL_INFO_CHECK 使用，忽略已知正常的 SEL 事件）
SEL_WHITELIST = [
    "bmc_boot_up",
    "timestamp clock sync",
    "acpi power state",
    "bios_boot_up",
    "drive present",
    "button_pressed",
    "transition to running",
    "system event",
    "log area reset",
    "event logging disabled",
    "microcontroller",
    "Asserted",
    "fru write",
    "operation log",
    "command",
]

# ==================== 兼容旧接口（保留默认值，新测试用例直接用上面的常量） ====================
BLACKLIST_DEFAULT = MESSAGE_BLACKLIST  # 旧测试用例兼容
DMESG_BLACKLIST_DEFAULT = DMESG_BLACKLIST
SEL_WHITELIST_DEFAULT = SEL_WHITELIST


def merge_list(env_words, defaults):
    """env 词表为空/未配置时使用默认词表，已配置则以配置为准（逗号分隔）"""
    if env_words is None:
        return defaults
    words = [w.strip().lower() for w in str(env_words).split(",") if w.strip()]
    return words or defaults


def check_blacklist(text, blacklist=None, whitelist=None):
    """
    按行检查文本中是否出现黑名单字符。
    返回 (hits, ignored_count): hits 为命中黑名单的行列表（去重、截断）
    白名单行（子串匹配，忽略大小写）整行跳过不判读
    """
    if not text:
        return [], 0
    blacklist = [w.lower() for w in blacklist or []]
    whitelist = [w.lower() for w in whitelist or []]

    hits, ignored = [], 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if any(w in low for w in whitelist):
            ignored += 1
            continue
        for w in blacklist:
            if w in low:
                if line[:300] not in hits:
                    hits.append(line[:300])
                break
    return hits, ignored


def check_whitelist(text, whitelist):
    """白名单策略：逐行检查 text，若某行不包含 whitelist 中任一关键词，
    则视为异常行。返回 (unexpected, ignored)：异常行列表、命中白名单的行数。"""
    if not text:
        return [], 0
    whitelist = [w.lower() for w in whitelist or []]
    unexpected, ignored = [], 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if any(w in low for w in whitelist):
            ignored += 1
        else:
            if line[:300] not in unexpected:
                unexpected.append(line[:300])
    return unexpected, ignored


def parse_sdr_status(text):
    """
    解析 ipmitool sdr list 输出，返回 (bad_sensors, sensor_count, ok_count)
    状态非 ok/ns 的传感器视为异常（如 cr/nr/lnr/lcr/ucr/unr 等）
    """
    bad, count, ok_count = [], 0, 0
    for line in (text or "").splitlines():
        m = re.match(r"^\s*(\S.*?)\s*\|\s*(.*?)\s*\|\s*(\S+)\s*$", line)
        if not m:
            continue
        name, value, status = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
        if status == "ok":
            ok_count += 1
            continue
        count += 1
        if status == "ns":
            continue
        bad.append(f"{name}={value} [{status}]")
    return bad, count, ok_count


def parse_iperf_result(text):
    """
    解析 iperf 客户端输出，返回带宽 Mbit/s（末尾 SUM 行或最后一次采样）
    """
    best = None
    for line in (text or "").splitlines():
        if "Mbits/sec" in line:
            m = re.search(r"([\d.]+)\s*Mbits/sec", line)
            if m:
                best = float(m.group(1))
    return best


def parse_fio_result(text, rw):
    """
    解析 fio 输出中的 IOPS。rw 为 'read' 或 'write'（从 fio 汇总行 "read: IOPS=xxx" 提取）
    """
    m = re.search(rf"^\s*{rw}:\s+IOPS=([\d.]+)", text, re.MULTILINE)
    if m:
        return float(m.group(1))
    m = re.search(rf"^\s*{rw}\s*:\s+io=.*?iops=([\d.]+)", text, re.MULTILINE)
    if m:
        return float(m.group(1))
    m = re.search(rf"\[r?w?=([\d.]+)k?IOPS\]", text)
    if m and m.group(1):
        return float(m.group(1))
    return None