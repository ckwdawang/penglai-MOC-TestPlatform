# CLAUDE.md — 蓬莱测试平台工程文档

> **本文只讲「架构与机制」**。使用步骤看 `README.md`，当前进度与待办看 `handover.md`，
> 硬约束与规范看 `AGENTS.md`。四份文档不互相复制（历史上正是因为互相抄，删了文件三处都还在提）。
>
> 本目录为独立开发副本，与 `D:\kunlun` 已分叉、不共享。
> 所有用例数量、目录、参数以本目录实际的 `config/test_plan*.yaml` 与源码为准。
>
> 最近更新：**2026-12-11**（补 Web 平台章节；更新现网地址；清理失效引用与历史流水）

---

## 1. 工程概述

- **蓬莱平台**：测试执行器 + FCT 用例集。从 Windows（本机）或 Linux（测试主机）通过 SSH 驱动 BMC/OS/PC 设备
- **双版本并行**：MOC 1.5（J43 Atom C3958）+ MOC 2.0（J44 Xeon D-1533N），通过 `--suite` 切换
- **双链路**：
  - **FCT 链路**（`TestRunner.py`）：按 `config/test_plan_v1.5.yaml`（19 项）或 `test_plan_v2.0.yaml`（33 项）执行用例集，连 BMC/OS/PC 做功能检查
  - **KK 链路**（`run_test.py --mode kk`）：下发 Kingkong 压测框架到 DUT，轮询结果并归档；支持 MOC 1.5/2.0 版本切换
- **连接模型**：SSH 长连接会话管理（见第 4 节），测试全程复用，结束统一关闭
- **交付**：pyc-only 离线包，部署到测试主机运行
- **当前测试对象**：MOC 2.0（Xeon D-1533N）为主力，MOC 1.5 为兼容；现网地址见第 11 节

---

## 2. 运行形态：Web 是主入口，CLI 是底层

2026-10 之后平台的主入口已经变成浏览器。**CLI 没有被废弃**，但它是被 Web 调用的那一层。

| 形态 | 入口 | 谁在用 | 说明 |
|---|---|---|---|
| **Web（主）** | `py -3.9 app.py` → `http://<host>:8000/web/` | 现场操作员、看板 | 选机位、整批提交、看实时日志、出报告、统计 |
| **CLI（底层/调试）** | `py -3.9 run_test.py --mode ...` | 开发、单次复现问题 | Web 内部就是用子进程调它，参数完全一致 |
| **旧多 DUT（legacy）** | `py -3.9 run_multi.py` + `scheduler/` | 历史脚本 | 功能可用但**已被 Web 批次取代**：它不写 `runs`/`lots` 表，看板看不到，也没有报告归档。新需求不要再往这里加 |

**关键约束**：Web 调 CLI 时**禁止传 `--mode both`**。`both` 模式会在 FCT 结束后 `input()` 询问是否继续 KK，后台进程没有 stdin，会永久卡死。Web 的做法是分两次调用（`--mode fct`、`--mode kk`）。

---

## 3. Web 平台（当前主入口）

### 3.1 启动与页面

```bat
cd C:\蓬莱测试平台
py -3.9 app.py                                   :: 默认 0.0.0.0:8000
set MAX_CONCURRENT_RUNS=40 && py -3.9 app.py     :: 老化架整批上架，按槽位数调并发
```

- 必须用 `py -3.9`（系统默认 python 是 3.14 空环境，缺 yaml/paramiko）
- 环境变量：`API_HOST` / `API_PORT` / `MAX_CONCURRENT_RUNS` / `DB_PATH` / `SESSION_TTL_HOURS` / `LOG_RETENTION_DAYS`

| 页面 | 路径 | 用途 |
|---|---|---|
| 单台测试 | `/web/` | 选机位、勾测试项、看实时日志（SSE）、开报告 |
| 槽位看板 | `/web/grid.html` | 一屏看全部槽位、扫码投入、整批提交、批次追踪 |
| 统计与对比 | `/web/stats.html` | 测试项失败率聚合、两轮结果对比 |
| 机位配置 | `/web/duts.html` | 机架尺寸、槽位与 DUT 档案增删改、导入导出 |
| 接口文档 | `/docs` | OpenAPI（需登录） |

### 3.2 数据模型（`data/test.db`，SQLite + WAL）

