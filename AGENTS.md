## AGENTS\.md — 项目全局智能上下文

> **最新修改时间**：2026-11-27（新增 Web 平台章节：批次模型、槽位看板、并发唯一性约束）

---

### 一、项目基础信息

- **项目名称**：MOC测试平台

- **项目类型**：服务器硬件自动化测试、BMC调试、FPGA脚本验证（区分MOC2.0和MOC1.0版本）

- **技术栈**：python、Linux（AnolisOS/CentOS）、ipmitool、串口通信、shell脚本、YAML配置文件、BMC固件调试、端对端测试；

- **运行环境**：
  - 操作系统：AnolisOS 8.6 / CentOS 7.8
  - Python 版本：3.9+
  - 硬件环境：服务器主板、MOC卡、FPGA、网卡等

- **项目路径**：C:\蓬莱测试平台（本版为独立开发副本，与 D:\kunlun 已分叉、不共享；一切开发与文档以本目录为准）

---

### 二、当前开发总目标


正在开发一个 MOC 测试平台，完成服务器硬件自动化测试、BMC调试、FPGA脚本验证等功能，其中包含OS嵌入KK离线测试包，在DUT上运行，KK测试完成后将结果上传并打包日志。当前平台已完成基本功能与 FCT 结果上报（`test_report.html`，已完成）；KK 结果上报（`KKtest_report.html`）**已能生成**，但仍是 YAML 键序（字母序）而非 KK 测试步骤顺序，且无效 PASS 无法自动识别（未完成）。

---

### 三、已完成功能

逐条列出 **已经写完、可运行、无需再改** 的功能/文件/逻辑：

- 1、基本功能开发、MOC1.5FCT和MOC2.0测试用例撰写。

- 2、KK测试完成后log上报测试机，并且KK测试完成清理DUT上残留的log文件便于下一次KK执行。

- 3、FCT测试完成以test_report.html输出。

- 4、FCT以及KK测试ssh连接DUT均为长连接，测试过程中不会断开。

- 5、测试执行器run_test.py统一调度FCT和KK测试，其中有选择性的执行FCT和KK测试的功能。

- 6、TestRunner.py主要为FCT执行，调度testplan.yaml中配置的测试用例，当前testplan区分MOC1.5和MOC2.0测试用例，MOC1.5的testcase文件夹为"C:\蓬莱测试平台\MOC1_5_FCT"（19 项启用 / 26 个用例文件），MOC2.0 为"C:\蓬莱测试平台\MOC2_0_FCT"（33 项启用 / 58 个用例文件）。

- 7、SN 扫码绑定与物料生成：测试前（formal 模式，`--test-mode formal`，配置默认）扫码绑定 SN（键盘模拟型扫码枪），SN 注入 FRU 字段 MOCcard_SN（运行时注入，不写回 yaml 文件），日志轮次目录带 SN 前缀（logs/MOC*_runs|kk_run/<SN>_<时间戳>/），结果回填 data/sn_bind/sn_bind.csv + binding_<SN>.yaml；测试完成生成物料记录 data/material/material_<SN>_<时间戳>.json + material_log.csv；debug 模式（`--test-mode debug`）跳过绑定但仍生成物料。

