# MOC 测试平台交接文档

> 交接基线：2026-10-26（2026-10-28 修订：文档口径对齐 + 补入代码核查结论）  
> 项目根目录：`C:\蓬莱测试平台`（本版为独立开发副本，与 `D:\kunlun` 已分叉、不共享；本文件只描述本工作区）  
> 适用对象：WorkBuddy / 接手开发与现场测试人员  
> 原则：以当前代码、`config/` 和实际 testplan 为准；README、CLAUDE、AGENTS 中存在历史漂移，不能直接当作当前事实。

---

## 1. 项目目标、边界与约束

### 1.1 项目目标

MOC 测试平台用于服务器/MOC 卡自动化测试，覆盖：

- MOC1.5、MOC2.0 的 FCT 功能测试；
- KK（Kingkong/金刚）整机压测下发、轮询、日志回拉与结果判定；
- SN 扫码绑定、FRU 注入、测试结果回填与物料记录；
- FCT/KK HTML、JUnit 报告归档；
- 多 DUT 调度与 Web 监控（可选）；
- 维修手册生成与故障定位资料维护。

### 1.2 当前测试范围

| 对象 | Suite | 当前 testplan | 用例目录 | 说明 |
|---|---|---|---|---|
| MOC1.5 / J43 | `v1.5` | `config/test_plan_v1.5.yaml`，当前 **19 项启用** | `MOC1_5_FCT/`（26 个用例文件） | 2、7、11、18、19 已整行移除（不是注释） |
| MOC2.0 | `v2.0` | `config/test_plan_v2.0.yaml`，**33 项启用** | `MOC2_0_FCT/`（58 个用例文件） | 目录迁移已完成，配置已指向新目录 |

注意：

- `config/suites/v1.5.yaml` 描述已于 2026-10-28 对齐为「19 项启用 / 26 个用例文件」；`AGENTS.md` 同步为 19 项。MOC1.5 维修手册仍是 24 项文档口径（手册覆盖范围大于当前启用项），**执行以 testplan 为准**。
- `config/suites/v2.0.yaml` 的 description 已于 2026-10-28 由「58 条旧用例」改为「33 项启用 / 58 个用例文件」——**58 指的是 `MOC2_0_FCT/` 里的用例文件数，不是 testplan 启用项数**。
- `config/test_plan*.yaml` 的顶层字段是 **`tests`**，不是 `testcases`。

### 1.3 需求边界

平台负责：

- 测试编排、环境检查、SSH 执行、结果收集、报告生成；
- KK 包启动/轮询/日志拉取/结果解析；
- SN 绑定、FRU 注入、物料记录；
- 测试失败后的日志取证与人工维修辅助。

平台不负责：

- 自动烧录、刷 BIOS、刷 FPGA、重启、下电、拆装；
- 芯片级/BGA 级维修；
- KK 用例开发与参数设计；
- 未授权的第三方依赖安装。

### 1.4 禁止修改项

- 不删除、覆盖或破坏现有测试用例及其 PASS/FAIL 输出。
- 不擅自大范围重构已稳定代码，只做增量修复。
- 不自动执行烧录、刷 BIOS、重启、下电、拆装、换件。
- 未经确认不新增第三方依赖。
- 不修改 `MOC2.0_FCT维修操作手册_v1.1.docx` 中用户已补充的 44 张图片，不重新生成覆盖当前手册。
- 不把 `FPGA_IMAGE_CHECK` 改回固定比对 `3f/04/10/70/02`；当前语义是打印实际值、不做版本判定。
- 不重新启用当前 testplan 中被注释的测试项，除非负责人确认。
- 不修改原始 PDF；PDF 仅允许按规则提取文本。

### 1.5 业务约束