| 表 | 作用 | 要点 |
|---|---|---|
| `tasks` | 旧单任务表 | 仅 `/api/tasks` 旧接口写入；runs 链路不碰它 |
| `runs` | **一轮测试**（核心） | `dut_id`/`os_ip`/`slot_code`（下发时快照）/`stages`/`status`/`lot_id`/`report_dir` |
| `run_stages` | 一轮里的阶段（fct/kk） | 与 `runs` 一对多 |
| `run_items` | 测试项级结果 | 供统计、对比、只重跑失败项 |
| `lots` | 批次（老化架整批上架） | `phase` = `fct` → `kk` → `done` |
| `dut_profiles` | **机位档案**（唯一真相） | `slot_code` 挂物理位置；`os_pass` 加密落盘 |
| `app_settings` | 机架尺寸等 KV | `rack_rows` / `rack_cols` / `rack_name` |
| `users` / `sessions` | 账号与会话 | scrypt 哈希；会话表支持"立刻踢人" |

`config/dut_profiles/*.yaml` **已降级为导入/导出源，运行时不读**。详见 `docs/机台配置功能规则.md`。

### 3.3 一轮测试是怎么跑起来的

```
浏览器 POST /api/lots 或 /api/runs
  → run_manager.submit_run()   校验 profile（enabled / os_ip / env），取 DUT 独占锁
  → runs.create_run()          写 runs（pending），快照 slot_code
  → ThreadPoolExecutor 提交 execute_run()
       → run_runner 生成临时 plan/suite：
            config/test_plan__run_<id>.yaml
            config/suites/_run_<id>.yaml
       → Popen: run_test.py --mode fct --suite <临时suite>
            env: MOC_SN（跳过扫码）/ MOC_ENV_FILE（每台独立 env）
                 MOC_ROUND_STAMP（轮次目录唯一标识）
       → 若机位绑了 station：先全量前置采集变量 → logs/runs/<id>/vars.json
         （失败即整轮 error，子进程不启动）
       → 按 stages 依次 Popen（先 fct 再 kk）；批次场景下 KK 由
         lot_orchestrator 单独建 run，不在这里连跑
       → 解析日志 → run_items → 定位 report_dir → runs.update_run()
```

- **DUT 独占锁**建在 `os_ip` 上（部分唯一索引，仅对 `pending/running` 生效），不是 `dut_id`
- **临时 plan/suite 跑完即删**，不要为此改 `settings.py`
- **报告目录靠 `round_stamp` 精确匹配**（`<时间戳>_<完整 run_id>`），**禁止扫 mtime 最新目录**——并发时会串台，属误判放行级事故

### 3.4 批次两段式（老化架的核心价值）

40 台一起上架时，先全批跑 FCT，**只有 FCT 通过的机位**才进 KK（KK 一轮 9~10 小时，不能拿坏板去耗）。

- `lots.phase`：`fct` → `kk` → `done`
- `lot_orchestrator.py` 守护线程每 5 秒扫一次（`LOT_ORCHESTRATOR_INTERVAL` 可调），只为 FCT pass 的机位建 KK run（**幂等**）
- 批次状态由 `derive_status()` 从成员 run 实时推导，不依赖落库的 `status` 字段（避免滞后）
- 单台提交不建批次，`lot_id` 为空，顶栏批次胶囊不显示

### 3.5 鉴权与角色

- 服务端 Session + HttpOnly Cookie（`moc_sid`），**不用 JWT**：SSE 的 `EventSource` 不能自定义请求头
- 密码 `hashlib.scrypt`；失败 5 次锁 10 分钟；会话 8 小时滑动续期
- 角色是包含关系：`owner`（开发者）⊃ `admin`（现场运维）⊃ `operator`（工程师）⊃ `viewer`（操作员）
  - 能力元组集中在 `auth.py`：`CAN_RUN` / `CAN_ADMIN` / `CAN_VIEW_STATION` / `CAN_VIEW_PLAN`
    / `CAN_BOARD` / `CAN_CREATE_ADMIN` / `MANAGEABLE`
  - **`operator` 单台发起测试 + 看统计报告；机台配置对它屏蔽**（`/api/duts` 精简、`/api/stations` 403）
  - **`operator` 在看板上只读**（整批提交走 `CAN_BOARD`，仅 owner/admin）
  - **`viewer` 只看阶段/进度/机台状态/日志报告**
  - `owner` 级账号**只能由 owner 管理**（网页可建可删，但 admin 碰不到）；不能操作自己
- 账号可从网页物理删除（`DELETE /api/users/{u}`），删除不可逆且会清会话；
  要保留追溯请用「停用」；唯一的 owner 不能删也不能降级
- 任何角色都能在账号管理页点自己那行改自己的密码（需验原密码）
- 账号日常在网页 `/web/users.html` 创建（owner/admin）；**`owner` 角色只能服务器 CLI 建**
- 服务器 CLI 降级为救急通道：先 `auth.py init-cli-token`，写操作须带 `--token` 或 `MOC_CLI_TOKEN`
- 账号与配置变更写 `audit_log`（谁、对谁、什么动作、何时、来源 IP）

