# 🚀 kunlun 测试平台

服务器/存储 FCT 测试自动化平台：测试执行器 + FCT 用例集 + DAC 铜缆验证工具，通过 SSH 驱动 BMC/OS/PC 设备做功能检查，支持压测框架（Kingkong/KK）下发与结果归档。

---

## 📑 目录导航

- [项目简介](#项目简介)
- [主要功能特性](#主要功能特性)
- [目录结构](#目录结构)
- [安装与快速开始](#安装与快速开始)
- [使用指南](#使用指南)
  - [FCT 链路](#fct-链路)
  - [KK 链路](#kk-链路)
  - [DAC 铜缆验证](#dac-铜缆验证)
  - [打包与部署](#打包与部署)
- [关键机制](#关键机制)
- [文档索引](#文档索引)
- [版本要求](#版本要求)
- [贡献指南](#贡献指南)
- [许可证](#许可证)

---

## 项目简介

**kunlun** 是一套面向服务器/存储整机的 FCT（Functional Circuit Test）自动化测试平台。平台提供 **双链路** 架构，既能执行细粒度的单功能用例（FCT），也能下发整机压测框架（Kingkong/KK），并通过 SSH 长连接会话管理实现对 BMC/OS/PC 多设备的统一驱动。

### 支持的测试对象

| 型号 | 芯片 | 状态 |
|------|------|------|
| J43 MOC 1.5 | Intel Atom C3958 | ✅ 已验证 (当前 testplan 19 项启用 + KK 全量) |
| MOC V2.0 | — | 🔧 33 项 FCT 已迁至 `MOC2_0_FCT/`, 待整轮基线 |

---

## 主要功能特性

| 特性 | 说明 |
|------|------|
| 🔗 **双链路架构** | FCT 单用例执行 + KK 整机压测，互不干扰 |
| 📦 **多 Suite 支持** | `--suite v1.5` / `--suite v2.0`，按硬件版本切换用例集与环境配置 |
| 🔌 **SSH 长连接** | 按 (host, port, user) 缓存 paramiko 连接，测试全程复用，断线自动重建 |
| 🛡️ **用例隔离执行** | 每用例独立 spawn 子进程，`join(timeout) + terminate()` 超时强杀 |
| 🖥️ **PC-DUT 交互测试** | `local_runner.py` 支持本地 subprocess 执行，用于 DAC/iperf 等需要 PC 参与的测试 |
| 📊 **JUnit + HTML 报告** | 自动生成 JUnit XML 和 HTML 测试报告 |
| 🔄 **KK 双版本切换** | `--kk-version moc15` / `--kk-version moc20`，支持 MOC 1.5 和 MOC 2.0 KK 包 |
| 🏷️ **SN 扫码绑定** | formal 模式测试前扫码绑定 SN（键盘模拟型扫码枪），SN 注入 FRU 字段 + 日志目录带 SN 前缀；debug 模式跳过绑定 |
| 📄 **物料记录** | 测试完成生成 `material_<SN>_<时间戳>.json` + `material_log.csv`（debug 模式也生成，SN 记为 DEBUG） |
| 🔧 **CMCI 风暴修复** | MOC 1.5 KK 启动前自动轮转 `/var/log/messages`，避免 CMCI 检测误判 |
| 🔌 **DAC 铜缆批量验证** | 自动检测 SFP28 端口、配 IP、iperf3 带宽测试，输出 PASS/FAIL（脚本属旧版归档，本工作区未包含） |
| 📦 **pyc 离线打包** | `build_pkg.py` 一键编译为 pyc 并打包为 zip，支持冒烟测试 |

---

## 目录结构

```
kunlun/  (本机路径 C:\蓬莱测试平台)
├── run_test.py              # 🚀 主入口: 菜单 / --mode kk|fct|both|deploy|permfix / --suite / --dry-run
├── TestRunner.py            # 🔧 FCT 执行器: 解析 test_plan, 分组执行(串/并行), 生成报告
├── build_pkg.py             # 📦 pyc 封装脚本(含打包后冒烟测试)
│
├── config/                  # ⚙️  配置中心
│   ├── kk_test.yaml         #    KK 测试配置(版本/路径/轮询参数)
│   ├── sn_bind.yaml         #    SN 扫码绑定配置(模式/校验规则/FRU 注入/物料)
│   ├── test_plan.yaml       #    FCT 默认计划(旧 id 体系, 19 项, 仅兼容旧调用)
│   ├── test_plan_v1.5.yaml  #    V1.5 测试计划(19 项启用 / 26 个用例文件)
│   ├── test_plan_v2.0.yaml  #    V2.0 测试计划(33 项启用 / 58 个用例文件)
│   ├── settings.py          #    环境配置加载器(env/suite 自动展开)
│   ├── result.py            #    测试结果枚举
│   ├── env/                 #    设备环境配置
│   │   ├── j43.yaml         #      J43 MOC 1.5 (os/bmc/pc)
│   │   └── dev.yaml         #      开发环境
│   └── suites/              #    测试套件定义
│       ├── v1.5.yaml        #      MOC V1.5 (J43, MOC1_5_FCT)
│       └── v2.0.yaml        #      MOC V2.0 (MOC2_0_FCT)
│
├── MOC1_5_FCT/              # 📋 V1.5 FCT 用例集(26 个用例 .py)
├── MOC2_0_FCT/              # 📋 V2.0 FCT 用例集(58 个用例 .py)
├── testcase/                # 📋 遗留目录(已无 FCT_Demo, 仅剩 DMESG_CHECK.py)
│
├── tool/                    # 🛠️  工具模块
│   ├── session_manager.py   #    SSH 长连接会话池(paramiko 缓存+锁)
│   ├── ssh_runner.py        #    SSH 执行器(长连接模式, SFTP 支持)
│   ├── local_runner.py      #    本地 subprocess 执行器(SSHRunner 兼容接口)
│   ├── command_runner.py    #    本地命令执行器(subprocess.run, 旧版)
│   ├── i2c_utils.py         #    MOC1.5 FPGA i2c 动态识别(优先 iSMT)
│   ├── env_checker.py       #    环境检查器(工具/连接/文件/网络/i2c)
│   ├── sn_binder.py         #    SN 扫码绑定(校验/绑定记录/结果回填/FRU 注入)
│   ├── material_gen.py      #    物料记录生成(json + csv)
│   └── blacklist_check.py   #    黑名单检查
│
├── util/                    # 📦 通用工具
│   ├── banner.py            #    启动 Banner(SMS ASCII Art)
│   ├── report.py            #    JUnit XML 报告生成
│   ├── html_report.py       #    HTML 报告生成
│   ├── confirm_dialog.py    #    人工确认弹窗(11-1/11-2 用)
│   └── common.py            #    公共函数
│
├── Log/                     # 📝 日志模块
│   └── logger.py            #    每用例独立文件 + test.log
│
├── tools_rpms/              # 📦 DUT 工具 RPM 包(fct_env_list.yaml/install_fct_env.sh/fct-env.tar.gz/cache)
│
├── logs/                    # 📂 运行时报告与日志(自动生成, 按 MOC 版本分目录)
│   ├── MOC1_5_runs/<时间戳>/ #    MOC1.5 FCT 报告(formal 模式为 <SN>_<时间戳>/)
│   ├── MOC2_0_runs/<时间戳>/ #    MOC2.0 FCT 报告(formal 模式为 <SN>_<时间戳>/)
│   ├── MOC1_5_kk_run/<时间戳>/ #  MOC1.5 KK 报告(formal 模式为 <SN>_<时间戳>/)
│   └── MOC2_0_kk_run/<时间戳>/ #  MOC2.0 KK 报告(formal 模式为 <SN>_<时间戳>/)
│
├── data/                    # 📂 SN 绑定与物料记录(自动生成)
│   ├── sn_bind/             #    sn_bind.csv(总表) + binding_<SN>.yaml(单板详情)
│   └── material/            #    material_<SN>_<时间戳>.json + material_log.csv
│
├── dist/                    # 📦 打包产物
│   └── kunlun_linux.zip     #    pyc-only 离线包
│
├── requirements.txt         # 📋 Python 依赖
├── AGENTS.md                # 📖 项目全局上下文(路径/已完成/待完成/规范)
├── CLAUDE.md                # 📖 工程架构与知识沉淀
├── handover.md              # 📖 开发交接文档(现状最准)
├── Multi_DUT_测试手册.md    # 📖 多 DUT 平台使用手册
└── README.md                # 📖 本文件
```

> **旧版归档说明**：`dac_verify.py`、`fix_j43_env.py`、`MOC资料文档/`、`KK_TEST_SET.md`、`KK_V2.0_update.md`、`KKtest修复.md`、`MOC1.5_KKTest修复.md`、`PACKAGE_DEPLOY_SPEC.md`、`PACKAGE_STRATEGY_GENERIC.md`、`DAC_Test_Report.md` 等仅存在于旧版目录 `D:\kunlun`，**本工作区未包含**。

---

## 安装与快速开始

### 环境要求

| 环境 | Python 版本 | 说明 |
|------|-------------|------|
| 开发/打包 (Windows) | Python 3.9 | `requirements.txt` 依赖 |
| 测试主机 (Linux) | Python 3.9 (miniconda) | pyc 与版本强绑定 |
| DUT 查询脚本 | Python 2.7 | CentOS 7.8 自带 |

### 安装步骤

```bash
# 1. 克隆项目
git clone <repo_url> kunlun
cd kunlun

# 2. 安装依赖 (Windows 开发机)
pip install -r requirements.txt

# 3. 验证安装
python run_test.py --help
```

### 快速开始

```bash
# 交互菜单 (选择 FCT/KK/DAC 部署)
python run_test.py

# FCT 测试 (连接真机)
python run_test.py --mode fct

# FCT 测试 (指定 Suite)
python run_test.py --mode fct --suite v1.5    # J43 MOC 1.5
python run_test.py --mode fct --suite v2.0    # MOC V2.0

# KK 压测 (MOC 2.0 默认)
python run_test.py --mode kk

# KK 压测 (MOC 1.5)
python run_test.py --mode kk --kk-version moc15

# KK 本地回归 (无需真机)
python run_test.py --mode kk --dry-run

# 正式模式 (默认): 测试前扫码绑定 SN
python run_test.py --mode fct --suite v1.5 --test-mode formal

# 调试模式: 跳过扫码绑定 (行为同旧版本, 仍生成物料)
python run_test.py --mode fct --suite v1.5 --test-mode debug

# 打包 pyc 离线包
python build_pkg.py --src C:\蓬莱测试平台 --out dist\kunlun_linux.zip
```

---

## 使用指南

### FCT 链路

FCT (Functional Circuit Test) 用于执行单个功能检查用例，通过 SSH 连接 BMC/OS/PC 设备。

```bash
# 直接运行 TestRunner
python TestRunner.py

# 指定 Suite
python TestRunner.py --suite v1.5

# 单用例调试: TestRunner 暂无 --cases 参数, 可临时注释 testplan 其它项, 或直接 import 用例模块调用 run_test()
python -c "from MOC1_5_FCT import RTC_CLOCK_SET_MOC as m; print(m.run_test())"
```

**测试套件：**

| Suite | 硬件 | testplan 启用项 | 用例目录 |
|-------|------|----------------|----------|
| `v1.5` | J43 MOC 1.5 | 19 项（26 个用例文件） | `MOC1_5_FCT/` |
| `v2.0` | MOC V2.0 | 33 项（58 个用例文件） | `MOC2_0_FCT/` |

### KK 链路

Kingkong (KK) 是华为云/阿里系整机压测框架，通过 SSH 下发到 DUT 执行。

```bash
# MOC 2.0 全量测试 (kingkong_3.6.34-48)
python run_test.py --mode kk

# MOC 1.5 测试 (kingkong_3.6.34-48)
python run_test.py --mode kk --kk-version moc15

# 先 FCT 再 KK
python run_test.py --mode both
```

**KK 测试流程：**
1. 检查 DUT 是否已部署 KK 包
2. 自动部署（如未部署）
3. 清理残留进程 + 清理 kklog
4. MOC 1.5 专用: CMCI 风暴修复 + SEL 清除
5. 启动 KK 并轮询结果
6. 拉取 kklog 到本地归档

### SN 扫码绑定与物料生成

formal 模式（默认）下，FCT / KK 测试执行前需要扫码绑定测试板 SN；debug 模式（`--test-mode debug`）跳过绑定。

- **配置**: `config/sn_bind.yaml`（默认模式 / SN 校验规则 / FRU 注入字段 / 物料开关）
- **扫码枪**: 键盘模拟型（USB 即插即用），扫描后自动输入并回车；也支持手动键入
- **绑定产物**: `data/sn_bind/sn_bind.csv`（总表）+ `data/sn_bind/binding_<SN>.yaml`（单板详情，测试完成后回填结果与日志目录）
- **日志命名**: formal 模式轮次目录带 SN 前缀，如 `logs/MOC2_0_runs/<SN>_<时间戳>/`；debug 模式保持 `<时间戳>/`
- **FRU 注入**: SN 运行时注入 env 配置字段 `MOCcard_SN`（不写回 yaml 文件）
- **物料记录**: 测试完成生成 `data/material/material_<SN>_<时间戳>.json` 并追加 `material_log.csv`；debug 模式生成 `material_DEBUG_<时间戳>.json`
- **重复策略**: 当前配置为 `retest_policy: allow`（允许同 SN 复测并新增记录）；代码在该键缺失时默认 `block`（阻断已完成测试的 SN 再次绑定）

### DAC 铜缆验证

用于批量验证 SFP28 DAC 铜缆的物理链路和带宽。

> ⚠ 脚本 `dac_verify.py` 属旧版归档，**本工作区未包含**；以下流程保留作参考，如需使用请从 `D:\kunlun` 取回。

```bash
# 本地生成脚本 (开发机)
# 脚本自动部署到 DUT: /home/dac_test/dac_verify.py

# 在 DUT 上执行
ssh root@192.168.1.110
cd /home/dac_test && python dac_verify.py

# 查看日志
cat /home/dac_test/logs/*_dac_verify.log | tail -20
```

**测试流程 (6 步)：**
1. 物理链路检查 — ethtool 速率/双工/链路/端口类型
2. 内核日志 — dmesg Link up 确认
3. 配置环回 IP — 自动分配 10.0.x.1/10.0.x.2
4. Ping 测试 — 同机环回 rp_filter 丢包为预期
5. iperf3 带宽 — 10 秒 TCP 吞吐，阈值 10 Gbps
6. 清理 — 杀 iperf3，删 IP

### 打包与部署

```bash
# 打包 pyc 离线包 (含冒烟测试)
python build_pkg.py --src C:\蓬莱测试平台 --out dist\kunlun_linux.zip

# 跳过冒烟测试
python build_pkg.py --src C:\蓬莱测试平台 --out dist\kunlun_linux.zip --no-smoke

# 部署到测试主机
# 1. 上传 kunlun_linux.zip 到目标机
# 2. 解压到 ~/kunlun
# 3. 运行: $HOME/miniconda3/bin/python run_test.pyc
```

---

## 关键机制

### SSH 长连接会话管理

`tool/session_manager.py` 按 (host, port, user) 缓存 paramiko 连接并加锁，测试全程复用，结束统一关闭。断线自动重建。

### 用例子进程化执行

每个用例在独立 spawn 子进程中执行，超时用 `join(timeout) + terminate()` 强杀（不再依赖 func-timeout/SIGALRM）。天然隔离模块状态、并行日志无竞态。

### 配置体系

- **env 配置**: `config/env/j43.yaml` 三分区 (devices/baseline/global_tools)
- **suite 联动**: `--suite v1.5` 自动关联 env/test_plan/testcase_dir
- **变量展开**: 支持 `${ENV_VAR}` 与 `--env` 切换

### CMCI 风暴修复 (MOC 1.5)

KK 启动前自动执行：
1. `dmesg -C` 清除内核日志
2. 轮转 `/var/log/messages` + 重启 rsyslog
3. `ipmitool sel clear`

---

## 文档索引

| 文档 | 内容 |
|------|------|
| `handover.md` | **开发交接文档**（现状最准：执行链/已知问题/回归标准） |
| `AGENTS.md` | 项目全局上下文（路径/已完成/待完成/规范） |
| `CLAUDE.md` | **工程架构与知识沉淀** (架构/机制/坑清单，新开发者首选) |
| `Multi_DUT_测试手册.md` | 多 DUT 平台使用手册 |

> 旧版归档（本工作区未包含）：`PACKAGE_DEPLOY_SPEC.md`、`PACKAGE_STRATEGY_GENERIC.md`、`KK_TEST_SET.md`、`KK_V2.0_update.md`、`KKtest修复.md`、`MOC1.5_KKTest修复.md`、`DAC_Test_Report.md`。

---

## 版本要求

| 组件 | 版本 | 说明 |
|------|------|------|
| Python (开发) | 3.9 | Windows 本机 |
| Python (测试主机) | 3.9 | miniconda 离线安装 |
| Python (DUT 查询) | 2.7 | CentOS 7.8 自带 |
| paramiko | — | SSH 连接 |
| pyyaml | — | YAML 配置解析 |
| iperf3 | 3.1.7 | DAC 带宽测试 (DUT) |
| ipmitool | 1.8.18 | BMC 访问 (DUT) |

---

## 贡献指南

1. Fork 本仓库
2. 创建特性分支 (`git checkout -b feature/xxx`)
3. 提交更改 (`git commit -m 'Add xxx'`)
4. 推送到分支 (`git push origin feature/xxx`)
5. 创建 Pull Request

### 代码规范

- 用例文件命名：`UPPER_SNAKE_CASE.py` (如 `SCAN_PCI_DEVICE_SERVER_OS.py`)
- 每个用例必须包含无参数的 `run_test()` 函数，返回 `(Result, msg)`
- 新增用例必须注册进对应 `config/test_plan_v*.yaml` 的 `tests` 列表
- 新增 DUT 工具 RPM 放入 `tools_rpms/` 目录
- 配置变更需同步更新 `CLAUDE.md`

---

## 许可证

本项目仅供内部使用。

---

<p align="center">
  <i>kunlun 测试平台 — 让整机测试更简单</i>
</p>