- FCT 与 KK 分开执行；正式维修闭环要求 FCT 通过且 KK 通过。
- MOC2.0 的核心 KK 项是 `Moc2StressTest`；`OEMMocPCIe` 在当前包返回 “not suit Moc1.5”，不能作为 MOC2.0 的通过依据。
- `Result=PASS` 但带 `Skip Stress`、`No device`、`Terminated`、无子测试日志时，不能算有效 PASS。
- formal 模式默认要求扫码绑定 SN；debug 模式跳过绑定但仍生成物料。
- 当前 `config/sn_bind.yaml` 的 `retest_policy` 为 `allow`；不要按旧文档的 `block` 理解。
- 所有 DUT 凭据存放在 `config/env/*.yaml`，不要复制到工单、日志或外部文档。

---

## 2. 整体架构、模块与依赖

### 2.1 执行链

```text
run_test.py
  ├─ FCT: 环境检查 -> TestRunner.py -> 每个用例独立子进程 -> JUnit/HTML
  ├─ KK : ensure_kk_deployed（缺包自动部署）-> 环境清理/启动 -> kk.pyc -> 轮询
  │        -> TestReport.yaml -> KKtest_report.html -> 归档
  └─ both: FCT 完成后询问是否继续 KK
```

### 2.2 关键模块

| 路径 | 作用 |
|---|---|
| `run_test.py` | 主入口；FCT/KK/both/deploy/permfix/env 菜单与 CLI；KK 日志拉取和 HTML 报告 |
| `TestRunner.py` | FCT 执行器；读取 testplan，按 `parallel` 分组，用例子进程隔离，超时强杀，生成 JUnit/HTML |
| `fct_init.py` | 独立环境检查入口；`--suite v1.5/v2.0`、`--dut`、`--json` |
| `run_multi.py` | 多 DUT 并发入口；读取 `config/dut_pool.yaml` |
| `config/settings.py` | suite/env/testplan 联动；展开 devices/baseline/global_tools；`MOC_ENV_FILE` 多 DUT 覆盖 |
| `MOC1_5_FCT/` | MOC1.5 用例集；当前 testplan 19 项启用 |
| `MOC2_0_FCT/` | MOC2.0 用例集；当前 testplan 33 项启用 |
| `tool/session_manager.py` | SSH 长连接池，按 host/port/user 缓存连接 |
| `tool/ssh_runner.py` | SSH 执行封装；长连接复用；暴露 `.client` 供 SFTP 使用 |
| `tool/local_runner.py` | 本地 subprocess 执行，接口兼容 SSHRunner |
| `tool/env_checker.py` | 控制机/DUT 工具、连接、文件、网络、i2c 检查 |
| `tool/i2c_utils.py` | MOC1.5 FPGA i2c 动态识别：优先 iSMT，兼容 `7ffe133000` |
| `tool/sn_binder.py` | SN 校验、绑定、结果回填、FRU 注入 |
| `tool/material_gen.py` | `data/material/material_<SN>_<时间戳>.json` + CSV |
| `tool/blacklist_check.py` | dmesg/messages/SEL/alioem SEL 黑名单与白名单 |
| `util/report.py` / `util/html_report.py` | JUnit XML / HTML 报告 |
| `Log/logger.py` | 主日志 + 每用例日志 + 当前轮次目录 |
| `util/confirm_dialog.py` | 人工确认弹窗（testplan 中带 `confirm` 字段的项，如 v2.0 的 11-1/11-2） |
| `util/banner.py` | 启动横幅（`TestRunner` 执行前打印） |
| `scheduler/` | 多 DUT 调度；`monitor/` 为 Flask + SocketIO 面板 |
| `build_pkg.py` | pyc-only 离线打包，带冒烟测试 |
| `fix_j43_env.py` | J43 环境修复：CMCI/messages 轮转、fio/gcc/kernel-devel —— **仅旧版 `D:\kunlun` 有，本版未包含** |
| `dac_verify.py` | SFP28 DAC 铜缆批量验证（DUT 侧执行）—— **仅旧版 `D:\kunlun` 有，本版未包含** |