完整机制见 `docs/账号与登录机制.md`。

### 3.6 日志与保留

- 每轮日志：`logs/runs/<run_id>/{fct,kk}.log`；`run_test.py` 自己还会在 `logs/MOC*_runs/` 建轮次目录
- 日志解码统一走 `log_decode.py`（整块优先严格 UTF-8，失败才逐行兜底）
- 保留 30 天（`LOG_RETENTION_DAYS`），只删已终态 run 的日志目录，数据库记录不删

---

## 4. SSH 长连接会话管理

- **`tool/session_manager.py`**：`SessionManager.get(host,port,user,pass)` 按 `(host,port,user)` 缓存 `_Session`；每个 `_Session` 持 paramiko client + `threading.Lock`（同设备命令串行，支撑并行用例组）；`connect()` 检测 transport 失效自动重建；keepalive 30s；`close_all()` 结束统一关闭
- **`tool/ssh_runner.py`**：`SSHRunner(hostname,username,password)` 内部即 `SessionManager.get(...)`；`connect()` 幂等；`run()` 带设备锁；`close()` = 归还不真断；`hard_close()` 真断；保留 `.client` property（`run_test.py` 的 sftp 部署依赖）
- **用例无需改动**：旧代码 `SSHRunner(...)→connect()→run()→close()` 自动获得长连接行为
- **收尾**：`TestRunner.py` 结束统一 `SessionManager.close_all()` + KeyboardInterrupt 兜底；用例子进程化后，进程内的连接随子进程退出由 OS 回收

---

## 5. 目录结构

```
C:\蓬莱测试平台\
├── app.py                   # Web 服务入口（FastAPI，端口 8000）
├── run_test.py              # CLI 编排入口：--mode fct|kk|both|deploy|permfix|env_v15|env_v20
├── TestRunner.py            # FCT 执行器：解析 testplan、分组（串/并行）、生成 JUnit/HTML 报告
├── run_runner.py            # 单轮执行体：按 stage 调 run_test.py，收尾落库
├── run_manager.py           # 提交/停止/续跑，线程池与 DUT 独占锁
├── runs.py / lots.py        # runs / run_stages / lots 表
├── run_items.py             # 测试项级结果与统计
├── profiles.py / dut_store.py# 机位档案门面 / SQLite 持久层
├── secret.py                # 机位密码 Fernet 加密（密钥 data/.mpwy_key）
├── auth.py                  # 账号、会话、角色能力、审计、CLI token
├── db.py / models.py        # SQLite 连接层 / 数据模型
├── executor.py / worker.py  # 旧单任务执行器（只服务 /api/tasks 旧接口）
├── planner.py               # suite / testplan 读取与临时 plan 生成
├── log_decode.py            # 日志编码判定（唯一入口）
├── log_retention.py         # 日志保留清理
├── station_schema.py        # 机台/方案配置校验（通用平台 P1）
├── variable_store.py        # 四层变量 + ${} 解析（P2）
├── transport.py             # ssh/sftp/ftp/serial 统一连接层（P3）
├── extract_runner.py        # 变量全量前置采集（P3）
├── lot_orchestrator.py      # 批次阶段推进（FCT→KK）
├── fct_init.py              # 独立环境检查入口（与 run_test 内部调用 env_checker 是平行入口）
├── run_multi.py             # 旧多 DUT 入口（legacy，见第 2 节）
├── build_pkg.py             # pyc 封装脚本（含打包后冒烟测试）
├── config\
│   ├── stations\            # 机台配置（机位 station 字段指向此处，P4-B 已接入）
│   ├── plans\               # 测试方案（与机台解耦）
│   ├── globals.yaml         # 平台级全局变量
│   ├── vars.py              # 用例侧读取 MOC_VARS_FILE
│   ├── env\{dev,j43,demo}.yaml   # 设备与基线配置（含凭据，不入库）
│   ├── suites\{v1.5,v2.0}.yaml   # suite → env + test_plan + testcase_dir
│   ├── test_plan_v1.5.yaml       # 19 项启用 / 26 个用例文件
│   ├── test_plan_v2.0.yaml       # 33 项启用 / 58 个用例文件
│   ├── test_plan.yaml            # 旧 id 体系，仅兼容无 --suite 的旧调用
│   ├── settings.py               # 加载 env、解析 --suite、导出 suite 符号
│   ├── kk_test.yaml / sn_bind.yaml
│   └── dut_pool.yaml             # 旧多 DUT 资源池（legacy）
├── MOC1_5_FCT\              # 26 个用例 .py（19 项进 testplan）
├── MOC2_0_FCT\              # 58 个用例 .py（33 项进 testplan）
├── DEMO_FCT\                # 9 个演示用例（不连真实设备）
├── testcase\                # 遗留目录，仅 DMESG_CHECK.py + __init__.py
├── tool\                    # session_manager / ssh_runner / env_checker / sn_binder / material_gen / i2c_utils / blacklist_check
├── util\                    # banner / report / html_report / confirm_dialog
├── Log\logger.py            # 日志：每用例独立文件 + test.log
├── web\                     # 前端（原生 JS，无构建链）：index / grid / stats / duts / login
├── scheduler\ monitor\      # 旧多 DUT 调度与 Flask 监控面板（legacy）
├── docs\                    # 机制文档（机台配置规则、账号与登录机制）
├── data\                    # 运行时数据：test.db / sn_bind / material / .mpwy_key
├── logs\                    # runs\<run_id>\ 与 MOC*_runs\<轮次>\
├── tools_rpms\              # FCT 环境 RPM 包（fct_env_list.yaml / install_fct_env.sh / tarball）
└── dist\                    # pyc 封装产物
```

