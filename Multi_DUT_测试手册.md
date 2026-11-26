# MOC 多DUT 测试平台 — 配置连接启动测试手册

> **版本**: v1.0  
> **更新日期**: 2026-09-23  
> **适用平台**: MOC 1.5 / MOC 2.0 服务器硬件自动化测试  

---

## 目录

1. [平台概述](#1-平台概述)
2. [网络拓扑](#2-网络拓扑)
3. [目录结构](#3-目录结构)
4. [配置文件详解](#4-配置文件详解)
5. [环境准备](#5-环境准备)
6. [启动测试](#6-启动测试)
7. [Web 监控面板](#7-web-监控面板)
8. [测试流程](#8-测试流程)
9. [日志与报告](#9-日志与报告)
10. [常见问题排查](#10-常见问题排查)

---

## 1. 平台概述

### 1.1 架构说明

```
┌──────────────────────────────────────────────────────────────┐
│                    Windows 测试主机 (192.168.1.10)           │
│  ┌────────────┐  ┌────────────┐  ┌────────────────────────┐  │
│  │ run_test.py│  │run_multi.py│  │   Web 监控面板          │  │
│  │  单DUT入口 │  │ 多DUT入口  │  │   http://0.0.0.0:8080  │  │
│  └─────┬──────┘  └─────┬──────┘  └───────────┬────────────┘  │
│        │               │                     │                │
│        │    ┌──────────┴──────────┐          │                │
│        │    │  TaskScheduler      │◄─────────┘                │
│        │    │  (多DUT并行调度器)   │                           │
│        │    └──┬────┬────┬────┬───┘                           │
│        │       │    │    │    │                               │
│  ┌─────┴───┐ ┌─┴──┐┌─┴──┐┌─┴──┐                             │
│  │Worker-A │ │ .. ││ .. ││ .. │  (子进程,每个DUT独立)         │
│  └────┬────┘ └──┬─┘└──┬─┘└──┬─┘                             │
└───────┼─────────┼─────┼─────┼────────────────────────────────┘
        │ SSH     │     │     │
   ┌────▼───┐ ┌──▼──┐┌─▼──┐┌─▼──┐
   │ DUT-A  │ │ .. ││ .. ││ .. │  被测服务器
   │ MOC2.0 │ │    ││    ││    │
   └────────┘ └────┘└────┘└────┘
```

### 1.2 支持的测试模式

| 模式 | 说明 | 命令 |
|------|------|------|
| `fct` | 只执行 FCT 功能测试 | `--mode fct` |
| `kk` | 只执行 Kingkong 压力测试 | `--mode kk` |
| `both` | 先 FCT，完成后自动衔接 KK | `--mode both` |

### 1.3 支持的 Suite

| Suite | 说明 | 测试用例目录 |
|-------|------|-------------|
| `v1.5` | MOC 1.5 测试集 | `MOC1_5_FCT/` |
| `v2.0` | MOC 2.0 测试集 | `MOC2_0_FCT/` |

---

## 2. 网络拓扑

### 2.1 IP 规划

| 设备 | BMC IP | OS IP | 串口 (BMC) | 串口 (OS) |
|------|--------|-------|------------|-----------|
| DUT-A (MOC2.0-Unit-01) | 192.168.1.12 | 192.168.1.110 | ttyUSB0 | ttyUSB1 |
| DUT-B (MOC1.5-Unit-02) | 192.168.1.32 | 192.168.1.130 | ttyUSB0 | ttyUSB1 |
| DUT-C (MOC2.0-Unit-03) | 192.168.1.42 | 192.168.1.140 | ttyUSB0 | ttyUSB1 |
| DUT-D (MOC2.0-Unit-04) | 192.168.1.52 | 192.168.1.150 | ttyUSB0 | ttyUSB1 |

### 2.2 辅助设备

| 设备 | IP | 用途 |
|------|-----|------|
| 测试主机 (iperf server) | 192.168.1.10 | iperf3 服务端、脚本执行 |
| PC 治具背板 | 192.168.1.222 | 17-1 测试项 (当前不可达) |
| PXE 服务器 | 192.168.1.252 | BMC PXE 启动 |

### 2.3 网段说明

- **BMC 网段**: `192.168.1.0/24` — BMC 管理口
- **OS 网段**: `192.168.1.0/24` — OS 网口 (与 BMC 同网段)
- **iperf 服务端**: `192.168.1.10` — 运行在 Windows 测试主机上

---

## 3. 目录结构

```
C:\蓬莱测试平台\
├── run_test.py                  # 单 DUT 测试入口
├── run_multi.py                 # 多 DUT 并行测试入口
├── TestRunner.py                # FCT 测试执行器
├── fct_init.py                  # FCT 环境检查入口
│
├── config/
│   ├── dut_pool.yaml            # ★ 多 DUT 资源池配置
│   ├── kk_test.yaml             # KK 测试配置
│   ├── settings.py              # 全局配置加载器
│   └── env/
│       ├── dev.yaml             # 单 DUT 环境配置 (MOC2.0)
│       └── j43.yaml             # 单 DUT 环境配置 (MOC1.5)
│
├── scheduler/
│   ├── __init__.py
│   ├── scheduler.py             # TaskScheduler 核心调度器
│   ├── dut_worker.py            # 子进程 Worker (FCT/KK 执行)
│   └── status.py                # DUTTask 状态模型
│
├── monitor/
│   ├── __init__.py
│   ├── web.py                   # Flask + SocketIO Web 监控
│   ├── templates/               # HTML 模板
│   └── static/                  # 静态资源
│
├── tool/
│   ├── env_checker.py           # FCT 环境检查器 (含 RPM 自动安装)
│   ├── ssh_runner.py            # SSH 长连接执行器
│   ├── session_manager.py       # 全局 SSH Session 管理
│   └── blacklist_check.py       # 4 类黑名单检查
│
├── tools_rpms/
│   ├── fct_env_list.yaml        # RPM 清单
│   ├── download_rpms.py         # RPM 下载脚本
│   └── install_fct_env.sh       # DUT 安装脚本
│
├── MOC2_0_FCT/                  # MOC 2.0 测试用例 (37 个)
├── MOC1_5_FCT/                  # MOC 1.5 测试用例 (24 个)
│
└── logs/
    ├── test_report.html         # FCT 测试报告
    ├── kk_run/                  # KK 测试日志
    └── env_check/               # 环境检查报告
```

---

## 4. 配置文件详解

### 4.1 `config/dut_pool.yaml` — 多 DUT 资源池

这是多 DUT 平台的核心配置文件，每个 DUT 独立配置。

#### 完整结构示例

```yaml
duts:
  dut-a:                          # DUT 唯一标识 (自定义)
    name: "MOC2.0-Unit-01"       # 可读名称
    enabled: true                 # 是否启用
    devices:                      # 设备连接信息
      bmc:
        host: "192.168.1.12"
        user: "root"
        pass: "<REDACTED>"
        serial_port: "ttyUSB0"
        serial_baud: "115200"
      os:
        host: "192.168.1.110"
        user: "root"
        pass: "<REDACTED>"
        serial_port: "ttyUSB1"
        serial_baud: "115200"
      pc:
        host: "192.168.1.222"
        user: "root"
        pass: ""
    baseline:                     # 测试基线/期望值
      bmc_expected_ip: "192.168.1.12"
      iperf_server_ip: "192.168.1.10"
      iperf_min_mbps: 900
      # ... 更多基线参数
    global_tools:                 # 工具路径
      os_eeupdate64e_cmd: "eeupdate64e"
      os_ifconfig_path: "/usr/sbin/ifconfig"
    kk:                           # KK 测试配置
      local_dir: "D:\\MOC1.5&&2.0KK\\moc2.0金刚离线包\\kingkong_3.3.2"
      remote_dir: "/home/kk/kingkong_3.6.34-48"
```

#### 新增 DUT 步骤

1. 在 `dut_pool.yaml` 的 `duts:` 下添加新条目
2. 填写 BMC/OS IP、密码、串口设备名
3. 根据 DUT 类型设置 `baseline` 参数
4. 设置 `kk.local_dir` 指向对应的 KK 离线包
5. 设置 `enabled: true` 启用

#### 关键 baseline 参数说明

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `bmc_expected_ip` | BMC 管理 IP 期望值 | 192.168.1.12 |
| `iperf_server_ip` | iperf3 服务端 IP | 192.168.1.10 |
| `iperf_min_mbps` | 网络带宽下限 (Mbit/s) | 900 |
| `os_cmd_timeout` | 单条 SSH 命令超时 (秒) | 10 |
| `os_ssd_poh_max` | SSD 通电时间上限 (小时) | 1000 |
| `os_time_diff_max` | RTC 时钟偏差上限 (秒) | 2000000000 |
| `os_disk_used_max` | 磁盘使用率上限 (%) | 90 |
| `os_net_min_up` | 最少 UP 网卡数 | 1 |
| `sel_whitelist` | SEL 白名单关键字 | 见配置文件 |

### 4.2 `config/kk_test.yaml` — KK 测试配置

```yaml
kk_version: "moc20"                    # moc20 或 moc15
kk_remote_dir: "/home/kk/kingkong_3.6.34-48"  # DUT 上 KK 包目录
kk_start_cmd: "setsid nohup python kk.pyc ..." # 启动命令
kk_local_dir: "D:\...\kingkong_3.3.2"  # 本地 KK 包 (Windows)
kk_auto_deploy: true                   # 缺包时自动部署
kk_poll_interval: 60                   # 轮询间隔 (秒)
kk_max_wait_hours: 48                  # 最大等待时长 (小时)
```

### 4.3 Suite 自动匹配规则

| DUT 配置 | 自动选择的 Suite |
|----------|-----------------|
| `dut_pool.yaml` 中的 `kk.local_dir` 包含 `moc1.5` | `v1.5` |
| `dut_pool.yaml` 中的 `kk.local_dir` 包含 `moc2.0` | `v2.0` |
| 命令行指定 `--suite v1.5` | `v1.5` (覆盖自动) |
| 命令行指定 `--suite v2.0` | `v2.0` (覆盖自动) |

---

## 5. 环境准备

### 5.1 测试主机 (Windows) 依赖

```bash
# Python 依赖
pip install paramiko pyyaml flask flask-socketio

# 验证
python -c "import paramiko, yaml, flask, flask_socketio; print('OK')"
```

### 5.2 iperf3 服务端

iperf3 服务端运行在 Windows 测试主机 (192.168.1.10) 上：

```bash
# 下载 iperf3 Windows 版
# https://iperf.fr/iperf-download.php

# 启动服务端 (默认端口 5201)
iperf3.exe -s
```

### 5.3 串口设备确认

每个 DUT 需要 2 个 USB 串口：

| 串口 | 设备名 | 用途 |
|------|--------|------|
| BMC 串口 | ttyUSB0 | BMC 调试、FRU/SEL/SDR |
| OS 串口 | ttyUSB1 | CPU 控制台 |

确认方法：
```bash
# Linux 主机
ls /dev/ttyUSB*

# Windows (PuTTY / MobaXterm)
设备管理器 → 端口 (COM & LPT)
```

### 5.4 DUT 网络连通性验证

```bash
# 从测试主机验证每台 DUT
ping 192.168.1.12    # DUT-A BMC
ping 192.168.1.110   # DUT-A OS
ping 192.168.1.32    # DUT-B BMC
ping 192.168.1.130   # DUT-B OS
ping 192.168.1.42    # DUT-C BMC
ping 192.168.1.140   # DUT-C OS
ping 192.168.1.52    # DUT-D BMC
ping 192.168.1.150   # DUT-D OS
```

### 5.5 SSH 连通性验证

```bash
# 从测试主机验证 SSH
ssh root@192.168.1.110   # DUT-A OS
ssh root@192.168.1.12    # DUT-A BMC
```

---

## 6. 启动测试

### 6.1 单 DUT 模式 (`run_test.py`)

```bash
# 交互菜单
python run_test.py

# FCT 测试 (MOC 2.0)
python run_test.py --mode fct --suite v2.0

# FCT 测试 (MOC 1.5)
python run_test.py --mode fct --suite v1.5

# KK 测试
python run_test.py --mode kk

# FCT + KK 自动衔接
python run_test.py --mode both

# 环境检查 (含 RPM 自动安装)
python run_test.py --mode fct --auto-install
```

#### 交互菜单说明

```
=============================================================
  MOC Test Platform
=============================================================
  1) FCT 测试 (v1.5)
  2) FCT 测试 (v2.0)
  3) KK 测试 (MOC 2.0)
  4) FCT + KK (v2.0)
  5) 部署 KK 包到 DUT
  6) 环境检查 (含自动安装)
  7) 环境检查 (仅检查)
  8) 退出
=============================================================
```

### 6.2 多 DUT 并行模式 (`run_multi.py`)

#### 交互菜单

```bash
python run_multi.py
```

```
=============================================================
  MOC Multi-DUT Test Platform
=============================================================
  Available DUTs:
  ------------------------------------------------------------
    [x] dut-a    MOC2.0-Unit-01         BMC:192.168.1.12   OS:192.168.1.110
    [x] dut-b    MOC1.5-Unit-02         BMC:192.168.1.32   OS:192.168.1.130
    [x] dut-c    MOC2.0-Unit-03         BMC:192.168.1.42   OS:192.168.1.140
    [x] dut-d    MOC2.0-Unit-04         BMC:192.168.1.52   OS:192.168.1.150

  Test Modes:
    1) FCT only
    2) KK only
    3) FCT + KK (both)

  DUT Selection:
    a) All enabled DUTs
    s) Select specific DUTs
    q) Quit
=============================================================
  Select test mode (1/2/3): 1
  Select DUTs (a=all, s=select): a
  Select suite (0/1/2, default=0): 2
  Start? (y/n): y
```

#### 命令行批量模式

```bash
# 所有 DUT 执行 FCT
python run_multi.py --duts all --mode fct --suite v2.0

# 指定 DUT 执行 FCT + KK
python run_multi.py --duts dut-a,dut-b --mode both

# 只启动 Web 监控
python run_multi.py --monitor-only

# 查看当前状态
python run_multi.py --status
```

#### 命令行参数一览

| 参数 | 说明 | 示例 |
|------|------|------|
| `--duts` | DUT 列表 (逗号分隔) 或 `all` | `--duts dut-a,dut-b` |
| `--mode` | 测试模式 | `--mode fct` |
| `--suite` | Suite 覆盖 | `--suite v2.0` |
| `--monitor-only` | 只启动 Web 监控 | `--monitor-only` |
| `--monitor-port` | 监控端口 (默认 8080) | `--monitor-port 9090` |
| `--status` | 查看状态后退出 | `--status` |
| `--pool` | 自定义 dut_pool.yaml 路径 | `--pool config/dut_pool_custom.yaml` |

---

## 7. Web 监控面板

### 7.1 访问地址

```
http://localhost:8080
http://192.168.1.10:8080     # 局域网访问
```

### 7.2 功能说明

| 功能 | 说明 |
|------|------|
| 实时状态 | 每 2 秒 WebSocket 推送所有 DUT 状态 |
| 任务提交 | 从 Web 界面选择 DUT 和模式启动测试 |
| 停止任务 | 单个 DUT 停止 / 全部停止 |
| 结果展示 | PASS/FAIL 状态、当前测试项、耗时 |

### 7.3 API 接口

| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/duts` | GET | 获取所有 DUT 列表 |
| `/api/status` | GET | 获取所有 DUT 实时状态 |
| `/api/submit` | POST | 提交测试任务 |
| `/api/stop/<dut_id>` | POST | 停止单个 DUT |
| `/api/stop_all` | POST | 停止所有 DUT |

#### 提交任务示例

```bash
curl -X POST http://localhost:8080/api/submit \
  -H "Content-Type: application/json" \
  -d '{"duts": ["dut-a", "dut-b"], "mode": "fct", "suite": "v2.0"}'
```

### 7.4 启动方式

```bash
# 方式 1: 与测试一起启动
python run_multi.py --duts all --mode fct

# 方式 2: 只启动监控
python run_multi.py --monitor-only

# 方式 3: 自定义端口
python run_multi.py --monitor-only --monitor-port 9090
```

---

## 8. 测试流程

### 8.1 FCT 测试流程

```
┌─────────────┐
│  启动测试    │
└──────┬──────┘
       │
       ▼
┌─────────────┐
│ 环境检查     │  检查 LOCAL/CONN/BMC/OS/FILE/NET
│ (env_checker)│  含 RPM 自动安装 (--auto-install)
└──────┬──────┘
       │ PASS
       ▼
┌─────────────┐
│ 加载 testplan│  根据 suite 选择 MOC1_5 或 MOC2_0
└──────┬──────┘
       │
       ▼
┌─────────────┐
│ 逐项执行     │  37 (v2.0) 或 24 (v1.5) 个测试项
│ TestRunner   │  每项独立子进程 + 超时控制
└──────┬──────┘
       │
       ▼
┌─────────────┐
│ 生成报告     │  test_report.html
└─────────────┘
```

### 8.2 KK 测试流程

```
┌─────────────┐
│  启动 KK     │
└──────┬──────┘
       │
       ▼
┌─────────────┐
│ 检查 KK 包   │  DUT 上是否存在 kingkong_3.6.34-48/
│  不存在则    │  自动打包上传 (kk_auto_deploy: true)
│  自动部署    │
└──────┬──────┘
       │
       ▼
┌─────────────┐
│ 启动 KK      │  setsid nohup python kk.pyc ...
│ 后台运行     │
└──────┬──────┘
       │
       ▼
┌─────────────┐
│ 轮询等待     │  每 60s 检查进程是否退出
│ (最长 48h)   │
└──────┬──────┘
       │
       ▼
┌─────────────┐
│ 拉取报告     │  TestReport.yaml → logs/kk_run/
└──────┬──────┘
       │
       ▼
┌─────────────┐
│ 生成报告     │  KKtest_report.html
└─────────────┘
```

### 8.3 FCT + KK 自动衔接 (`--mode both`)

```
FCT 测试
    │
    ├── PASS → 自动启动 KK 测试
    │
    └── FAIL → 跳过 KK，输出 FCT 报告
```

### 8.4 多 DUT 并行执行

每个 DUT 在独立子进程中执行，互不影响：

```
DUT-A: [环境检查] → [FCT 测试] → [KK 测试] → [完成]
DUT-B: [环境检查] → [FCT 测试] → [KK 测试] → [完成]
DUT-C: [环境检查] → [FCT 测试] → [KK 测试] → [完成]
DUT-D: [环境检查] → [FCT 测试] → [KK 测试] → [完成]
         ↑ 并行执行，各自独立
```

---

## 9. 日志与报告

### 9.1 输出目录结构

```
logs/
├── 20260923_103000/                    # FCT 日志 (按时间戳)
│   ├── test_report.html                # FCT HTML 报告
│   ├── result.xml                      # JUnit XML 报告
│   └── *.log                           # 各测试项日志
│
├── kk_run/                             # KK 测试日志
│   ├── dut-a_20260923_120000/          # 每个 DUT 独立目录
│   │   ├── kklog/
│   │   │   ├── TestReport.yaml         # KK 测试结果
│   │   │   └── *.log                   # KK 测试日志
│   │   └── kk_report.html              # KK HTML 报告
│   └── dut-b_20260923_120500/
│       └── ...
│
└── env_check/                          # 环境检查报告
    ├── env_check_report.html
    └── env_check_result.json
```

### 9.2 报告说明

| 报告 | 格式 | 内容 |
|------|------|------|
| `test_report.html` | HTML | FCT 测试结果，含每项 PASS/FAIL |
| `KKtest_report.html` | HTML | KK 测试结果，含每项测试步骤 |
| `TestReport.yaml` | YAML | KK 原始结果 (FinalResult + 每项) |
| `env_check_result.json` | JSON | 环境检查详细结果 |

### 9.3 实时查看日志

```bash
# 查看 FCT 实时日志
tail -f logs/20260923_103000/*.log

# 查看 KK 实时输出
ssh root@192.168.1.110 "tail -f /home/kk/kingkong_3.6.34-48/kkout"
```

---

## 10. 常见问题排查

### 10.1 SSH 连接超时

**现象**: `paramiko.ssh_exception.SocketException: Socket timeout`

**排查**:
```bash
# 1. 检查网络连通性
ping 192.168.1.110

# 2. 检查 SSH 服务
ssh root@192.168.1.110

# 3. 检查密码是否正确
#    确认 config/dut_pool.yaml 或 config/env/dev.yaml 中的密码
```

**解决**: 确认 IP 配置正确、DUT 已开机、网络可达。

### 10.2 RPM 安装失败

**现象**: `环境检查未通过: 缺少工具 xxx`

**排查**:
```bash
# 1. 手动下载 RPM
python tools_rpms/download_rpms.py --dest tools_rpms --force

# 2. 检查 fct-env.tar.gz 是否生成
dir tools_rpms\fct-env.tar.gz

# 3. 手动上传到 DUT
scp tools_rpms/fct-env.tar.gz root@192.168.1.110:/tmp/

# 4. SSH 到 DUT 手动安装
ssh root@192.168.1.110
cd /tmp && tar -xzf fct-env.tar.gz
cd fct-env && bash install_fct_env.sh
```

### 10.3 串口不通

**现象**: 串口读取超时或无输出

**排查**:
```bash
# 1. 检查串口设备
ls /dev/ttyUSB*

# 2. 检查权限
sudo chmod 666 /dev/ttyUSB0
sudo chmod 666 /dev/ttyUSB1

# 3. 测试串口连接
screen /dev/ttyUSB0 115200
```

### 10.4 KK 启动失败

**现象**: `KK: 进程未启动`

**排查**:
```bash
# 1. SSH 到 DUT
ssh root@192.168.1.110

# 2. 检查 KK 包
ls -la /home/kk/kingkong_3.6.34-48/

# 3. 手动启动 KK
cd /home/kk/kingkong_3.6.34-48
python kk.pyc -m default -t default -c testcase/testcase_full.yaml

# 4. 检查 KK 版本和配置
cat kkout
```

### 10.5 iperf 测试失败

**现象**: `iperf 带宽低于阈值`

**排查**:
```bash
# 1. 确认 iperf3 服务端已启动
#    在 Windows 测试主机上运行: iperf3.exe -s

# 2. 手动测试
ssh root@192.168.1.110
iperf3 -c 192.168.1.10 -t 10

# 3. 检查网卡状态
ethtool eth0
```

### 10.6 DUT 不可达

**现象**: ping 不通 DUT IP

**排查**:
```bash
# 1. 检查物理连接
#    确认网线已插、交换机端口正常

# 2. 检查 BMC IP 配置
ipmitool -I lanplus -H 192.168.1.12 -U root -P <REDACTED> lan print

# 3. 通过串口登录 DUT 检查
screen /dev/ttyUSB0 115200
ifconfig
```

### 10.7 Web 监控面板打不开

**现象**: 浏览器无法访问 `http://localhost:8080`

**排查**:
```bash
# 1. 检查 Flask 依赖
pip install flask flask-socketio

# 2. 检查端口占用
netstat -ano | findstr :8080

# 3. 检查防火墙
#    Windows: 允许 Python 通过防火墙
```

### 10.8 NVM 写保护 (MAC 更新失败)

**现象**: `Failed to update NVM, Error: 16`

**说明**: Winbond W25Q Flash 芯片有硬件写保护，MAC 写入测试 (4-2, 4-3) 无法绕过。这是硬件限制，非软件问题。

---

## 附录 A: 快速启动检查清单

| # | 检查项 | 命令/方法 |
|---|--------|----------|
| 1 | Python 依赖 | `python -c "import paramiko, yaml, flask, flask_socketio"` |
| 2 | DUT 网络 | `ping 192.168.1.110` |
| 3 | SSH 连接 | `ssh root@192.168.1.110` |
| 4 | 串口设备 | `ls /dev/ttyUSB*` |
| 5 | iperf3 服务端 | `iperf3.exe -s` (Windows) |
| 6 | KK 包存在 | `ssh root@192.168.1.110 "ls /home/kk/kingkong_3.6.34-48/"` |
| 7 | RPM 缓存 | `dir tools_rpms\fct-env.tar.gz` |

## 附录 B: 完整命令速查

```bash
# ==================== 单 DUT ====================
python run_test.py                          # 交互菜单
python run_test.py --mode fct --suite v2.0  # FCT MOC2.0
python run_test.py --mode fct --suite v1.5  # FCT MOC1.5
python run_test.py --mode kk                # KK MOC2.0
python run_test.py --mode both              # FCT + KK
python run_test.py --auto-install           # 含 RPM 自动安装

# ==================== 多 DUT ====================
python run_multi.py                         # 交互菜单
python run_multi.py --duts all --mode fct   # 所有 DUT FCT
python run_multi.py --duts dut-a,dut-b --mode both
python run_multi.py --monitor-only          # 只启动监控
python run_multi.py --status                # 查看状态

# ==================== 环境工具 ====================
python fct_init.py --suite v2.0             # 环境检查
python fct_init.py --suite v2.0 --auto-install  # 含自动安装
python tools_rpms/download_rpms.py          # 下载 RPM
```
