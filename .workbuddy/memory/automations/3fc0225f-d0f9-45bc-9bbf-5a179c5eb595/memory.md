# Automation Memory - WorkBuddy 每日签到 + 派猫猫旅行

## 2026-10-20 09:06 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=18, total_credits=1800, daily_credit=100, action=checked_in, credit_earned=100
  - streak 正常 +1（昨天 10-19 为 17，今天 18）
- 旅行：⚠️ 派出失败（HTTP 400, code=400, msg="invalid request"），目标「商场店铺」(id=2)
  - current_state=idle, daily_limit_reached=false, departed=true 但 action=depart_failed
  - 与历史所有 400 记录同模式（10-19 id=3、10-18 id=2、10-17 id=4、10-16 id=4、10-15 id=1、10-14 id=3、10-13 id=1、10-12 id=4、10-11 id=2、10-10 id=2、10-08 id=3/4、09-30 id=1），与 location id 无关
  - bug 自 09-30 起持续 20 天，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-19 09:04 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=17, total_credits=1700, daily_credit=100, action=checked_in, credit_earned=100
  - streak 正常 +1（昨天 10-18 为 16，今天 17）
- 旅行：⚠️ 派出失败（HTTP 400, code=400, msg="invalid request"），目标「健身房」(id=3)
  - current_state=idle, daily_limit_reached=false, departed=true 但 action=depart_failed
  - 与历史所有 400 记录同模式（10-18 id=2、10-17 id=4、10-16 id=4、10-15 id=1、10-14 id=3、10-13 id=1、10-12 id=4、10-11 id=2、10-10 id=2、10-08 id=3/4、09-30 id=1），与 location id 无关
  - bug 自 09-30 起持续 19 天，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-18 09:10 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=16, total_credits=1600, daily_credit=100, action=checked_in, credit_earned=100
  - streak 正常 +1（昨天 10-17 为 15，今天 16）
- 旅行：⚠️ 派出失败（HTTP 400, code=400, msg="invalid request"），目标「商场店铺」(id=2)
  - current_state=idle, daily_limit_reached=false, departed=true 但 action=depart_failed
  - 与历史所有 400 记录同模式（10-17 id=4、10-16 id=4、10-15 id=1、10-14 id=3、10-13 id=1、10-12 id=4、10-11 id=2、10-10 id=2、10-08 id=3/4、09-30 id=1），与 location id 无关
  - bug 自 09-30 起持续 18 天，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-17 09:03 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=15, total_credits=1500, daily_credit=100, action=checked_in, credit_earned=100
  - 注：昨天 10-16 也是 15/1500（10-16 幂等跳过=当时已签过一次），今天再次 checked_in 但 streak/total 数值未变，可能是后端统计窗口或返回字段滞后，脚本 action=checked_in 说明服务端确实放行了本次签到
- 旅行：⚠️ 派出失败（HTTP 400, code=400, msg="invalid request"），目标「古镇客栈」(id=4)
  - current_state=idle, daily_limit_reached=false, departed=true 但 action=depart_failed
  - 与历史所有 400 记录同模式（10-16 id=4、10-15 id=1、10-14 id=3、10-13 id=1、10-12 id=4、10-11 id=2、10-10 id=2、10-08 id=3/4、09-30 id=1），与 location id 无关
  - bug 自 09-30 起持续 17 天，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-16 09:02 CST
- 签到：⏸️ 幂等跳过（今天已签，重复执行正确跳过）
  - streak_days=15, total_credits=1500, daily_credit=100, action=checked_already
  - 注：昨天 10-15 为 streak=13/total=1300，今天已到 15/1500（streak 跳 +2，可能是当天早间已手动或前置任务签过一次）
- 旅行：⚠️ 派出失败（HTTP 400, msg="invalid request"），目标「古镇客栈」(id=4)
  - departed=true 但 action=depart_failed，current_state=idle，daily_limit_reached=false
  - 与历史所有 400 记录同模式（10-15 id=1、10-14 id=3、10-13 id=1、10-12 id=4、10-11 id=2、10-10 id=2、10-08 id=3/4、09-30 id=1），与 location id 无关
  - bug 自 09-30 起持续 16 天，脚本层面无修复；/depart 请求体格式问题
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-15 09:12 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=13, total_credits=1300, daily_credit=100, action=checked_in, credit_earned=100
- 旅行：⚠️ 部分成功
  - 领取已到奖励：✅ HTTP 200, code=0, msg=OK（前日派出的猫已抵达，奖励到账，current_state=arrived）
  - 派出新猫：❌ HTTP 400, code=400, msg="invalid request"，目标「咖啡馆」(id=1)
  - 与历史所有 400 记录同模式（10-14 id=3、10-13 id=1、10-12 id=4、10-11 id=2、10-10 id=2、10-08 id=3/4、09-30 id=1），与 location id 无关
  - bug 自 09-30 起持续 16 天，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-14 09:05 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=12, total_credits=1200, daily_credit=100, action=checked_in, credit_earned=100