> 旧版目录 `D:\kunlun` 里的文档（维修手册、KK 分析、打包规范等）**不在本工作区**，不作为本版能力依据。

---

## 6. 配置结构

### 6.1 Suite 选择

```
config/suites/
├── v1.5.yaml    # env=j43, testcase_dir=MOC1_5_FCT, test_plan=test_plan_v1.5.yaml
└── v2.0.yaml    # env=dev, testcase_dir=MOC2_0_FCT, test_plan=test_plan_v2.0.yaml
```

- `--suite v1.5|v2.0` 优先级最高；菜单选项 1/2/3 对应 V1.5/V2.0/自定义
- suite 联动 `env` / `test_plan` / `testcase_dir`，**优先于 `--env`**
- 实现：`config/settings.py` 在 import 期解析 `--suite` 并写入模块级 `TEST_PLAN_FILE` / `TESTCASE_DIR` / `SUITE_NAME`，同时导出 `SUITE_DIR` 与 `get_suite_info()`
- 无 suite（默认）：`test_plan.yaml` + `MOC1_5_FCT` + `env=dev`，兼容旧调用

### 6.2 env 配置（KK 式三分区）

```yaml
# config/env/j43.yaml
devices:
  os:   {host: ..., user: root, pass: ...}
  bmc:  {host: ..., user: root, pass: ...}   # J43 无独立 BMC，与 os 同地址
baseline:      # 期望值/阈值（SSD POH、USB IOPS、iperf、FRU、SEL 白名单…）
global_tools:  # 命令/工具路径（ipmitool、eeupdate64e、iperf3…）
```

- `settings.py` 把 `devices.*` 展开为 `ssh_host/ssh_user/ssh_pass/ssh_oshost/...`，`baseline`/`global_tools` 平铺，用例 `get_env_config()` 零改动
- 支持 `${ENV_VAR}` 替换；`--env <name>` 切换文件
- **Web 平台不直接改 env**：每台 DUT 用 `env_factory` 生成临时 env（`MOC_ENV_FILE` 传入），账号取自机位档案或 env

### 6.3 当前可用 env

| env | 目标 | 状态 |
|---|---|---|
| `j43` | MOC 1.5（Atom C3958，CentOS 7.8） | 在用 |
| `dev` | MOC 2.0（Xeon D-1533N，alios7） | 在用 |
| `demo` | 演示（`192.0.2.10`，文档保留地址） | 演示专用，不连真机 |

---

## 7. FCT 用例集

### 7.1 V1.5（`MOC1_5_FCT/`，19 项启用 / 26 个用例文件）

| ID | 用例模块 | 备注 |
|----|----------|------|
| 1 | `Power_cable_check` | |
| 3 | `CHECK_POWER_ON_MOC` | |
| 4 | `RTC_CLOCK_SET_MOC` | |
| 5 | `VPD_CHECK_FOR_CPU_BOARD` | |
| 6 | `VPD_CHECK_FOR_FPGA_BOARD` | |
| 8 | `CHECK_MAC_OVER_IE_LAN` | |
| 9 | `SCAN_PCI_DEVICE_SERVER_OS` | |
| 10 | `SCAN_PCI_DEVICE_MOC_OS` | |
| 12 | `CHECK_RUN_RESULT_FOR_SERVER_PCIE_TEST` | timeout 600s, retry 3 |
| 13 | `IPERF_SERVER` | |
| 24 | `IPERF_SERVER_ON_PC` | 必须排在 14/15 之前 |
| 14 | `IPERF_TEST_MOC_RJ451` | |
| 15 | `IPERF_TEST_MOC` | retry 3 |
| 16 | `FPGA_IMAGE_CHECK_MOC` | 只打印实际值，不做版本比对 |
| 17 | `IE_SEND_TEMP_TO_CPLD` | |
| 20 | `LED_Blink_check` | timeout 25s |
| 21 | `SDR_DUMP_MOC` | |
| 22 | `LINUX_EXEC_DMESG_CLEAR` | |
| 23 | `LINUX_EXEC_SEL_CLEAR` | |