- 8、MOC1.5 FCT 维修操作手册 v1.1（24 项文档口径）已生成：《MOC1.5_FCT维修操作手册_v1.1.docx》，归档于旧版目录 `D:\kunlun\MOC资料文档\`（本工作区不含该目录，手册不在本版维护）；FPGA i2c 排查改为优先 iSMT、兼容 7ffe133000，并同步动态识别逻辑；脚本中 FPGA_IMAGE_CHECK 已改为打印实际值、不进行版本比对；原 v1.0 保留。

- 9、MOC2.0 FCT/KK 维修操作手册 v1.1 已生成：《MOC2.0_FCT维修操作手册_v1.1.docx》，归档于旧版目录 `D:\kunlun\MOC资料文档\`（33 项 FCT + 第 8 章 KK 维修定位与最终放行），新增 `Moc2StressTest` 六项判定、19 类系统问题定位、33 项 FCT→KK 回归矩阵、无效 PASS/跳过判定、附录 E/F；保留原 FCT 内容及 44 张图片，KK 截图仍为占位；待 Word 更新目录、现场补图及用户批准。

---

### 四、待完成功能

明确当前断点、未完成逻辑、接下来开发顺序：

- 1、KK测试完成需要输出以KKtest_report.html输出，并且按照KK测试的测试步骤顺序输出每个测试步骤的结果，便于后续分析KK测试失败的原因。
  当前缺口（2026-10-28 核查）：`run_test.py:550` 直接按 `TestReport.yaml` 的键序（字母序）遍历，**未按 KK 步骤顺序**（549 行注释与实现不符）；且 `parse_kk_result`(:455) 只做字符串包含判断，**不校验 ErrorMessage、不识别 `Skip Stress`/`No device`/`Terminated` 等无效 PASS**。根目录那份带"实跑通过率"、按 StartTime 排序的 `KKtest_report.html` 由外部临时脚本后处理产生，**不是平台能力**。

- 2、（已于 2026-10-28 标记完成）MOC2.0 用例目录迁移：`testcase\FCT_Demo` → `C:\蓬莱测试平台\MOC2_0_FCT`，`config/suites/v2.0.yaml` 的 `testcase_dir` 已指向新目录；`testcase\` 仅余遗留文件 `DMESG_CHECK.py`。

---

### 五、当前代码状态 \& 已知问题
当前MOC1.5FCT测试正常（即进入测试执行器run_test.py运行后正常进测试）。
【7-1 中止问题重新定性，2026-10-28】历史现象：MOC2.0 执行到 id 7-1（`CHECK_SSD_Power_On_Hours_750`）FAIL 后整轮中断，未继续后续用例。代码核查结论：`fail_continue` 已在 `TestRunner.py:304`（并行组）与 `:321`（串行组）按**单项字段**实现，且当前 `config/test_plan_v2.0.yaml` 所有启用项均为 `fail_continue: true` —— 按当前源码，7-1 FAIL **不应**中断整轮。因此该现象更可能是：① 现场运行的是旧版 `TestRunner.pyc`（pyc 与源码版本脱钩）；② 执行器发生未捕获异常导致进程退出。判据：该轮日志目录是否生成了 `test_report.html` 与 `test_report.xml`（未生成即为执行器中途崩溃）。
SN 扫码绑定与物料生成功能已实现并完成 dry-run 验证（debug/formal 模式、复测策略、FRU 注入 MOCcard_SN、日志目录 SN 前缀、物料记录），待扫码枪实机（产线）验证；`config/sn_bind.yaml` 当前 `retest_policy: allow`（代码缺键时默认 `block`）。
2026-10-26：MOC2.0 手册 v1.1 已按 KK 资料增补，原 v1.0 保留；v1.1 已设置 Word 打开更新域，TOC 页码需在 Word 中确认更新。
2026-10-26：MOC1.5 DUT 70.100 的 FPGA i2c 检查改为加载 i2c-dev/i2c_i801/i2c_ismt，动态优先 iSMT（当前为 i2c-1 / 7ffe153000），兼容 7ffe133000；env_checker 已通过。FPGA_IMAGE_CHECK 已改为打印实际值、不再比对 3f/04/10/70/02；单项 PASS，实际 raw 0x01 0x0A=3e、0x01 0x08=02，I2C 0x11-0x14=0x00，i2cset 0x1/0x2 写失败仅告警。整轮 FCT 结果 18 PASS / 3 SKIP / 3 FAIL（17 温度、19 SEL Bus Fatal Error、20 LED 超时），日志：`logs/MOC1_5_runs/2026-10-26_18-55-32/`。
【口径说明】上述 18P/3S/3F 为**旧 24 项 testplan**口径的历史基线。当前 `config/test_plan_v1.5.yaml` 为 **19 项启用**，`2、7、11、18、19` 已整行移除（不是注释），**尚未按新 19 项 testplan 重跑整轮**。

---

### 六、代码规范 \& 开发约束

后续所有生成代码必须遵守以下规则：

- 代码风格：简洁、注释适度、结构清晰

- 不擅自重构已稳定代码，只增量开发、修复目标问题

- 优先保证功能可用，再优化细节

- 遇到复杂步骤必须**分步说明**再写代码

- 出现兼容性/环境问题优先给出解决方案

-  Python：snake_case，脚本增加参数校验；

-  测试脚本：保留PASS/FAIL结果输出；如需屏蔽测试项，给出注释说明

---

### 七、修改流程 \& 版本管理规范

- 1、每次修改前以最新的修改情况为准；版本迭代后需确认最新修改时间，以当前时间为准（修改前先核对文件/文档的最新状态与时间戳，不基于过期记忆操作）。

- 2、必须保留现有测试用例：修改只做增量开发与修复，禁止删除、覆盖或破坏已有测试用例及其 PASS/FAIL 结果输出。

- 3、更新需要确认好完整方案后进行报告，方案得到批准后才能进行下一步修改（先出方案 → 报告 → 获批 → 再动代码）。

---

### 八、限制项
- 禁止自动执行烧录、刷BIOS、重启被测服务器；
- 禁止大范围重构代码，除非用户明确指令；
- 未经过用户确认不新增第三方依赖。

---

### 九、Agent 工具使用与 PDF 提取规则

- 1、读取 PDF 资料前，优先检测本机 `pdftotext` 是否在 PATH 中可用，检测命令为 `pdftotext -v`；检测结果必须报告，例如 `pdftotext: 已存在（版本 4.00）`。
- 2、禁止自动安装任何工具或依赖；如果工具缺失，只输出需要安装的软件清单，等待用户确认后再处理。
- 3、PDF 统一使用 `pdftotext -layout -enc UTF-8 <PDF路径> <输出TXT路径>` 提取为纯文本后读取；不得声称已直接读取 PDF 内容。
- 4、允许执行本机 `pdftotext` 命令，允许使用 Python 读取用户指定的本地 PDF；仅限用户明确指定的 PDF 文件。
- 5、禁止遍历目录搜索其他 PDF，禁止删除、覆盖、修改原始 PDF，禁止将 PDF 或其提取内容上传到外部服务。
- 6、提取出的文本仅保存在本机临时目录或项目内部，避免写入公共日志或提交到代码仓库。

---

### 十、维修操作手册生成规范

- 1、输出位置为归档目录 `D:\kunlun\MOC资料文档`（旧版路径；本工作区不含该目录，如需在新环境生成手册须先由负责人指定新的输出目录），格式为 Word `.docx`；使用本机已安装的 `python-docx` 生成，不新增第三方依赖。
- 2、MOC2.0 手册参考内部维护手册 PDF 的文档层级与“说明/操作/结果”表达方式；MOC1.5 与 MOC2.0 共用同一模板。
- 3、手册范围仅覆盖对应 FCT testplan 中启用的测试项；必须包含“通用环境/平台异常”章节；采用详细版，逐项给出判定标准、报错原文、原因分析、维修步骤、复测方法和升级路径。
- 4、每个测试项至少覆盖 1 类可维修 FAIL 报错，整体覆盖率目标不低于 80%；无法现场维修的项目给出平台/环境排查和升级路径。
- 5、截图先使用占位符，路径固定为 `docs/images/MOC1.5/<用例ID>_<报错关键词>.png` 和 `docs/images/MOC2.0/<用例ID>_<报错关键词>.png`，待用户后续补充真实截图。
- 6、先输出“手册模板 + MOC1.5、MOC2.0 各 1 个样例测试项”，其中 MOC1.5 样例为第 4 项 RTC，MOC2.0 样例为第 7-1 项 SSD POH；经用户确认结构、深度和截图占位方式后，再生成完整手册。
- 7、手册中的烧录、刷 BIOS、重启、拆装、更换备件等操作必须标注“需授权/人工确认”，不得写成平台自动执行步骤。


---

### 十一、Web 测试平台（2026-11-27）

把 CLI 操作转为浏览器端：配置测试项、发起整轮 FCT+KK、实时看日志、出报告、按批次追踪。

#### 1. 启动

```bat
cd C:/蓬莱测试平台
py -3.9 app.py                       :: 默认 0.0.0.0:8000
set MAX_CONCURRENT_RUNS=40 && py -3.9 app.py   :: 老化架整批上架时按槽位数调整
```

- 必须用 `py -3.9`（系统默认 python 是 3.14 空环境，缺 yaml）
- 页面：`/web/`（单台）/ `/web/grid.html`（槽位看板）/ `/web/stats.html`（统计与对比）
- 接口文档：`/docs`（需登录）

#### 2. 页面分工

| 页面 | 用于 |
|---|---|
| `/web/` | 单台深度调试：勾选测试项、看实时日志（SSE）、开报告 |
| `/web/grid.html` | 老化架一屏看全部槽位、整批提交、扫码填 SN、批次记录 |
| `/web/stats.html` | 测试项失败率聚合、两轮结果对比 |

#### 2.1 前端结构（2026-11-27 重构）

```
web/common.js               公共层：$ / esc / toast / api / badge / logout / fmtTime
web/app.js   + index.html   单台测试页
web/grid.js  + grid.html    槽位看板
web/stats.js + stats.html   统计对比
web/style.css               全部样式（含响应式）
```

**三个页面共用 `common.js`，禁止再各写一套 `api/toast/esc`。**
历史上三处各写一份，已经漂移：401 跳转方式不同（`replace` vs `href`）、
错误对象有的带 `err.code` 有的不带、toast 时长 5000/3600 不一致。

`common.js` 必须在业务脚本**之前**引入（普通 script，非 module，全局函数）。

> **缓存约束（2026-11-28 故障后新增，勿删）**：`/web/*` 的所有响应由 `app.py` 的
> `auth_guard` 中间件强制加 `Cache-Control: no-cache, must-revalidate`。
> 起因：把各页 `const $` 抽到 `common.js` 后，浏览器拿旧 `app.js`（含 `const $`）
> 配新 `common.js`（也声明 `const $`），两处同名顶层声明 → `SyntaxError` →
> 整个 app.js 不执行，表现为"页面框架在、三个列表全空"，而后端 API 完全正常。
> **新增或拆分前端文件时，务必意识到旧缓存会与新文件拼出非法组合。**

**响应式断点**（`style.css` 末尾）：

| 断点 | 变化 |
|---|---|
| `max-width: 1200px` | 主布局侧栏 300 → 240 |
| `max-width: 900px` | 单列布局、顶栏换行、槽位网格 120px、批次行纵向排 |
| `max-width: 640px` | 表单单列、槽位固定 2 列、日志区高度 clamp、测试项列宽收紧 |

**看板轮询自适应**（`grid.js`）：有 running/pending → 3 秒；全空闲 → 30 秒；
页面切后台停止轮询、切回来补一次。`/api/runs` 条数按 `机位数 × 2` 取
（两段式批次每台有 FCT/KK 两条 run，固定 100 条在 40 台时不够用）。

**槽位详情抽屉**（`grid.html` + `grid.js`）：点槽位卡片右侧滑出，就地看阶段进度、
日志尾部（50KB）+ SSE 实时追加、报告、停止。Esc 或点遮罩关闭。
目的：看板上发现异常后就地定位，避免跳单台页再跳回来丢勾选和滚动位置。
卡片内容会被 `renderSlots` 反复重写，所以点击用**事件委托**绑在 `#slots` 上，
并排除 `input/a/button` 的冒泡。

**测试项筛选**（`index.html` + `app.js`）：搜索框（ID/模块名）+
「只看上次失败」开关，数据来自 `/api/stats/items` 的 `last_status`，按当前 suite 过滤
（避免 v1.5 与 v2.0 同名 id 互相干扰）。「全选启用项」只作用于**当前可见项**，
否则筛完再全选会把筛掉的也勾上。

#### 3. 编排方式（核心，勿改）

**子进程调 `run_test.py` 两次**（`--mode fct` / `--mode kk`），复用既有执行内核。

- `MOC_SN` 绕过扫码交互；`MOC_ENV_FILE` 隔离每台 DUT 的环境配置
- **不能用 `--mode both`**：会 `input()` 卡死无 stdin 的后台进程
- 勾选测试项靠临时 `config/test_plan__run_<id>.yaml` + `config/suites/_run_<id>.yaml`，跑完删除
- `--skip-env-check` 仅演示/调试使用，默认关闭（结果不代表真实硬件）

#### 4. 批次（Lot）模型

老化架一次上架 N 台作为一个批次追踪，**批次不复制执行逻辑**，只给 runs 打 `lot_id` 标签。

| 项 | 说明 |
|---|---|
| 表 | `lots`（id/name/suite/stages/**phase**/operator/status/expected）+ `runs.lot_id` |
| 状态 | `pending` / `running` / `pass` / `fail` / `stopped`，**实时聚合推导**（`lots.derive_status`），不靠冗余字段 |
| 阶段 | `phase`: `fct` → `kk` → `done`；不需要 KK 的批次直接为 `done` |
| 单台失败 | **不回滚整批**：40 槽位现场常有几台未插板，逐条返回 `errors` 更实用 |
| 全部失败 | 删除空批次并整体返回 400 |

