# config/dut_profiles/ — 待测机配置

web 平台只从这里取"可选哪台机器、用哪个套件"，**不直接读写 `config/env/*.yaml`**（那里有明文密码）
也**不碰 `config/dut_pool.yaml`**（那是多 DUT 调度器 `run_multi.py` 的输入，格式耦合）。

## 一个文件 = 一台待测机

文件名即 `dut_id`，例如 `bench-a.yaml` → `dut_id = bench-a`。

```yaml
name: MOC2.0 测试台        # 展示名
env: dev                  # 基础 env：dev = MOC2.0，j43 = MOC1.5
suite: v2.0               # 默认 suite：v2.0 / v1.5
os_ip: 192.168.1.100     # DUT 的 OS 地址（必填，也是独占锁的键）
bmc_ip: 192.168.1.12     # BMC 地址，MOC1.5 留空
os_user: ""               # 留空 = 沿用 env 里的账号
os_pass: ""               # 留空 = 沿用 env 里的密码
enabled: true             # false 则 web 上不可选
note: 备注
```

## 几条约定

1. **`os_ip` 是独占锁的键**。两个 profile 填同一个 `os_ip` 时，同一时刻只能跑一个 run ——
   这是故意的：`bench-a` 和 `bench-b` 就是同一台机器挂两套 suite 的情况。
2. **密码不要写在这里**。留空即可沿用 `config/env/<env>.yaml`；确实需要单独指定时，
   填了也不会被任何接口回显（`/api/duts` 只返回 `has_own_credential: true/false`）。
3. **P0 阶段本目录只读**。web 上只能选择，不能修改；写入能力（白名单表单 + 备份 + 脱敏）
   在 P1 提供。
4. 新增机器：复制一个 yaml 改名即可，**不需要改代码**，服务下次请求时自动读到。

## 当前预置（2026-10-29 现场核对）

| dut_id | env | suite | os_ip | enabled | 说明 |
|---|---|---|---|---|---|
| `bench-b` | j43 | v1.5 | 192.168.1.100 | ✅ | **当前唯一在线机位**，MOC1.5 板卡 |
| `bench-a` | dev | v2.0 | 空 | ❌ | MOC2.0 机位未上线；`.100` 是 MOC1.5，**不能用 MOC2.0 套件跑它** |
| `dut-a` | dev | v2.0 | 192.168.1.110 | ❌ | 探测不可达，机位离线 |

> ⚠ 上产线前请逐条核对 IP。把 `.100` 当成 MOC2.0 去跑，会拿到"板子没报错但结论是假"的结果 ——
> 这是这套工具最容易犯的错。禁用（`enabled: false`）的 profile 在 API 层就会被拦住，
> 不会真的发起测试。