- 未启用 id `2、7、11、18、19`：已**整行移除**（不是注释），重启用需负责人确认
- 未注册的用例文件：`CHECK_POWER_OFF_MOC`、`CHECK_POWER_OFF_OS`、`CHECK_RUN_RESULT_FOR_MOC_PCIE_TEST`、`DMESG_CHECK`、`SEL_INFO_CHECK_MOC`、`SET_MFG_DATE`、`UPDATE_MAC_FOR_RJ45_AND_SFP_25G`

### 7.2 V2.0（`MOC2_0_FCT/`，33 项启用 / 58 个用例文件）

| ID | 用例模块 | 备注 |
|----|----------|------|
| 4-1 | `I2C_Scan_Test` | |
| 7-1 | `CHECK_SSD_Power_On_Hours_750` | POH ≤ 750h |
| 10-1 | `USB3_0_CHECK` | |
| 11-1 | `LED_POWER_ON` | PASS 后弹人工确认框 |
| 11-2 | `LED_POWER_OFF` | PASS 后弹人工确认框 |
| 12-1 | `RTC_CLOCK_SET_Mega` | |
| 12-2 | `RTC_CLOCK_CHECK` | |
| 13-1 | `FW_VERSION_CHECK` | |
| 13-2 | `CHECK_USER_LIST` | |
| 13-3 | `CHECK_IPMI_INFO` | |
| 13-5 | `SSD_FW_CHECK` | |
| 14-1 | `UPDATE_BOARD_MFG_DATE` | |
| 14-3 | `FRU_CHECK` | |
| 15-2 | `BMC_CPU_CHECK` | |
| 15-3 | `BMC_MEM_CHECK` | |
| 15-4 | `RTC_CHECK_Mega` | |
| 15-5 | `CPU_CHECK` | |
| 15-6 | `MEMORY_CHECK` | |
| 15-7 | `SENSOR_TEMP_CHECK` | |
| 15-8 | `FPGA_Chip_ID_Check` | |
| 15-9 | `READ_WRITE_EEPROM_Mega` | |
| 16-1 | `SCAN_PCI_DEVICE_Mega_OS` | |
| 17-2 | `IPERF_TEST_Mega_switch_port` | |
| 18-1 | `USB3_0_TEST` | |
| 19-1 | `BMC_DMESG_CHECK` | |
| 19-2 | `BMC_MESSAGE_CHECK` | |
| 19-3 | `BMC_SEL_INFO_CHECK` | |
| 19-5 | `OS_DMESG_CHECK` | |
| 19-6 | `OS_MESSAGE_CHECK` | |
| 19-7 | `OS_SEL_INFO_CHECK` | |
| 20-1 | `LINUX_EXEC_DMESG_CLEAR` | |
| 20-2 | `LINUX_EXEC_SEL_CLEAR` | |
| 21-1 | `CHECK_SSD_Power_On_Hours` | POH ≤ 800h |

- 其余 25 个 `.py` 为历史用例，未注册进 testplan
- 被注释掉的项（`4-2/4-3/4-4/5-x/10-2/13-4/14-2/15-1/17-1/18-2`）保持原状，重启用需负责人确认

---

## 8. FCT 执行机制

- `test_plan.yaml`：`tests:` 列表，`parallel` 字段分组——连续相同 `parallel` 值合并为组；并行组用 ThreadPoolExecutor，串行组按序执行
- **失败是否继续**：由 `TestRunner.execute_plan()` 按**单项** `fail_continue` 判定（并行组与串行组各一处），不是全局开关；缺该字段默认 `False`（失败即停）。当前两套 testplan 启用项全部为 `true`
- **用例执行（子进程化）**：`TestRunner.run_module_test()` 用 `multiprocessing.get_context("spawn")` 拉起子进程 → `importlib.import_module('testcase.'+name)` → `run_test()`；结果经 `Queue` 回传
- **超时**：`join(timeout) + terminate()` 强杀子进程，超时归 `Result.FAIL`，并补记一行日志
- 重试 `retry+1` 次（仅 FAIL/SKIP 重试）
- 报告：`logs/MOC1_5_runs|MOC2_0_runs/<轮次>/test_report.xml` + `.html`；`logs/` 根保留最新副本
- 退出码：有 FAIL/ERROR 为 1