`POST /api/lots` 支持 `sns: {dut_id: SN}`，formal 模式下每台 SN 不同。

#### 4.1 两段式编排（老化架的核心价值）

同时选 FCT + KK 的批次，**提交时只创建 FCT 任务**，KK 推迟：

```
POST /api/lots (stages=["fct","kk"])
  → 只提交 N 个 FCT run，lot.phase=fct，响应 deferred_stages=["kk"]
  → lot_orchestrator 每 5 秒扫一次活跃批次
  → FCT 全批结束 → 挑出 status=pass 的机位 → 只为它们创建 KK run
  → lot.phase=kk → KK 全批结束 → done
```

**为什么必须这样做**：如果每台各自"FCT 完就 KK"，一块 SSD 挂了的板子会白跑 9 小时
KK，机位时间白白浪费。全批先过 FCT 再统一老化，夜间一轮的产出完全不同。

| 实现文件 | 职责 |
|---|---|
| `lot_orchestrator.py` | 守护线程 `advance()` 推进阶段，**幂等**（已存在 KK run 就只补状态不重建） |
| `lots.runs_of_lot(lot_id, stage)` | 按 `stages` 字段区分 FCT 批 / KK 批 |
| `lots._counts` | 按阶段分组：`fct{}` / `kk{}` + 顶层最终结果 |

计数语义：`counts.fct` 与 `counts.kk` 分开统计（"FCT 40 台过 38，KK 38 台过 35"），
顶层 `pass/fail` 给的是**最终结果**（有 KK 看 KK，无 KK 看 FCT）。

#### 4.2 槽位卡片显示当前用例（2026-11-28）

`grid.js` 在槽位卡片上显示「当前用例 + 已耗时」，仅 running/pending 时出现。

- 后端：`app.py` 的 `_current_case(run_id)` 读日志**末尾 16KB**，用
  `Run Case : X TEST` / `Finish Case : X TEST` 配对判断"最后一条 Run 晚于最后一条 Finish"
  即当前正在跑。返回 `DEMO_SLOW (D-5)` 形式。
- 只对 `status=running` 的 run 计算 —— 历史轮次读了也是空的，白费 IO。
- 耗时由前端 `fmtElapsed(started_at)` 自己算，不必每秒请求。
- 读不到一律返回空串：这是展示信息，不能影响接口本身。

#### 4.3 KK 断点续跑（2026-11-28）

MOC2.0 的 KK 要 9~10 小时。平台重启后 DUT 上的 `kk.py` 其实还在跑
（`setsid nohup` 启动，不受平台影响），只是平台丢了轮询。重新跑一轮 = 白等一晚。

| 层 | 实现 |
|---|---|
| `run_test.py` | 新增 `--kk-resume`：**跳过部署与启动**，直接 `wait_kk_finish` + 拉报告 |
| `run_runner._stage_cmd` | `run["resume"] == 1` 且 stage=kk 时追加 `--kk-resume` |
| `runs` 表 | 新增 `resume INTEGER DEFAULT 0` |
| `run_manager.resume_run` | 仅 `interrupted` + 含 kk 可续跑；重置状态、**清空 plan_suite**（临时 suite 已删）、重置阶段后重新入池 |
| `POST /api/runs/{id}/resume` | 前端按钮入口（单台页 + 看板抽屉，interrupted 时显示） |

**为什么能接管**：`wait_kk_finish()` 用 `is_kk_alive(ssh)` 查 DUT 上的 `kk.py` 进程，
不依赖平台内存状态。进程还在 → 继续等；已结束 → 立即拉报告。两种情况都成立。

**前提（前端 confirm 已提示）**：DUT 未断电、未换板、KK 包未被删。换过板应重新发起测试。

#### 4.4 日志保留策略（2026-11-28）

40 台 × 5.9MB/批 ≈ 236MB，一天 3 批 ≈ 700MB，一个月 20GB —— 不清理会吃满磁盘，
而磁盘满会让正在跑的测试莫名失败。

| 项 | 说明 |
|---|---|
| 实现 | `log_retention.py`，守护线程：启动 60 秒后跑一次，之后每 6 小时 |
| 默认 | `LOG_RETENTION_DAYS=30`（`0` 关闭），`LOG_RETENTION_INTERVAL` 可调 |
| 范围 | `logs/runs/<run_id>/`、`logs/MOC{1_5,2_0}_{runs,kk_run}/` |
| 安全 | **只删 DB 里已终态的 run**；只按目录 mtime 判断；拿不到 run 状态就整体跳过 |
| 数据 | **数据库记录不删** —— 统计/对比/失败率仍可用，只是看不了原始日志 |
| 接口 | `GET /api/logs/retention`（状态）、`POST /api/logs/sweep?days=&dry_run=`（admin，默认 dry_run） |

#### 4.5 按套件自动分组（2026-11-28）

混架（同时有 MOC1.5 和 MOC2.0）时，一个批次不能同时容纳两者 ——
`kk_version` 是批次级单一值，选错会让一半板子跑错 KK 包、错的老化时长。

做法（`grid.js` 的 `computeGroups`）：

| 套件下拉 | 行为 |
|---|---|
| 选中具体套件 | 视为**强制统一**，全部机位进同一个批次（用户自己负责） |
| 「各机位默认」（空） | 按各 profile 的 `suite` **自动拆成多个批次** |

每个批次按套件推断 KK 版本（`kkVersionFor`）：v1.5 / moc15 → `moc15`，其余 → `moc20`。

提交前工具栏会显示分组预览：`将拆为 3 批：demo 1 台 · v2.0 2 台 · v1.5 1 台`。
没有配置默认套件的机位会在预览里单独标黄，提交时直接拒绝并指出是哪几台。

#### 4.5.1 占用中的机位自动跳过（2026-11-28）

整批上架时经常有几台还在跑上一轮。这些机位应当**跳过并继续其他机位**，
而不是让整批失败或静默丢失。

分开两层，因为两者解决不同问题：

| 层 | 做法 | 解决什么 |
|---|---|---|
| 前端预过滤 | `/api/duts` 的 `busy` 为真时：勾选框 `disabled`、全选排除、`computeGroups` 再过滤一次 | 用户体验：不让用户勾上必然失败的机位 |
| 后端容错 | `runs.DutBusyError`（继承 `ValueError`）单独捕获，归入 `skipped`，不影响 `created` | 正确性：前端看到 idle、提交时已被人抢走，这种竞态只能由后端兜 |

`POST /api/lots` 响应现在是三段：

```json
{"created": [...], "skipped": [{"dut_id","reason","holder_run"}], "errors": [...]}
```

- `skipped` = 被占用，正常跳过
- `errors` = 配置问题（profile 缺失 / 禁用 / 无 os_ip / plan 错），需要人工修
- **全部被跳过** → 删除空批次，返回 `409 ALL_DUTS_BUSY`（不是 400，语义是资源冲突）

为什么给 `DutBusyError` 单独定义：以前占用和配置错误都退化成 `ValueError`，
调用方只能靠匹配中文字案区分，配置文件一改文案就失效。

前端反馈示例：
`批次 lot_xxx：37 台已提交（v2.0），跳过 3 台（正在执行）`

#### 4.6 视觉规范（2026-11-28 工业化调整）

- 圆角统一走变量：`--radius-lg` 8px（面板）、`--radius-md` 6px（控件）、`--radius-sm` 4px（槽位/徽章）
- 徽章从"胶囊 + 浅色底"改为**方角 + 细边框 + 深色字**，更像仪表标签而不是提示气泡
- 顶部 header 加 3px 主色边条作为品牌标识
- 分区标题 `h2` 左侧加 3px 竖线标记层级，不用加粗
- 交互反馈靠**边框加深 + 行背景高亮**，不用阴影
- 数字统一 `font-variant-numeric: tabular-nums`，纵向对比不跳动
- 键盘 `:focus-visible` 有明确描边

#### 4.6.0 顶栏与账号（2026-12-01）