### 2.3 关键接口

- 测试用例统一约定：

```python
def run_test():
    # 自行通过 get_env_config()/SSHRunner 连接 DUT
    return Result.PASS | Result.FAIL | Result.SKIP | Result.ERROR, "message"
```

- `TestRunner` 通过 `multiprocessing(spawn)` 导入模块并调用 `run_test()`。
- `SSHRunner.run(cmd, timeout)` 返回对象含 `returncode`、`stdout`、`stderr`。
- `EnvChecker(env_config, suite, auto_install).run_all()` 返回 `List[CheckResult]`。
- testplan 单项字段：`id`、`module`、`enable`、`timeout`、`retry`、`fail_continue`、`parallel`。
- `settings.get_env_config()` 返回扁平化配置；`--suite` 自动联动 env/testplan/testcase_dir。
- SN 通过 `MOC_SN` / `MOC_FRU_SN` 环境变量传递到子进程。

### 2.4 外部依赖

| 依赖 | 用途 | 当前状态/注意 |
|---|---|---|
| Python 3.9 | 控制机运行、pyc 打包 | pyc 与 Python 版本强绑定 |
| Python 2.7 | DUT 上 `kk.pyc` | MOC1.5/MOC2.0 KK 包要求 |
| paramiko | SSH/SFTP 长连接 | 已安装；SFTP 用于 KK 日志拉取/部署 |
| pyyaml | 配置/testplan | 已安装 |
| Flask + flask-socketio | 多 DUT Web 监控 | 可选；缺失不影响 FCT/KK |
| `D:\iperf3.20\iperf3.exe` | PC 端 iperf3 服务端 | 端口 5201；环境检查可自动拉起 |
| DUT 工具 | ipmitool/lspci/lsscsi/smartctl/fio/iperf3/i2c-tools/lsusb/ifconfig | 由镜像或 `tools_rpms/` 提供 |
| SFTP | KK `kklog` tar 拉取、KK 包/RPM 部署 | paramiko SFTP；失败时逐文件兜底 |
| pdftotext 4.00 | PDF 资料提取 | 仅文档维护；不参与运行时测试 |
| python-docx | Word 维修手册生成 | 仅文档维护；当前已安装 |
| gcc/glibc-devel/kernel-devel | KK MemStress 的 alimemreg 编译 | J43 需要；见 `fix_j43_env.py`、`tools_rpms/` |
| WOL | 远程开机 | **当前代码库未实现 WOL**；上下电/重启仍需授权人工操作 |

---

## 3. 进度清单

### 3.1 已完成

- MOC1.5/MOC2.0 FCT 用例集、suite/testplan/env 分层配置。
- FCT 执行器：子进程隔离、超时、重试、JUnit/HTML 报告。
- KK 链路：启动、轮询、日志 tar/SFTP 回拉、`TestReport.yaml` 解析、`KKtest_report.html` 生成、清理 DUT 日志。
- SSH 长连接、本地/远端双执行器、多 DUT 调度、Web 监控。
- SN 扫码绑定、FRU 注入、结果回填、物料记录。
- MOC1.5 CMCI/messages 轮转修复、SEL 清理。
- MOC1.5 FPGA i2c 动态识别：当前识别为 `i2c-1 / iSMT / 7ffe153000`，兼容旧 `7ffe133000`。
- `FPGA_IMAGE_CHECK` 已改为读取并打印实际值，不再比对 `3f/04/10/70/02`；`i2cset` 失败仅告警。
- MOC1.5 手册 v1.1（24 项文档口径）、MOC2.0 FCT/KK 手册 v1.1（33 项 + KK 章，44 张图片由用户补充）。
- MOC2.0 testcase 目录已迁移到 `MOC2_0_FCT/`；`config/suites/v2.0.yaml` 已指向该目录。

### 3.2 当前状态