### 8.1 FCT 环境初始化检查

- **实现**：`tool/env_checker.py` 的 `EnvChecker`
- **入口**：`run_test.py` 的 `run_env_check()` 直接调用（**不是**调 `fct_init.py`）；`fct_init.py` 是供人工单独执行的平行入口
- **自动安装**：`--auto-install` 启用；下载 RPM → 打包（含 `install_fct_env.sh`）→ 上传 → 解压 → MD5 校验 → `rpm -ivh`（失败回退 `--nodeps --force`）
- **保护策略（重要）**：DUT 已装的包（任意版本）直接跳过、工具二进制已存在也跳过，**绝不替换 DUT 原有工具**；只对完全缺失的包安装
- **RPM 清单**：`tools_rpms/fct_env_list.yaml` 共 28 包 = 13 工具包 + 14 依赖包 + 1 用户补充包（`libi2c-devel`，需手动放入 cache）

**检查项**（按 suite 过滤）：

| 类别 | MOC 2.0 | MOC 1.5 | 说明 |
|------|---------|---------|------|
| 控制机 | Python/paramiko/pyyaml/iperf3.exe | 同左 | 阻断 |
| 连接 | OS SSH + BMC SSH + PC ping | OS SSH + PC ping | BMC 仅 MOC 2.0 |
| BMC 工具 | ipmitool/i2cdetect/dmesg | 跳过（无独立 BMC） | 仅 MOC 2.0 |
| OS 工具 | 11 项 + `ipmi0` 设备 | 7 项子集 + `ipmi0` 设备 | 阻断；`/dev/ipmi0` 缺失时自动 modprobe 并写 `/etc/modules-load.d/ipmi.conf` |
| FPGA i2c | 不检查 | 动态识别：加载 i2c-dev/i2c_i801/i2c_ismt，优先 iSMT，兼容 7ffe133000 | 仅 MOC 1.5，阻断 |
| 可选文件 | eeupdate64e/moc_i2c_st.sh/issdcm | eeupdate64e/isc_ipmitool | 警告不阻断 |
| 网络 | DUT→PC iperf3 端口可达（未运行则自动拉起本地 `iperf3.exe -s`） | 同左 | 阻断 |

---

## 9. KK 链路

### 9.1 配置

- `config/kk_test.yaml`：`kk_version`(moc20/moc15)、`kk_host/user/password`（空则复用 dev.yaml os 段）、`kk_remote_dir`、`kk_local_dir`、`kk_auto_deploy`、`kk_start_cmd`、轮询 60s / 上限 48h
- 版本切换：`kk_version` 或命令行 `--kk-version moc15|moc20`
- 远端目录：`kk_remote_dir = /home/kk/kingkong_3.6.34-48`（两个版本共用同一目录，靠 testcase 区分）
- MOC 2.0 启动：`kk.pyc -m default -t default -c testcase/testcase_full.yaml`
- MOC 1.5 启动：`kk.pyc -m default -t default -c testcase/testcase_J43_moc15.yaml`
- `kk_local_dir` 为空 = 平台不自动上传包，KK 离线包由人工放到 DUT 的 `/home/kk` 下

### 9.2 流程

`start_kk`（pkill → `mkdir -p kklog` → nohup+setsid 启动）→ `wait_kk_finish`（轮询）→ `fetch_kk_report`（拉 `kk_process.yaml`/`TestReport`）→ `parse_kk_result` → `generate_kk_html_report`

### 9.3 MOC 1.5 启动前 CMCI 修复

KK 启动前自动执行（避免 `InitCheckTest` FAIL）：

```bash
cp /var/log/messages /var/log/messages.bak.$(date +%s)
> /var/log/messages
service rsyslog restart 2>/dev/null || systemctl restart rsyslog 2>/dev/null
for f in /var/log/messages-*; do > "$f" 2>/dev/null; done
dmesg -C
ipmitool sel clear
```

---

## 10. 封装与部署

- `build_pkg.py`：复制源码 → `compileall` → pyc 移回模块级 → 删全部 `.py` → **冒烟测试**（默认开启，`--no-smoke` 跳过）→ zip
- **pyc 与 Python 3.9 强绑定**：目标机必须同版本
- 实测产物：105 条目 / 92 pyc / 0 py
- 依赖：`requirements.txt` = pyyaml + paramiko（含 bcrypt/cryptography/pynacl/cffi 等传递依赖）；
  `monitor/` 另需 flask + flask-socketio（仅旧监控面板用）