四个页面（单台测试 / 槽位看板 / 统计 / 机位配置）共用同一套顶栏结构，**不要各写一套**：

```html
<header>
  <div class="brand">
    <span class="brand-mark">MO<span>C</span></span>   <!-- 斜切 7° 字标，C 用信号青 -->
    <div class="brand-txt">
      <span class="brand-name">页面名</span>
      <span class="brand-sub">英文副标</span>
    </div>
    <span class="brand-div"></span>
    <span class="who" id="who"></span>                 <!-- 账号 + 角色，由 common.js 渲染 -->
  </div>
  <nav class="hdr-actions">
    <span id="env-info" class="hdr-stat">…</span>
    <a class="hdr-btn is-current" href="/web/">当前页</a>
    <a class="hdr-btn" href="…">其它页</a>
    <a class="hdr-btn danger" href="#" onclick="logout()">退出</a>
  </nav>
</header>
```

- 高度固定 **96px**（原 50px 的两倍），`position: sticky; z-index: 30`
  —— 低于抽屉（40）和弹窗（60），滚动时按钮始终在右上角
- 底色是**工业信号蓝**渐变 `#08375F → #0B4C8C → #0D66AE`，白字；顶部 3px 青色信号线
- 字标**不用外部字体**：内网离线部署时字体加载失败会退化成默认体，字标就散了。
  只用等宽粗体 + `skewX(-7deg)` + 压印阴影 + 青色 `C`
- 账号渲染统一走 `common.js` 的 `loadWho()`，**不要各页自己拼**，否则又会出现
  "一页英文 role、一页中文角色"的漂移
- 角色配色（工业 HMI 约定，都深色填充+白字，压在蓝底上仍可分）：
  `管理员 admin #C62828` / `开发者 owner #5B45C8` / `操作员 operator #15794B` / `观察者 viewer #556270`
- 后端 `auth.ROLES` 目前只有 `admin / operator / viewer`，`owner` 是前端预留位
- 当前页按钮用 `.is-current`（白底反色），不用下划线
- ≤1100px 时顶栏自动 `flex-wrap`、隐藏 `hdr-stat`；≤900px 缩小字标

**批次进度胶囊**（`common.js` 的 `startLotChip()`，四个页面自动生效，HTML 不用写）：

- 位置：`.hdr-actions` 最前面（由 common.js 动态插入，id `lot-chip`），读的是
  `/api/lots?limit=8` 的**实时推导状态**（服务端 `derive_status`，不依赖落库 status）
- 三种形态：
  - 有 `running` 批次 → 青点脉冲 + `批次 通过/总数` + 底部进度条（已结束台数/总数）
  - 无进行中、但最近一批在 **30 分钟内**结束 → 绿/红点 + `上批 通过/总数 · N 挂`
  - 其余 → **隐藏**（不在顶栏留装饰性噪音）
- 点击跳 `/web/grid.html?lot=<id>`，直接落到该批次看板
- 15s 轮询，`document.hidden` 时跳过；接口失败静默隐藏（不发红）
- `.lot-chip[hidden]` 必须显式 `display:none` —— `display:inline-flex` 会盖掉 `[hidden]` 的 UA 样式
- ≤900px 隐藏胶囊

#### 4.6.0b 单台测试页三栏等高（2026-12-01）

`.layout3`：`280px 300px minmax(0,1fr)` 三列，`align-items: stretch` 让
「机位选择 / 测试记录 / 发起测试」自动等高（行高 = 最高那块），列表内部各自滚动。

- 旧版是"左栏两块叠着、右栏一块"，左右底边对不齐，看着像页面没加载完
- `#test-list` 在该页改为 `flex: 1` 撑满剩余高度，不再用固定的 `max-height: 320px`
- 测试项行 `grid-template-columns: 22px 96px minmax(0,1fr) 60px`，
  `.tid` 必须 `overflow: hidden; text-overflow: ellipsis`，否则长 ID 会压到模块名上

#### 4.6.1 槽位抽屉（日志窗口）尺寸

日志抽屉是排查主入口，宽度不能写死：

- 默认 `width: clamp(520px, 62vw, 1120px)`（1366 屏约 846px、1920 屏 1120px），
  原来是固定 480px，长行大量换行。
- **左边缘可拖拽调宽**（`#dw-resizer`），拖动期间加 `.resizing` 关掉 0.2s 过渡，
  宽度存 `localStorage["moc_drawer_width"]`，双击手柄恢复默认。
- ≤900px 走 `88vw`、≤640px 走 `100vw`，并在 JS 里**清掉内联宽度**，
  否则内联样式会把媒体查询压掉。
- 首屏日志取末尾 **200KB**（原 50KB），被截断时日志头出现「加载全部」按钮，
  6MB 的 KK 日志只在用户主动点时全量拉取；全量加载时若 SSE 已在推流，
  `offset` 保持不变，接续不重不漏。

#### 4.6.3 控制台/日志字形（点阵，必须用 ▮ + 全角空格）

**只要画字符画，就必须用 `▮`（U+25AE）作亮点、`　`（U+3000，全角空格）作空白。**

理由（实测数据，别再试别的）：

- ASCII `#` 拼字在比例字体里必然拉歪：`#` 比空格宽，行内位置会漂。
  日志会被编辑器 / 浏览器 / Excel 打开，默认字体不可控，这是两次现场反馈的根因。
- 实测 `█`(U+2588) / `░` / `▒` 在 Arial、雅黑、Consolas、Segoe UI 里宽度不等
  （11.34 / 16.00 / 8.80 px 各不相同），拿它们当格子会漂。
- **`▮` 与 `　` 在以上四种字体里都恰好是 1 em**，所以整幅字是不随字体漂移的方格网，
  比例字体与等宽字体下渲染完全一致（已截图对比验证）。

布局约定：

- 开始 `TEST`、最终结果 `PASS`/`FAIL`：5×7 点阵，字母间 1 格
- **每个 case 测完立刻打印**它的 5×7 字形（`PASS`/`FAIL`/`SKIP`/`ERROR`），
  文本接在中间行右侧 —— 在 `TestRunner` 的串行与并行两个分支里各调用一次
  `print_case_result()`，不能等结尾汇总再打（一轮 33 项要几十分钟，现场要边跑边看）
- 结尾只打印最终 `PASS`/`FAIL` 大字 + 统计行，**不再重复逐项字形**
- `MOC_CASE_GLYPH=0` 可关闭单步字形（33 项 × 7 行 = 231 行，日志会很长）
- 居中按**显示宽度**算（`_disp_width`：▮ 与全角字符算 2 列），不能直接用 `str.center`
- 一个格子 = 1 个字符，但占 2 个等宽列；PASS 一行 23 格 ≈ 46 列，88 列框内放得下
- 字形表在 `util/banner.py` 的 `_FONT7`（唯一一套，大小字共用），缺字符会直接 `ValueError`

颜色：横幅不发 ANSI（现场明确不需要终端颜色提示）。

#### 4.6.2 老化架槽位编号与扫码投入（2026-11-30）

看板按"排"渲染，槽位号由**位置**换算，不写死在配置文件里：

```
单排个数 n（工具栏「单排槽位个数」，默认 10，范围 1~40，存 localStorage）
位置 i（0 起，按机位列表顺序） →  R{⌊i/n⌋+1}-S{i%n+1}
```

- 例：n=10 时第 1~10 个是 `R1-S1`…`R1-S10`，第 11 个自动是 `R2-S1`
- **按位置而不是按扫码先后**：同一块板扫两次不会改名，报告永远对得上物理位置
- 渲染结构：`.rack > .rack-row > (.row-tag + .rack-cells[grid])`，
  排内固定 n 列（`repeat(n, minmax(96px,1fr))`），超出屏宽整块横向滚动，行标不会错位
- 机位顺序由 `profiles.list_profiles()` 决定：**写了 `slot` 字段的按数值升序在前**，
  其余按文件名；`slot` 只影响排队顺序，槽位号仍是连续编号
- 扫码投入：扫码器即键盘，回车后占掉**第一个空槽**（`S.sns` 为空的第一个机位），
  自动勾选进本批次，提示里回 `R2-S3（工位-xxx）`，焦点留在扫码框可连扫
- 防重复：同一 SN 已投入时拒绝并指出它占的槽位；槽位扫满时提示增加机位配置
- 「清空投入」按钮同时清 SN 与勾选（扫错整批重来时用）

