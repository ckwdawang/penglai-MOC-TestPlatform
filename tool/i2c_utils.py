import re

I2C_MODULES = ("i2c-dev", "i2c_i801", "i2c_ismt")
LEGACY_FPGA_I2C_PATTERN = "7ffe133000"


def ensure_i2c_modules(ssh, timeout=30):
    errors = []
    for module in I2C_MODULES:
        result = ssh.run(f"modprobe {module}", timeout=timeout)
        if result.returncode != 0:
            message = (result.stderr or result.stdout or "").strip()
            errors.append(f"modprobe {module} 失败: {message[:160]}")
    return errors


def _extract_bus(line):
    match = re.search(r"\bi2c-(\d+)\b", line)
    return int(match.group(1)) if match else None


def detect_fpga_i2c_bus(ssh, timeout=15):
    result = ssh.run("i2cdetect -l", timeout=timeout)
    raw = (result.stdout or "").strip()
    if result.returncode != 0:
        detail = (result.stderr or raw or "i2cdetect -l 无输出").strip()
        return None, raw, f"i2cdetect -l 执行失败: {detail[:200]}"

    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    for line in lines:
        if "ismt" in line.lower():
            bus = _extract_bus(line)
            if bus is not None:
                return bus, raw, line

    for line in lines:
        if LEGACY_FPGA_I2C_PATTERN in line:
            bus = _extract_bus(line)
            if bus is not None:
                return bus, raw, line

    return None, raw, "未找到 iSMT 或 7ffe133000 FPGA i2c 适配器"