- 当前 MOC1.5 testplan 已变为 **19 项启用**，已从 testplan 移除的项：`2、7、11、18、19`。
- 最近一次完整 FCT（24 项口径、2026-10-26 18:55）结果为 **18 PASS / 3 SKIP / 3 FAIL**：
  - FAIL：17 温度、19 SEL Bus Fatal Error、20 LED 超时。
  - 16 FPGA_IMAGE_CHECK 与 18 DMESG_CHECK 在该轮为 PASS。
- 当前 19 项 testplan 在 19:34 之后修改，尚未按新 testplan 重跑整轮。
- 单项 `FPGA_IMAGE_CHECK` 当前 PASS，实际值：
  - raw `0x01 0x0A=3e`、`0x01 0x08=02`
  - I2C `0x11–0x14=0x00`
  - `i2cset 0x1/0x2` 失败仅 WARNING。

### 3.3 待办与优先级

| 优先级 | 任务 | 说明 |
|---|---|---|
| P0 | 确认当前 19 项 testplan 是否符合产线口径 | 重新与负责人确认 2/7/11/18/19 从 testplan 移除的原因 |
| P0 | 按当前 testplan 重跑整轮 FCT | 当前 17、20 仍启用，预计仍会 FAIL；需形成新基线 |
| P0 | 处理 17 DIMM0/1 温度 0°C | 检查 DIMM 在位/传感器/BMC SDR；不要直接改阈值 |
| P0 | 处理 20 LED 超时 | 当前代码等待 10s 与 10s 超时冲突，属测试代码/超时配置问题 |
| P1 | 19 SEL Bus Fatal Error | 当前已禁用；重启用前需定位 SEL 来源 |
| P1 | 18 DMESG 检查 | 当前已禁用；重启用前确认黑名单/白名单策略 |
| P1 | MOC2.0 7-1 FAIL 后中止 | 2026-10-28 核查：`fail_continue` 已实现且当前全为 `true`，按源码不应中断；先确认现场运行的 `TestRunner.pyc` 版本再复现（见 §4.4-1） |
| P1 | KK 报告顺序与失败原因展示 | `KKtest_report.html` 已生成，但**当前为 YAML 键序（字母序）**，非 KK 步骤序；无效 PASS 也判不出（见 §4.4-2/3） |
| P1 | formal 模式扫码枪产线验证 | 当前只完成 dry-run/debug 验证 |
| P2 | 手册 TOC/截图 | MOC2.0 手册目录页码需 Word 更新；KK 截图仍为占位 |
| P2 | WOL | 如需远程开机，需新增设计和授权流程 |
| P2 | 文档漂移清理 | README/CLAUDE/AGENTS 的用例数、目录、KK 描述已过期 |

---

## 4. 已知 BUG、坑点、测试方式与回归标准

### 4.1 已知问题/坑点

1. **文档与配置不一致（2026-10-28 已对齐，保留说明以免回退）**
   - 当前 testplan：MOC1.5 19 项、MOC2.0 33 项；用例文件：26 / 58 个。
   - README / CLAUDE / AGENTS / handover / `config/suites/*.yaml` 已统一为上述口径；原来出现过的 `testcase/FCT_Demo`、25/37/58 条、`--cases` 参数、`run_test(ssh, config)` 均已清掉。
   - `AGENTS.md` 的"MOC2.0 迁移 FCT_Demo"待办已标记完成。
   - **仅剩的手册口径差异**：MOC1.5 维修手册仍按 24 项描述（手册覆盖面大于当前启用项），属预期差异，执行以 testplan 为准。
   - 提醒：改文档时不要凭"58 条""24 条"这类历史数字回填，一律先读 `config/test_plan_v*.yaml`。