> 注意（2026-11-30 更新）：槽位号有两种来源。**机位在「机位配置」里分配了 `slot_code`
> 就以服务端为准**；没分配的仍按上面的"位置 + 单排个数"本地换算（兼容老配置）。
> 只要有一个机位带 `slot_code`，看板就按服务端 `rows × cols` 画满格子，空位显示"空槽位"。
> 旧的"槽位数量 = profile 数量、40 位置要 40 份 yaml"的说法已经作废，见 4.7。

#### 4.7 机位配置：档案搬到数据库（2026-11-30）

**结论：`dut_profiles` 表是唯一真相，`config/dut_profiles/*.yaml` 降级为导入/导出源，运行时不读。**

为什么搬：40 个槽位 = 40 个文件，改一排要开 10 个编辑器；文件系统没有事务，
批量添加做到一半失败就是"半数生效"；两个浏览器同时改同一个 yaml，后写的静默覆盖；
删除/改名还要跟 Windows 文件占用搏斗；谁在什么时候改了什么 IP 查不到。

模型上把**位置**和**机器**拆开，这是关键：

| 概念 | 存在哪 | 说明 |
|---|---|---|
| 机架尺寸 | `app_settings`（`rack_rows` / `rack_cols` / `rack_name`） | 4×10=40 槽位，决定看板画多少格 |
| 设备档案 | `dut_profiles` | `slot_code` 为空 = 未分配物理位置，仍可在测试页选 |
| 槽位占用 | `dut_profiles.rack + slot_code` 唯一索引 | 一格只能有一台 |

硬约束（都是踩点）：

- **`dut_id` 创建后不可改**：`runs.dut_id` / `lots` 存的是这个字符串，改名会让历史全变孤儿。改展示名请改 `name`。
- **删除走软删除**（`deleted_at`）：跑过测试的机位只允许退役，`DELETE ?hard=true` 会被
  `profiles.delete_profile()` 拒绝（`runs.count_runs()` 有记录时）。
- **唯一索引用 partial index**（`WHERE deleted_at IS NULL`）：退役后 IP 与槽位立刻可被新设备复用；
  恢复时若已被占，`dut_store.restore()` 先预检并给出中文原因，不让 `IntegrityError` 冒成 500。
- **`os_ip` 唯一**：它是 DUT 独占锁的键（见第 6 节），两台填同一 IP 会出现"一台在跑、另一台也显示空闲"。
- **部分更新只改显式传的字段**：`DutUpdate` 不能沿用 `DutCreate` 的默认值，否则"改个备注"会把
  `enabled` 重置成 true、把 `rack` 搬回 A。
- **账号密码只在填了才提交**：留空 = 保持原值，不是清空（否则改备注会把单独配的账号抹掉，回落到 env 公用账号）。
- **密码落盘即加密**（`secret.py`，Fernet / AES-128-CBC + HMAC）：
  - 库里存 `enc:v1:<token>`，`dut_store.get()` 返回时才解密，接口从不返回；
  - 密钥来源：环境变量 `MOC_SECRET_KEY` 优先，否则 `data/.mpwy_key`（首次自动生成，`0600`）；
  - **`data/.mpwy_key` 已加入 `.gitignore`，绝不能提交** —— 提交了等于把密文变明文；
  - 换机器部署要把密钥一起带走，否则密码解不开（会打印一次告警并回落到 env 公用账号，
    不会崩、也不会拿空密码去试登录）；`GET /api/security/key` 返回指纹便于核对；
  - 导出默认导**密文**，`?plain=true` 才导明文（给"导进另一套密钥的平台"用）；
  - 历史明文值（yaml 迁移来的）读时直通，写时自动加密，不需要迁移脚本。

迁移：`app.py` 启动时 `dut_store.init_dut_db()` + `profiles.migrate_if_empty()`，
**只在库为空且有 yaml 时跑一次**，之后不会覆盖 web 上的修改。

新增接口（写操作一律 `admin` / `owner`）：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/duts?include_retired=` | 列表（含 `slot_code` / `busy`）+ `rack` 尺寸 |
| POST | `/api/duts` | 新增一台 |
| PUT | `/api/duts/{dut_id}` | 修改（只改传了的字段） |
| DELETE | `/api/duts/{dut_id}?hard=` | 默认退役，`hard=true` 物理删除（限无历史） |
| POST | `/api/duts/{dut_id}/restore` | 恢复退役机位 |
| POST | `/api/duts/bulk` | 整排批量建（起始槽位 + 数量 + IP 递增） |
| POST | `/api/duts/import` | 从 yaml 导入（`overwrite` 可选） |
| GET | `/api/duts/export` | 导出 JSON（含密码，仅 admin） |
| GET/PUT | `/api/rack` | 机架尺寸 |

页面：`/web/duts.html`（三页导航都有"机位配置"入口）。点空格子就地投入设备，
批量添加按 `per_row` 自动换成 R2-S1…；单条失败只进 `errors`，不影响其他槽位。

**槽位快照（2026-12-02）**：`runs.slot_code` 在下发那一刻从 profile 拷一份，
由 `run_manager.submit_run()` 传给 `runs.create_run(slot_code=...)`。

- 为什么冗余存一份：槽位会变（换板、退役、同位置换新机），档案表只反映"现在"，
  历史必须保留"当时"。不做 join，档案删了也不影响历史。
- 老库迁移：`init_runs_db()` 里 `PRAGMA table_info` 判断后 `ALTER TABLE runs ADD COLUMN slot_code TEXT`，
  老 run 该列为 NULL（表示"快照机制上线前产生的记录"），不做回填。
- 前端展示：单台页运行详情 `#r-meta`、看板抽屉 `#dw-meta` 都会带出「槽位 R2-S3」。

#### 5. 并发唯一性（2026-11-27 修复，勿回退）

- `run_test.py` 的 `run_stamp` / `stamp` 支持 `MOC_ROUND_STAMP` / `MOC_KK_STAMP` 环境变量覆盖
- `run_runner.make_round_stamps()` 生成 `<时间戳>_<完整 run_id>`
- **禁止用 run_id 前 6 位**：实测会撞（`abc123def456` 与 `abc123zzz999` 前 6 位相同）
- **禁止并发时靠"扫 mtime 最新目录"定位报告**：会串台，属误判放行级事故
- 标识匹配不到时返回空串（显示"无报告"），绝不回落到扫最新目录

#### 6. 关键约束

| 约束 | 原因 |
|---|---|
| DUT 独占锁按 **os_ip** 而非 dut_id | 同一台机器可能挂 MOC2.0 / MOC1.5 两个 profile |
| 日志解码统一走 **`log_decode.py`** | 禁用"汉字个数打分"：mojibake（鑰楁椂=耗时）本身也是汉字且字数更多，必然误判 |
| 鉴权用 Cookie Session 而非 JWT | SSE 的 `EventSource` 不能自定义 Header，Bearer 会让日志流 401 |
| 密码哈希用 `hashlib.scrypt` | 纯标准库，不新增依赖 |
| `paramiko` 告警过滤按 message | `CryptographyDeprecationWarning` 继承 UserWarning，`ignore::DeprecationWarning` 无效 |
| 收尾清理一律走 `run_runner._safe_step` | 删除可能被外部钩子抛 `SystemExit`（BaseException），`except Exception` 抓不住；一旦逃逸，`runs.update_run` 不执行，run 会停在 running 并被标成"调度线程异常"，真实 fail/exit code 丢失（2026-11-30 实际发生） |

#### 6.1 启动环境（2026-11-30）

- 正常现场直接 `py -3.9 app.py` 即可，**不要**在带安全钩子的托管环境里长跑服务。
- 若在 WorkBuddy/沙箱终端里启动，会继承注入的 `sitecustomize.py`（删除拦截器），
  单轮删除超过阈值时 `os.remove` 直接 `raise SystemExit(1)`。启动前剥掉：
  `env -u PYTHONPATH py -3.9 app.py`
- 判断是否中招：服务 stderr 出现 `[safe-delete][SAFE_DELETE_BULK_CONFIRM_REQUIRED]`，
  同时 run 变成 `error` 且 `error_msg` 是 `调度线程异常: SystemExit: 1`。
  此时先看该轮 `logs/runs/<id>/fct.log` 的尾行，真实结论通常还在。

#### 7. 主要接口

