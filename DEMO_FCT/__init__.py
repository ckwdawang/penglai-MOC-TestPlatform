# DEMO_FCT — 演示用例包
#
# 用途：不连接任何真实 DUT，演示平台的用例调度、日志实时输出、PASS/FAIL/SKIP/ERROR
#       四种结果、报告生成、统计与对比、失败项重跑等能力。
#
# 约束（与正式用例一致）：
#   - 入口固定为无参 run_test()，返回 (Result, msg)
#   - 不读写 DUT、不发起 SSH、不调用 ipmitool
#
# 注意：本目录**只**被 config/test_plan_demo.yaml 引用，不会进入 v1.5 / v2.0 正式 testplan。