2. **MOC2.0 7-1 中止（已重新定性）**
   - 历史现象：7-1 FAIL 后整轮退出，未遵守 `fail_continue=true`。
   - 2026-10-28 代码核查：`fail_continue` **已实现**——`TestRunner.py:304`（并行组）与 `:321`（串行组）按**单项字段**判定，缺字段默认 `False`；且当前 `config/test_plan_v2.0.yaml` 的启用项**全部为 `true`**。按当前源码，7-1 FAIL 不会中断整轮。
   - 因此优先怀疑：① 现场运行的是**旧版 `TestRunner.pyc`**（pyc 与源码版本脱钩，打包后未更新）；② 执行器发生未捕获异常导致进程退出。
   - 判据：该轮日志目录是否生成了 `test_report.html` / `test_report.xml`（**未生成即为执行器中途崩溃**，而非 fail_continue 未生效）。
   - 责任边界仍优先按平台/执行器问题处理，不直接判 MOC 卡。

3. **MOC1.5 FPGA_IMAGE_CHECK**
   - 当前只打印实际值，不判断版本是否匹配。
   - `/home/tool/isc_ipmitool` 缺失时回退 `ipmitool`；raw 值可能随工具/器件状态变化。
   - `i2cset 0x1/0x2` 写失败不一定代表版本错误，当前按 WARNING 记录。
   - `i2c-1` 为 `iSMT`，不是旧的 `7ffe133000`；不要改回硬编码。

4. **当前 FCT 失败项**
   - 17：`CPU0 DIMM0/DIMM1 Temp = 0°C`，低于最小阈值 10°C。
   - 19：SEL 含 `Bus Fatal Error`。
   - 20：`LED_Blink_check` 等待 10s，但用例超时也是 10s。
   - 18：DMESG 黑名单容易受 ACPI/i2c/NMI/CMCI 历史日志影响，当前被禁用。

5. **KK 的“PASS 但跳过”**
   - `Result=PASS` 但 `ErrorMessage` 含 `No ... detected` / `Skip Stress` / `Terminated` 时不是有效通过。
   - MOC2.0 必须实际执行 `Moc2StressTest`，并检查六个子项日志。
   - `OEMMocPCIe` 在当前 MOC2.0 包返回 “not suit Moc1.5”，不能作为 MOC2.0 通过依据。

6. **环境/工具**
   - `env_checker` 在 `/dev/ipmi0` 缺失时会尝试 `modprobe ipmi_si` 并写 `/etc/modules-load.d/ipmi.conf`；`ipmi_si` 可能报 “No such device”，但 `ipmitool` 仍可自适应。
   - `i801_smbus` 曾有 IRQ 分配失败，回退 polling；不是 FPGA i2c 失败的唯一原因。
   - 控制台中文常因 GBK 显示乱码；脚本/日志文件用 UTF-8。
   - 本机没有 `rg`，搜索请用 Python 或工具替代。
   - 直接读取 PDF 不被支持；按 `AGENTS.md` 规则使用 `pdftotext -layout -enc UTF-8`。
   - `git main` 当前没有提交历史，不能依赖 git 回滚；修改前手工备份。

### 4.2 测试方式

```bat
rem 环境检查
py -3.9 fct_init.py --suite v1.5

rem FCT（调试模式，跳过扫码）
py -3.9 run_test.py --mode fct --suite v1.5 --test-mode debug

rem FCT（正式模式，需要扫码枪）
py -3.9 run_test.py --mode fct --suite v1.5 --test-mode formal

rem 直接执行 TestRunner（不带 --cases 参数）
py -3.9 TestRunner.py --suite v1.5

rem KK MOC1.5 / MOC2.0
py -3.9 run_test.py --mode kk --kk-version moc15
py -3.9 run_test.py --mode kk --kk-version moc20

rem KK 本地演练
py -3.9 run_test.py --mode kk --dry-run

rem FCT + KK
py -3.9 run_test.py --mode both --suite v1.5

rem 多 DUT
py -3.9 run_multi.py --duts dut-a,dut-b --mode fct
py -3.9 run_multi.py --monitor-only

rem pyc 打包
py -3.9 build_pkg.py --src C:\蓬莱测试平台 --out dist\kunlun_linux.zip
```