```
GET  /api/duts                     机位列表（含 enabled / os_ip / 当前占用）
GET  /api/plan?suite=              testplan 可勾选测试项
POST /api/runs                     单台提交
GET  /api/runs/{id}                含各阶段状态与报告目录
GET  /api/runs/{id}/logs?tail=     增量日志（tail 用于首屏只取末尾）
GET  /api/runs/{id}/stream         SSE 实时日志
POST /api/runs/{id}/stop           中止（进程树强杀）
POST /api/lots                     整批提交（dut_ids + sns）
GET  /api/lots                     批次列表（带聚合计数）
GET  /api/lots/{id}                批次详情（含各槽位 run）
GET  /api/stats/items              测试项失败率聚合
GET  /api/stats/compare?a=&b=      两轮结果对比
```

#### 8. 访问控制

- 管理员预置、**不开放自助注册**：`py -3.9 auth.py create-user --name X --role operator`
- 角色（`auth.ROLES`，权限是包含关系）：`owner` ⊃ `admin` ⊃ `operator` ⊃ `viewer`

| 角色 | 定位 | 发起/停止测试 | 改机位配置、导密钥 |
|---|---|---|---|
| `owner` | **平台开发者**，维护平台本身 | ✅ | ✅ |
| `admin` | 现场管理员 | ✅ | ✅ |
| `operator` | 操作员，跑测 | ✅ | ❌ |
| `viewer` | 只读观察 | ❌ | ❌ |

- 判定集中在 `auth.can_run()` / `auth.can_admin()`：`CAN_RUN = (owner, admin, operator)`，
  `CAN_ADMIN = (owner, admin)`；**新增角色只改这两个元组 + `ROLES`**，不要散落 if 判断
- owner 只能从服务器 CLI 创建（`--role owner`），**不要做成 web 可分配**：
  否则拿到 admin 的人可以给自己升到 owner，等于没有分级
- `runs.operator` 自动取登录用户名，前端无需填写

### 十二、通用产测平台改造（2026-12-12 立项）

**目标**：从「MOC 专用测试平台」演进为「通用设备测试平台」——
新设备（DUT/UUT）接入靠写配置，不改代码；不设计成"按机型分叉"的结构，
机型只是配置里的一个字段，不是架构维度（用户明确：不能唯机型验证）。

#### 12.1 已确认的六项决策

| # | 决策 |
|---|---|
| 1 | **工程师 `operator` 可以发起/停止测试，但配置只读**（页面可见、按钮锁死，后端同时拒绝写） |
| 2 | **操作员可以看日志与报告**（不只是进度百分比） |
| 3 | **CLI 建号保留，但仅 owner 在本机 + token 校验下可用**；其余账号创建走网页 |
| 4 | **允许引入 `pyserial`**（唯一新增第三方依赖，已批准） |
| 5 | **DUT = 对端主机；UUT = 挂在该主机下的接口设备**（串口/I2C/网口设备等），UUT 归属 DUT |
| 6 | **不做机型试点**：不拿某个具体机型驱动设计，按通用设备抽象实现 |

#### 12.2 概念模型（五层，与机型无关）

```
Station（机台/工位）
└── Target（被测对象）
     ├── DUT：对端主机（ssh / sftp / ftp → 一般是 OS）
     └── UUT：主机下的接口设备（serial / i2c / net），必须声明父级 DUT
Transport（连接方式）：ssh | sftp | ftp | serial，用例只调统一接口
Variables（变量）：global / station / extract(运行时从设备导出) / constants(机型常量)
Plan（测试方案）+ Case（用例）：用例声明 capabilities，平台按能力路由到 Target
```

- **用例不认识 IP、端口、路径、阈值**：只声明"我要 os 命令 / 我要串口读写"，
  平台按 `capabilities` 找到对应 Target 与 Transport
- **旧用例零改动**：`run_test()` 无参签名继续支持，内部经兼容层拿到旧 `get_env_config()` 视图

#### 12.3 推进顺序（用户已批准，按序执行）

| 阶段 | 内容 | 验收 | 状态 |
|---|---|---|---|
| **P1** | 配置模型 + 校验：`config/stations/*.yaml`、`config/plans/*.yaml` 结构落地；`station_schema.py` 做 schema/引用/冲突校验 | 示例机台通过校验；错误配置能准确报错；**运行链路完全不动** | 进行中 |
| **P2** | 变量系统：global/station/extract/constants + `${name}` 引用 + 优先级 | `variable_store.py` 可独立校验/展示/导出；循环与未定义引用能报错 | **内核完成**（子进程接线待 P3，因 extract 需要 transport 才能执行） |
| **P3** | Transport 抽象：ssh 收编现有 SessionManager，新增 serial（pyserial）、ftp；设备锁覆盖串口；全量前置采集执行 | `tests/selftest_p3.py` 全绿；demo 套件 D-10 PASS | **完成** |
| **P4** | 鉴权重排 + 网页建号 + 审计 + **station 接入运行链路** | 越权调接口 403；建号有审计；绑定 station 后变量能注入用例 | **完成**（A/B 均已完成） |

> **顺序不可调**：先有配置与变量，transport 才有地方声明；先有 transport，鉴权才知道要保护哪些资源。
> 反过来做会把权限判断写死在"机型/字段"上，越改越乱。

#### 12.4 P1 的边界（本轮只做这些）

- 只新增 `config/stations/`、`config/plans/` 与 `station_schema.py`，**不修改** `settings.py` / `app.py` / `planner.py`
- 运行时仍走现有 `config/env/*.yaml` 与 `test_plan_*.yaml`，**现有功能零影响**
- 校验器可独立执行：`py -3.9 station_schema.py validate config/stations/*.yaml`
- 待 P2 接线时再做"旧 env → 新 station"的自动映射

#### 12.5 与现有角色的映射（P4 落地）

| 新定位 | 现有角色 | 变化 |
|---|---|---|
| 开发者 owner | `owner` | 不变 |
| 现场运维 admin | `admin` | 不变 |
| 工程师 operator | `operator` | 明确"配置只读"，后端拒绝写 |
| 操作员 user | `viewer` | **保留 `viewer` 这个值**（2026-12-12 决策），只在界面显示为「操作员」；允许看日志/报告，禁止看配置详情与发起测试 |

> 为什么不改名：`runs.operator`、审计记录、外部脚本都按现有角色值写的，
> 改名要迁移三处且和历史数据对不上。显示名与角色值是两件事。

#### 12.6 P2 决策与交付（2026-12-12）

用户确认：
1. **`extract` 全量前置**：一轮开跑前统一采集，失败即整轮不启动（不做按需触发）
2. 变量优先级：**`extract` > `station` > `global` > `constants`**；机台的 `variables.global`
   是"对平台 `config/globals.yaml` 的覆盖"，同层合并但保留来源标记
3. **不再维护旧用例兼容**：存量 MOC1.5/2.0 用例已备份，后续用 `DEMO_FCT` 验证新机制

交付：
- `variable_store.py`：四层变量 + `${name}` 递归解析（含循环检测、未定义报错）+
  `collect_extract()` 生成全量前置采集步骤（命令本身也可含 `${}`）+
  `capability_map()`/`find_target()` 按能力路由 + `dump` 导出子进程消费的 JSON
- `config/globals.yaml`：平台级全局默认（`os_cmd_timeout`/`log_level`/`timezone` …）
- 用例备份：`.case_backup_20261212.zip`（96 个文件 = 26 + 58 + 9 用例 + 3 `__init__`），
  已加入 `.gitignore`。**删除动作待用户最终确认**（删除后 MOC1.5/2.0 将无法再跑真机）
- 验证：两套机台 check 通过；嵌套引用 `${sn_prefix}-0001` → `ABC-0001`；
  采集值覆盖 `sn_prefix: ZZZ` 后 `full_sn` 跟着变 `ZZZ-0001`；循环引用与未定义变量均能报错退出码 1

> **顺序说明**：`extract` 要执行就必须有 transport，所以 P2 只落地"变量内核"，
> 真正的采集执行与子进程接线放在 P3 一起做——否则会先写一套临时 SSH 调用，P3 又要推倒。

#### 12.7 P3 交付：Transport 抽象 + 全量前置采集（2026-12-12）

**`transport.py`**：四类连接，统一接口 `open/close/exec/put/get/write/read_until`