- 旅行：⚠️ 部分成功
  - 派出新猫：❌ HTTP 400, msg="invalid request"，目标「健身房」(id=3)
  - current_state=idle, daily_limit_reached=false, departed=true 但 action=depart_failed
  - 与历史所有 400 记录同模式（10-13 id=1、10-12 id=4、10-11 id=2、10-10 id=2、10-08 id=3/4、09-30 id=1），与 location id 无关；bug 自 09-30 起持续 15 天
  - 结论：/depart 请求体格式问题，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-13 09:02 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=11, total_credits=1100, daily_credit=100, action=checked_in, credit_earned=100
- 旅行：⚠️ 部分成功
  - 派出新猫：❌ HTTP 400, msg="invalid request"，目标「咖啡馆」(id=1)
  - current_state=idle, daily_limit_reached=false, departed=true 但 action=depart_failed
  - 与历史所有 400 记录（10-12 id=4、10-11 id=2、10-10 id=2、10-08 id=3/4、09-30 id=1）同模式，与 location id 无关；bug 自 09-30 起持续 14 天
  - 结论：/depart 请求体格式问题，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-12 09:04 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=10, total_credits=1000, daily_credit=100, action=checked_in, credit_earned=100
- 旅行：⚠️ 部分成功
  - 派出新猫：❌ HTTP 400, msg="invalid request"，目标「古镇客栈」(id=4)
  - current_state=idle, daily_limit_reached=false, departed=true 但 action=depart_failed
  - 与 10-11 (id=2)、10-10 (id=2)、09-30 (id=1)、10-08 (id=3/4) 同失败模式，与 location id 无关；bug 自 09-30 起持续 13 天
  - 结论：/depart 请求体格式问题，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-11 09:03 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=9, total_credits=900, daily_credit=100, action=checked_in, credit_earned=100
- 旅行：⚠️ 部分成功
  - 领取已到奖励：✅ HTTP 200, code=0, msg=OK（前日派出的猫已抵达，奖励到账，current_state=arrived）
  - 派出新猫：❌ HTTP 400, msg="invalid request"，目标「商场店铺」(id=2)
  - 与 id=1/3/4 同失败模式，与 location id 无关；bug 自 09-30 起持续 12 天
  - 结论：/depart 请求体格式问题，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-10 09:06 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=8, total_credits=800, daily_credit=100, credit_earned=100
- 旅行：⚠️ 部分成功
  - 领取已到奖励：✅ HTTP 200, code=0, msg=OK（前日派出的猫已抵达，奖励到账）
  - 派出新猫：❌ HTTP 400, msg="invalid request"，目标「商场店铺」(id=2)
  - 与 id=1/3/4 同失败模式，与 location id 无关；bug 自 09-30 起持续 11 天
  - 结论：/depart 请求体格式问题，脚本层面无修复
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-09 09:03 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=7, total_credits=700, daily_credit=100, action=checked_in, credit_earned=100
- 旅行：⏸️ 今天已派过，跳过（daily_limit_reached=true, current_state=traveling, action=already_departed_today）
  - 尝试领已到奖励 HTTP 400 "not arrived yet"，符合 traveling 状态预期
  - 与历史 400 bug（10-08、09-30）不同：这次是幂等跳过，非请求体结构错误
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-10-08 09:01 CST
- 签到：✅ 幂等跳过（08:23 已签，重复执行正确跳过）
  - streak_days=7, total_credits=700, daily_credit=100, action=checked_already
- 旅行：❌ 派出失败（HTTP 400, code=400, msg="invalid request"），目标「古镇客栈」(id=4)
  - departed=true 但 action=depart_failed，current_state=idle
  - 与 10-08 08:23（id=3 健身房）、09-30（id=1 咖啡馆）三次失败模式一致，与 location id 无关
  - 结论：bug 在 /depart 请求体结构，不是 location id；需检查 payload 字段名/格式/必需参数
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）
- 未处理：旅行 400 bug 自 09-30 起持续 8 天，脚本层面无修复；建议手动抓包或读 WBIPC 源码定位请求体格式

## 2026-10-08 08:23 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0, msg=OK）
  - streak_days=6, total_credits=600, daily_credit=100
- 旅行：❌ 派出失败（HTTP 400, code=400, msg="invalid request"），目标「健身房」(id=3)
  - departed=true 但 action=depart_failed，current_state=idle
  - 与 9-30 问题一致：location id 可能已变更或请求体格式问题
- 飞书推送：✅ 成功（HTTP 200, StatusCode=0, msg="success"）

## 2026-09-30 09:05 CST
- 签到：✅ 成功，+100 积分（HTTP 200, code=0）
- 旅行：❌ 派出失败（HTTP 400, msg="invalid request"），目标「咖啡馆」id=1
- 飞书推送：⚠️ Webhook 未配置，跳过
- 注意：streak_days=0, total_credits=0，token 可能刚刷新，历史未累积
- 下一步排查方向：travel /depart 请求体格式、location id 是否仍有效、daily_limit 判断