- `TestRunner.py` 当前没有 `--cases` 参数；单用例调试建议临时改 testplan 或直接导入模块调用。
- `--test-mode formal` 需要扫码枪；无扫码枪时用 `debug` 做代码回归。
- debug 仍生成物料，SN 记为 `DEBUG`。

### 4.3 回归标准

- **环境**：`fct_init` 无 blocking FAIL；warnings 需记录。
- **FCT**：当前 testplan 全部启用项无 FAIL/ERROR；SKIP 必须记录原因，不能当 PASS。
- **KK**：`TestReport.yaml` 的 `FinalResult.Result=PASS`，`ErrorMessage` 为空；适用测试项无 FAIL/UNKNOWN/NA。  
  ⚠ 平台目前**无法自动判定**这一条：`parse_kk_result` 只做字符串包含判断，不校验 `ErrorMessage`、不识别 `Skip Stress`/`No device`/`Terminated`，`Result: PASS` 但跳过的项仍会被计为 PASS。必须人工核对 `TestReport.yaml`。
- **MOC2.0 KK**：`Moc2StressTest` 实际执行且 PASS；DDR/I2C/L2SW/Logic/PCIe/NET 六项有实际日志并 PASS。
- **维修闭环**：FCT PASS + KK PASS + 同一 SN + 报告/日志/截图/物料记录齐全。
- **手册**：不参与代码回归；但发布前需 Word 更新 TOC，补齐截图占位。

### 4.4 2026-10-28 代码核查确认的事实（与旧文档说法不同，以此为准）

1. **`fail_continue` 已实现**，不是缺失功能：`TestRunner.py:304`（并行组）/ `:321`（串行组）按单项字段判定；当前两套 testplan 启用项全为 `true`。7-1 中止需按 §4.1-2 重新取证，不要直接判执行器逻辑缺失。
2. **KK 报告不是步骤序**：`run_test.py:550` 按 `TestReport.yaml` 的键序（字母序）遍历，549 行注释"按测试步骤顺序"与实现不符。
3. **KK 无效 PASS 平台判不出**：`parse_kk_result`(:455) 只做 `str(dict)` 关键字包含，不校验 `ErrorMessage`、不识别 `Skip Stress`/`No device`/`Terminated`。
4. **多 DUT 的 KK 不产 HTML 报告**：`scheduler/dut_worker.py` 是 `run_test.py` 的复制实现（无 import 复用），`_fetch_kk_report` 只解析 `TestReport.yaml` 填状态；`both` 模式也不询问，直接续跑 KK。
5. **根目录 `KKtest_report.html` 非本平台产物**：含"实跑通过率"字样在源码中搜不到，系外部临时脚本（`%TEMP%/gen_kk_report.py`）调用平台函数后按 `StartTime` 重排的结果，勿当作代码能力引用。
6. **`fct_init.py --dut` 不可用**：读 `duts.<id>["env"]`，而 `dut_pool.yaml` 只有 `devices/baseline/global_tools` → 必报 `No env config`。且 `fct_init.py` 的 env 选择是硬编码（`v1.5`→`j43.yaml`，其余→`dev.yaml`），不走 `suites/*.yaml` 的 `env` 字段。
7. **`environment check` 有一条硬约束**：`tool/env_checker.py:196` 把 `D:\iperf3.20\iperf3.exe` 列为 blocking，控制机换平台会直接 `ENVIRONMENT NOT READY`。
8. **JUnit 报告丢信息**：`util/report.py` 的 `skipped@message` 固定为 `disabled`、`testsuite name` 固定为 `KunLun Offline Demo`，SKIP 的真实原因不落 XML（只在 HTML 与用例日志里）。
9. **用例契约**：`run_test()` **无参数**，返回 `(Result, msg)`；`TestRunner` **没有 `--cases` 参数**，单用例调试需临时改 testplan 或直接 import 模块。
10. **`testcase/` 已是遗留目录**：`FCT_Demo` 已不存在，只剩 `DMESG_CHECK.py` + `__init__.py`。