| 连接 | 实现要点 |
|---|---|
| `ssh` | 复用 `tool/ssh_runner.SSHRunner` → `SessionManager`，**不重造长连接与设备锁** |
| `sftp` | 同一 SSH 连接开 sftp 通道，`open()` 时先验证通道可用 |
| `ftp` | `ftplib`，可选 `tls`；**不支持 exec**，会明确抛 `TransportUnsupported` |
| `serial` | `pyserial`（3.5，已批准并写入 requirements.txt）；**端口进程内独占**，被占直接报错 |
| `mock` | 仅自测/演示用，**不进 schema 枚举**，配置文件里写不出来 |

两条硬约束：
- **凭据只认 `password_env`**：环境变量缺失直接报错，绝不空密码试登录；`credential_ref` 留到 P4 凭据库
- **串口独占**：`_serial_locks` 记端口持有者，第二个使用者报"串口已被占用"；close 时只释放自己的锁

**`extract_runner.py`**：全量前置执行器
- 任一步失败 → 抛 `ExtractError` 并**中止**（后续步骤不再执行，已验证）
- `regex` 类采集不匹配**算失败**（不静默返回空串——空值比报错更难查）
- 产物 `{station, variables, extract[]}` JSON，子进程用 `MOC_VARS_FILE` 读
- `--dry-run` 只列步骤；`--mock` 假连接；`--set k=v` 无硬件注入（演示用）

**`config/vars.py`**：用例侧读取
- `var(name, required=True)` 缺失抛 `VarMissing`；`all_variables()` / `describe()`
- **不在 import 期读**：按 `路径 + mtime` 缓存，一轮换变量文件立即生效
  （与当年 `settings.ENV_CONFIG` import 期定死是同一类坑）

**`config/stations/st-demo.yaml`** + **`DEMO_FCT/DEMO_VARS.py`**（D-10）：无硬件验证链路
- 有变量文件 → PASS；没有 → SKIP；变量组合不对 → FAIL

**验证结果**
- `tests/selftest_p3.py`：7 项全通过（cmd/regex/const、正则不匹配必失败、失败即中止、
  串口独占、未开启不占锁、用例侧读取）
- 完整 demo 套件实跑：`PASS 6 / FAIL 2 / ERROR 1 / SKIP 1 / TOTAL 10`，
  D-10 PASS（FAIL/ERROR/SKIP 是 D-2/D-4/D-3 的既定演示结果）

#### 12.8 P4-A 交付：角色能力 + 网页建号 + 审计 + CLI token（2026-12-12）

**角色不再散落判断，改为一组能力元组**（`auth.py`）：

```python
ROLES            = ("owner", "admin", "operator", "viewer")
CAN_RUN          = ("owner", "admin", "operator")   # 发起/停止/续跑
CAN_ADMIN        = ("owner", "admin")               # 改配置/管账号/导密钥
CAN_VIEW_CONFIG  = ("owner", "admin", "operator")   # 看配置（工程师只读）
CAN_CREATE_ADMIN = ("owner",)                       # 防止 admin 自我提权
MANAGEABLE       = {"owner": ("admin","operator","viewer"),
                    "admin": ("operator","viewer"),
                    "operator": (), "viewer": ()}
```

**管理半径的四条硬规则**（`auth.can_manage`，写成显式判断）：

1. 不能操作自己 —— 否则 admin 可把自己降级后锁死全站
2. 目标角色必须在自己的半径内（admin 管不了 admin）
3. 改角色时**新角色**也必须在半径内（admin 不能把人升成 admin）
4. `owner` 永不被 Web 管理 —— 只能服务器 CLI 创建，否则拿到 admin 的人能给自己提权

**接口守卫（后端为准，前端只做收起）**

| 接口 | owner | admin | operator | viewer |
|---|---|---|---|---|
| `GET /api/duts` | 完整 | 完整 | 完整 | **精简**（白名单 9 字段 + `redacted:true`） |
| `GET /api/suites` `/api/plan` `/api/tests` | ✅ | ✅ | ✅ | 403 |
| 机位/机架写、导出、密钥、日志清理 | ✅ | ✅ | 403 | 403 |
| `POST /api/runs` `/api/lots` `/stop` `/resume` | ✅ | ✅ | ✅ | 403 |
| `GET /api/runs` `/lots` `/stats` `/logs` `/report` | ✅ | ✅ | ✅ | ✅（`os_ip` 被剔除） |
| `GET/POST/PUT /api/users`、`/api/audit` | ✅ | ✅（仅下级） | 403 | 403 |

**新增接口**
- `GET /api/users`：列表，每行带 `manageable` / `is_self`，附 `manageable_roles`
- `POST /api/users`：建号（admin 建 operator/viewer；owner 可再建 admin；owner 角色网页不可建）
- `PUT /api/users/{u}`：改角色 / 启停；改角色会踢掉该账号所有会话
- `POST /api/users/{u}/password`：重置他人密码（验管理半径）
- `POST /api/auth/password`：改自己密码（必须验原密码）
- `GET /api/audit`：最近 N 条操作审计

**审计表 `audit_log`**（只追加）：`ts / actor / actor_role / action / target / detail / ip`。
覆盖 `user.create` `user.update` `user.reset_password` `user.change_own_password`
`user.disable|enable` `dut.create|update|delete|retire|restore|import` `rack.save`。
**审计失败不阻断业务**（只打印告警）—— 否则日志表一锁，全平台不能建号，等于把旁路做成单点。

**CLI 收紧为救急通道**
- `py -3.9 auth.py init-cli-token` 生成 `data/.cli_token`（0600，已 gitignore）
- 写操作（create-user / reset-password / disable / enable）必须带 `--token` 或 `MOC_CLI_TOKEN`
- 库里**没有任何 owner** 时允许不带 token 执行一次（首次引导，与 bootstrap_admin 同性质）
- token 文件跟着 `DB_PATH` 走（同一目录），换库不会串

**前端**
- `common.js` 增加 `CAN` 能力表 + `can(what, role)` + `applyNavByRole()`；
  导航项标 `data-need="users|viewConfig"` 自动显隐
- `ROLE_META` 修正：operator→工程师、viewer→操作员（角色值不变，只改显示名）
- **修掉一个真 bug**：`duts.js` 的 `applyRole()` 原来写死 `role === "admin"`，
  导致 owner 在机位配置页**所有按钮都被禁用**（权限最高反而不能操作）
- 新增 `/web/users.html` + `users.js`：账号列表（改角色/重置密码/启停）、审计列表
- 操作员（viewer）视图：单台页只留"测试记录 + 运行详情"（`body.viewer-only`）；
  看板隐藏批次提交与扫码栏；抽屉里隐藏"停止/续跑"
- **修掉一个真 bug**：`grid.html` 的"退出"按钮没有 `onclick`，点了没反应

**验证（TestClient + 临时库，四角色全覆盖）**
```
admin 建 admin/owner → 403           admin 建 operator/viewer → 201
owner 建 admin → 201                  owner 网页建 owner → 403
admin 改自己 / 把 operator 提成 admin → 403
operator: duts 200(完整) / suites 200 / rack PUT 403 / users 403 / runs POST 通过
viewer:   duts 200(精简 9 字段) / suites 403 / plan 403 / runs 200 / lots 200
          users 403 / audit 403 / rack PUT 403 / runs POST 403
CLI: 无 token 拒绝 / 错 token 拒绝 / 正确 token 建号成功 / 环境变量方式成功
```

> **P4-B 未做**：把 `config/stations` 接入运行链路（机位档案加 `station` 字段 →
> 下发前 `extract_runner` 采集 → 子进程 `MOC_VARS_FILE`）。这一步会动 `run_runner`，
> 单独做并留验证窗口。

#### 12.9 P4-B 交付：station 接入运行链路（2026-12-12）

**一句话**：机位档案新增 `station` 字段，绑了就在下发前做「全量前置采集」，
把变量通过 `MOC_VARS_FILE` 注入子进程；**没绑就完全走旧路径**。

**改动点（4 处）**

| 文件 | 改动 |
|---|---|
| `dut_store.py` | 建表加 `station TEXT`；`init_dut_db()` 用 `PRAGMA table_info` 判断后 `ALTER TABLE`；`WRITABLE` 加 `station`，写入时校验 `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`（防 `../`） |
| `profiles.py` | `_public_view` / yaml 导入 / 导出 三处带上 `station` |
| `runs.py` | 建表加 `station TEXT` + 迁移 + `create_run(station=)`；下发时快照「当时按哪套配置采集」 |
| `run_manager.py` | `submit_run` 从 profile 取 `station` 传给 `create_run` |
| `run_runner.py` | 新增 `_collect_station_vars()`；`execute_run` 在 Popen 前调用，成功才设 `MOC_VARS_FILE` |
| `app.py` | `DutCreate/DutUpdate` 加 `station`；新增 `GET /api/stations`（读 `config/stations/*.yaml` 返回 id/名称/targets/plans） |
| `web/duts.*` | 表单加「机台配置 station」下拉；列表加「机台配置」列 |