- 测试主机运行：`$HOME/miniconda3/bin/python run_test.pyc`
- **排除规则**：`.venv/.git/.idea/__pycache__/dist/logs/runs/.pytest_cache/.git_pre_scrub_backup/.doc_backup_`，以及文件 `build_pkg.py`、`replay_*.log`
- ⚠ **未排除** `data/`（真实 SN 绑定与物料）、`config/env/`（含凭据）、`tools_rpms/`（rpm 与 tarball）——外发前必须人工确认

---

## 11. 环境与设备

| 角色 | 地址 | 说明 |
|---|---|---|
| **测试主机** | `192.168.1.253`（历史地址，换网段后以现场为准） | miniconda3 Python 3.9；程序目录 `~/kunlun_update816` |
| **DUT（MOC 2.0）** | `192.168.70.110` | Xeon D-1533N，alios7 |
| **BMC（MOC 2.0）** | `192.168.70.12` | 独立 BMC，ARMv6 AST2500 |
| **DUT（MOC 1.5）** | `192.168.70.100` | Atom C3958，无独立 BMC（ipmitool 走本地） |
| **治具 PC** | 本机 Windows | `iperf3.exe -s`，端口 5201；环境检查会自动拉起 |

> 地址以 `config/env/*.yaml` 与「机位配置」页的 `os_ip` 为准，**机位档案里的值会覆盖 env**。
> 换网段时两处都要改，只改一处会出现"能连上但不是你以为的那台"。

**DUT 已装工具**：ipmitool 1.8.18、fio 3.7、iperf3 3.1.7、i2c-tools 3.1.0（均 RPM 离线安装）、eeupdate64e、gcc、kernel-devel 4.9.168

**内核模块**：`ipmi_si`、`ipmi_devintf`（`/dev/ipmi0` 可用）、`alimemreg.ko`（KK MemPerfTest 依赖）

**缺失**：`isc_ipmitool`（MOC 1.5 FPGA 检查，用例回退 `ipmitool raw`）、`h2osde-lx64`（UUID 编程）

---

## 12. 常用命令（CLI 层；Web 用法见 README）

```bash
# Windows 本机：系统默认 python 是 3.14 空环境，一律用 py -3.9
# Linux（测试主机）直接用 python

# === FCT ===
py -3.9 run_test.py --mode fct --suite v1.5      # MOC 1.5 FCT
py -3.9 run_test.py --mode fct --suite v2.0      # MOC 2.0 FCT
py -3.9 TestRunner.py --suite v2.0               # 直接跑执行器
# 单用例调试：TestRunner 没有 --cases 参数；临时注释 testplan 其它项，或
#   py -3.9 -c "from MOC1_5_FCT import RTC_CLOCK_SET_MOC as m; print(m.run_test())"

# === 环境检查 ===
py -3.9 fct_init.py                              # MOC 2.0（默认）
py -3.9 fct_init.py --suite v1.5                 # MOC 1.5
py -3.9 fct_init.py --json                       # JSON 输出

# === KK ===
py -3.9 run_test.py --mode kk                    # MOC 2.0
py -3.9 run_test.py --mode kk --kk-version moc15 # MOC 1.5
py -3.9 run_test.py --mode kk --dry-run          # 本地演练（FakeSSH）

# === Web / 账号 ===
py -3.9 app.py                                   # 起服务（8000）
py -3.9 auth.py list                             # 列账号
py -3.9 auth.py create-user --name X --role operator

# === 打包 ===
py -3.9 build_pkg.py --src C:\蓬莱测试平台 --out C:\蓬莱测试平台\dist\kunlun_linux.zip

# === 测试主机运行 ===
ssh emadmin@<测试主机> && cd ~/kunlun_update816 && $HOME/miniconda3/bin/python run_test.pyc
```

---

## 13. 注意事项（坑清单）