---

## 5. 代码规范、命名与构建

### 5.1 规范

- Python 函数/变量：`snake_case`。
- 测试模块文件：`UPPER_SNAKE_CASE.py`，如 `FPGA_IMAGE_CHECK_MOC.py`。
- 测试模块必须提供 `run_test()`，返回 `(Result, message)`。
- 新测试项必须加入对应 `config/test_plan_v*.yaml` 的 `tests` 列表。
- 修改测试用例时保留 PASS/FAIL/SKIP/ERROR 输出；禁用项必须在 testplan 中注释并写明原因。
- 不擅自重构稳定代码；一次只改变一个变量。
- 不新增第三方依赖；新增前先确认。
- 所有配置/日志默认 UTF-8；Windows 控制台显示乱码不等于文件损坏。
- 不把密码、SN、客户信息写入公共日志或提交信息。

### 5.2 构建/检查

```bat
py -3.9 -m py_compile run_test.py TestRunner.py fct_init.py
py -3.9 build_pkg.py --src C:\蓬莱测试平台 --out dist\kunlun_linux.zip
```

- 当前没有统一 lint 配置；以 `py_compile`、环境检查、FCT/KK 实跑为准。
- pyc 包必须用 Python 3.9 打包和运行。
- 打包会排除 `.venv/`、`.git/`、`.idea/`、`__pycache__/`、`dist/`、`logs/`、`runs/`、`.pytest_cache/`，以及文件 `build_pkg.py`、`replay_*.log`。
  - ⚠ **未排除**：`data/`（真实 SN 绑定与物料记录）、`config/env/`（含凭据）、`tools_rpms/`（rpm 与 `fct-env.tar.gz`）。外发前需人工确认。

---

## 6. 当前工作与上一轮结论

### 6.1 当前正在进行

- MOC1.5 FPGA i2c 动态识别已完成并验证：
  - 加载 `i2c-dev/i2c_i801/i2c_ismt`；
  - 优先 `iSMT`；
  - 兼容 `7ffe133000`；
  - 当前 DUT 识别为 `i2c-1 / 7ffe153000`。
- `FPGA_IMAGE_CHECK` 已改为打印实际值、不比对版本；单项 PASS。
- MOC1.5 手册 v1.1 已同步 i2c 识别和“只打印实际值”的语义。
- 当前 MOC1.5 testplan 为 19 项启用；2/7/11/18/19 已从 testplan 移除；尚未按新 testplan 重跑整轮。
- 当前未提交 git；`MOC1.5_FCT维修操作手册_v1.1.docx` 与 `MOC2.0_FCT维修操作手册_v1.1.docx` 均已生成，原 v1.0 保留。

### 6.2 上一轮结论

- FPGA i2c 的环境报错已解决：不是模块缺失，也不是 MOC 卡缺失，而是旧硬编码 `7ffe133000` 与当前 `iSMT 7ffe153000` 不匹配。
- `FPGA_IMAGE_CHECK` 不再用固定版本值卡测试；实际读数为：
  - raw `0x01 0x0A=3e`、`0x01 0x08=02`；
  - I2C `0x11–0x14=0x00`；
  - `i2cset 0x1/0x2` 写失败仅告警。
- 最近完整 FCT（24 项口径）为 18 PASS / 3 SKIP / 3 FAIL；当前 19 项 testplan 尚未重新验证。
- 当前仍需负责人决定：是否保留 2/7/11/18/19 禁用、是否继续处理 17/20、是否重启用 18/19。
- MOC2.0 的 7-1 中止问题、KK 报告顺序、formal 扫码枪产线验证仍待处理。