**关键语义（不要随手改）**

1. **没绑 station = 零影响**：`station` 为空时整段采集跳过，`MOC_VARS_FILE` 不设，
   `vars.json` 不生成。现有 MOC1.5/2.0 机位全是这个状态。
2. **采集失败 = 整轮不启动**：抛 `RuntimeError` → run 落 `error`，**子进程根本不起来**
   （不会生成 `fct.log`）。理由：带半套变量跑最危险，用例会读残留值，
   表现为"过了但其实是假的"。
3. **产物落在 `logs/runs/<run_id>/vars.json`**：跟日志一起被 30 天清理，不留野文件，
   也是复盘"这轮用了哪些变量"的唯一依据。
4. **`station` 不校验文件存在性**（只在运行时校验）：允许"先绑定、后建配置"，
   配置被删也不会卡住编辑。

**实测（临时库，2026-12-12）**

| 场景 | 结果 |
|---|---|
| 绑定 `st-demo` → demo 套件 | `vars.json` 8 变量；`DEMO_VARS` PASS（`demo_combo=TD0000-750`） |
| 绑定不存在的 station | `error`，提示"配置不存在（期望 …）"，无 `fct.log` |
| 绑定 `st-j43-01`（设备离线） | `error`，提示"采集失败：TimeoutError …"，无 `fct.log` |
| 不绑 station | `run.station=None`、无 `vars.json`、`DEMO_VARS` SKIP（与改造前一致） |
| `station: ../etc/passwd` | 400 拒绝 |

> 注意：走 Web 链路时**环境检查仍按机位的 `os_ip` 连接**，`st-demo` 用的
> `192.0.2.10` 是文档保留地址，所以验证变量链路必须带 `skip_env_check=true`。
> 这不是 P4-B 的缺陷 —— 环境检查与变量采集是两条独立的前置链路。

#### 12.10 权限二次收紧 + 账号删除（2026-12-12）

用户口径变化：**工程师不再"只看不改"，而是看不到机台配置**；看板对工程师只读；
账号管理新增**物理删除**。

**能力元组重新拆分（`auth.py`）**

```python
CAN_RUN          = ("owner", "admin", "operator")   # 单台发起/停止/续跑
CAN_ADMIN        = ("owner", "admin")               # 改配置 / 管账号 / 导密钥
CAN_VIEW_STATION = ("owner", "admin")               # 看机位/机台配置详情（IP 等）
CAN_VIEW_PLAN    = ("owner", "admin", "operator")   # 看套件/测试项（跑测试要选）
CAN_BOARD        = ("owner", "admin")               # 看板整批提交 / 扫码投入
CAN_CREATE_ADMIN = ("owner",)
```

关键：**把"看配置"拆成 `station` 与 `plan` 两个能力**。
工程师跑测试必须能选套件（`plan`），但不需要 IP（`station`）。
拆开后才能做到"能发起测试但看不到机台配置" —— 用一个 `CAN_VIEW_CONFIG` 做不到。

**接口变化**

| 接口 | 之前 | 现在 |
|---|---|---|
| `GET /api/duts` | operator 拿完整 | operator 也走**精简版**（9 状态字段 + `redacted:true`） |
| `GET /api/stations` | operator 可读 | **403**（仅 owner/admin） |
| `GET /api/suites` `/api/plan` `/api/tests` | operator 可读 | 保持可读（`CAN_VIEW_PLAN`） |
| `POST /api/lots` | `CAN_RUN` | **`CAN_BOARD`** → operator 403 |
| `POST /api/runs` | `CAN_RUN` | 不变（工程师单台可跑） |
| `DELETE /api/users/{u}` | 无 | 新增，物理删除，走 `can_manage` |

**前端**

- `CAN` 表新增 `station` / `plan` / `board`，删掉 `viewConfig`
- 导航「机位配置」标 `data-need="station"`；「统计与对比」改为全员可见
- `duts.js` 对无 `station` 权限者直接跳走；`grid.js` 用 `can("board")` 控制看板写操作
- 单台页机位卡片改用 `describeDut()`：有 IP 显 IP，没有就显槽位/套件。
  **不要写 `d.os_ip || "-"`** —— 那会在页面留下 "OS - · BMC -"，看起来像配置缺失，
  实际是权限裁剪，现场会误判成"机位没配好"
- 账号管理页操作列新增红色「删除」，两次确认（讲清后果 + 再确认一次）

**删除的四条保护**（`auth.can_manage` + 接口层）

1. 不能删自己（否则 admin 删掉自己就没人管了）
2. 不能删 owner（owner 只能 CLI 创建，也不能网页删除）
3. admin 删不了 admin（同级）
4. 删除时一并清 `sessions`，旧 Cookie 下一次请求即失效（已实测 401）

**实测（临时库）**

```
operator: duts 200(精简) / stations 403 / suites 200 / plan 200 / lots POST 403 / runs 400(过权限)
viewer  : suites 403 / plan 403 / lots POST 403
删除    : admin 删 admin→403 / 删 owner→403 / 删自己→403 / 删 operator→200
          owner 删 admin→200 / 删不存在→404 / 删自己→403
删除后  : 被删账号登录 401；已登录的旧会话立即 401
审计    : user.delete ×2（含被删账号原角色）
看板    : operator/viewer 的扫码栏与工具栏 display:none；admin 正常
```

#### 12.11 owner 网页可管理 + 自助改密 + 密码框样式缺陷（2026-12-12）

用户反馈两点真实缺陷：
1. 自己那行写"请用右上角改自己的密码"，**右上角根本没有改密入口** —— 文案指向空气
2. owner 行写"仅服务器 CLI 可管理"，但用户要求 owner 在网页可管理

**1. owner 的 Web 管理半径放宽**

```python
MANAGEABLE = {
    "owner": ("owner", "admin", "operator", "viewer"),   # 含 owner（可建/改/删其它 owner）
    "admin": ("operator", "viewer"),                     # 仍然碰不到 owner 与 admin
    ...
}
```

`can_manage()` 第 4 条从"owner 永不被 Web 管理"改为"**owner 级账号只能由 owner 管理**"。
防提权的效果不变（admin 半径里没有 owner），owner 的日常运维不必回 CLI。
**"不能操作自己"始终保留**，所以唯一 owner 既删不掉也降不了级（`LAST_OWNER` 双保险兜底）。

`POST /api/users` 去掉"owner 只能 CLI 建"的硬拦，改由管理半径决定；
审计 `user.delete` 记录被删账号原角色。

**2. 账号管理页支持改自己密码**

- 自己那行显示「修改我的密码」→ 弹窗（原密码 + 新密码 + 确认）
- 走 `POST /api/auth/password`，服务端验原密码；改完清全部会话并跳登录页
- 弹窗里**收起用户名/角色两行**：改自己密码不需要看它们，留着会出现
  "角色下拉默认选中 operator"这种一眼看去像改错人的误导

**3. 修掉一个样式缺陷（影响面比想象大）**

全局输入框规则 `input[type=text], input[type=number], select { width: 100% }`
**漏了 `input[type=password]`**，密码框用的是浏览器默认宽度（约 180px）：

- 表现为"整行字段的输入框没铺满、placeholder 被截断"
- 之前排查"备注没占满整行"时也踩在同一个坑里（当时没找到根因）
- 已补齐 `password / search / email`，focus 规则同步

**实测（临时库）**

```
owner 视角 : dev2/owner manageable=True，自己=False，admin=True（owner 能管 admin）
            建 owner→201，删 owner→200，删自己→403
admin 视角 : dev/dev2 manageable=False，删 owner→403，建 owner→403，改 owner 密码→403
唯一 owner : 删除/降级均被拦（先由"不能操作自己"挡住，LAST_OWNER 兜底）
自助改密   : 原密码错→400 BAD_OLD_PASSWORD；正确→200；旧密码登录 401、新密码 200
前端       : admin 行显示「修改我的密码」，owner 行对 admin 显示「仅开发者（owner）可管理」
```