1. 长连接下 `ssh.close()` 不真断；需真断用 `hard_close()`，统一收尾 `SessionManager.close_all()`
2. pyc 包内只有 `TestRunner.pyc`；`run_fct` 已自动选 `.pyc`
3. `mkdir -p kklog` 不能省（KK import 期 IOError）；测试期间严禁第二个 kk 实例
4. 全量 KK 前 `rm -rf kklog`（残留会导致 PASS 被 skip）
5. DUT 查询脚本需兼容 py2.7；cmd 下 `python -c` 引号易坏 → 写临时脚本落盘
6. 超时不依赖 func-timeout/SIGALRM：`join(timeout)+terminate()`，超时归 FAIL
7. `logs/` 不入包（运行时创建）；`config/env/*.yaml` 含密码，属交付正常范围
8. **Windows 解释器**：默认 `python` 是 3.14 空环境，跑会 `ModuleNotFoundError: yaml`；一律 `py -3.9`，也不要给 3.14 另装依赖
9. 打包必须在源码目录执行 `build_pkg.py`；覆盖测试主机程序目录前先备份 `dev.yaml`
10. **用例子进程化**：每用例一个 spawn 子进程（1~2s 开销）；Windows 上 spawn 会重新 import 主模块，入口必须有 `if __name__ == "__main__"` 保护
11. **SEL 白名单**：`SEL_INFO_CHECK_*` 只允许白名单事件存在，未命中直接 FAIL
12. **J43 无独立 BMC**：ipmitool 走本地（OS 与 BMC 同地址）；`SET_MFG_DATE` 的 raw 命令不适用
13. **MOC 1.5 CMCI 风暴**：`dmesg -C` 不够，必须轮转 `/var/log/messages`（见 9.3）
14. **MOC 1.5 KK 包**：`/home/kk/kingkong_3.6.34-48`，用 `testcase/testcase_J43_moc15.yaml`
15. **MOC 1.5 Fail_Continue**：包内 PPU/NIC/FpgaPerf 等无硬件用例全部设为 `Fail_Continue: 1`
16. **`settings.py` 必须导出 suite 符号**：`get_suite_info`、`SUITE_DIR`、`TESTCASE_DIR`、`SUITE_NAME`，缺任一即 `ImportError`（曾导致两个入口全挂）
17. **FCT 自动安装**：tarball 路径统一 `/tmp/fct_env.tar.gz`（下划线），`md5sum.txt` 用 Unix 换行；`cu`(uucp) RPM 在 aliyun 不存在，已移除
18. **SENSOR_TEMP_CHECK 段解析**：alioem 输出按 `\n={3,}` 分段逐段校验；用 `\n\n={3,}` 会跨段污染
19. **多 DUT env 隔离**：每台 DUT 独立 env 文件，`MOC_ENV_FILE` 传给子进程
20. **`fct_init.py --dut` 不可用**：它读 `dut_pool.yaml` 的 `duts.<id>["env"]` 嵌套键，而该文件只有 `devices/baseline/global_tools`，必报 `No env config`。多 DUT 用 Web 看板，不要用这个参数
21. **KK 报告不是步骤序**：`generate_kk_html_report()` 按 `report.items()` 遍历（即 YAML 键序/字母序），注释里写的"按测试步骤顺序"与实现不符；要步骤序必须改造代码或后处理
22. **KK 无效 PASS 无法自动判定**：`parse_kk_result()` 只做字符串包含，不校验 `ErrorMessage`，不识别 `Skip Stress`/`No device`/`Terminated`；验收必须人工核对 `TestReport.yaml`
23. **旧多 DUT 的 KK 不产 HTML**：`scheduler/dut_worker.py` 是 `run_test.py` 逻辑的复制版，`_fetch_kk_report` 只解析 `TestReport.yaml` 填状态
24. **报告串台（历史事故）**：轮次目录靠 `round_stamp`（`<时间戳>_<完整 run_id>`）匹配，禁止用 run_id 前 6 位，禁止扫 mtime 最新目录
25. **`--mode both` 不能给后台进程用**：会 `input()` 卡死；Web 必须分两次调用
26. **收尾步骤要吞 BaseException**：外部删除钩子可能抛 `SystemExit`（不是 `Exception`），逃逸后 `runs.update_run()` 不执行，run 会永远停在 running

---

## 14. 文档分工与索引

**一份文档只讲一件事**，不要在别处复制同样的内容：

| 文档 | 只讲 | 不讲 |
|---|---|---|
| `CLAUDE.md`（本文） | 架构、机制、坑 | 使用步骤、当前进度 |
| `README.md` | 安装、使用、命令示例 | 内部实现细节 |
| `handover.md` | 当前进度、已知问题、回归标准 | 架构说明 |
| `AGENTS.md` | 硬约束、开发规范、变更记录 | 重复的架构长文 |
| `docs/机台配置功能规则.md` | 机位/槽位数据模型与接口 | 其他模块 |
| `docs/账号与登录机制.md` | 账号、会话、密码、角色 | 其他模块 |

> 旧版 `D:\kunlun` 下的文档（维修手册、KK 分析、打包规范、`KKAllTest.md` 等）不在本工作区，不作为本版依据。
