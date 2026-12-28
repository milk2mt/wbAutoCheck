# Buddy 加油站每日签到 + 派猫猫旅行（GitHub Actions 云端版）

每天定时在 GitHub 云端 runner 执行一次：先签到，再领已到家的旅行积分、判断是否派新的一趟，最后把结果分块推送到飞书。云端不依赖本机登录态，也不需要常开设备。

## 架构

```
本机（一次性 / 令牌临期时运行）
  python scripts/refresh_token.py
    → 读本机 WorkBuddy 登录态（wb_decrypt.mjs 调 Electron 原生绑定解密）
    → 调刷新接口校验有效性
    → 写入 GitHub Secret: WB_REFRESH_TOKEN

GitHub Actions（ubuntu-latest，每天北京时间 03:00）
  schedule: 0 19 * * *
    → 从 secrets.WB_REFRESH_TOKEN 读取长效令牌
    → 换 accessToken → 签到 → 领旅行积分/派猫 → 推飞书 secrets.FEISHU_WEBHOOK
```

明文令牌不进仓库、不进日志；Actions 输出与飞书卡片均做脱敏兜底。

## 配置

仓库 Secrets（Settings → Secrets and variables → Actions）：

| Secret | 说明 |
|--------|------|
| `WB_REFRESH_TOKEN` | 由本机 `scripts/refresh_token.py` 注入，约 30 天有效；临期 7 天飞书告警 |
| `FEISHU_WEBHOOK` | 飞书群机器人 Webhook 地址 |

## 本机刷新脚本

```bash
# 需要 GH_TOKEN 环境变量（或有写权限的 gh CLI / git 凭据管理器）
python scripts/refresh_token.py --repo milk2mt/wbAutoCheck

# 只解密+校验，不写 Secret
python scripts/refresh_token.py --dry-run
```

脚本用 `shutil.which` 动态定位 `node` / `gh` / `git`，不写死版本号。写 Secret 优先 `gh secret set --body-file -`（令牌走 stdin），否则用 GitHub REST API + PyNaCl 密封（`pip install pynacl`）。

## 实测接口（2026-12-28）

| 步骤 | 方法与路径 | 关键字段 |
|------|-----------|---------|
| 刷新令牌 | `POST https://copilot.tencent.com/v2/plugin/auth/token/refresh` | `X-Refresh-Token` → `data.accessToken` |
| 签到状态 | `POST https://www.workbuddy.cn/v2/billing/meter/checkin-activity-status` | `today_checked_in`, `streak_days`, `total_credits` |
| 执行签到 | `POST https://www.workbuddy.cn/v2/billing/meter/daily-checkin` | `code=0` 成功 / `10001` 已签到 |
| 旅行状态 | `GET https://www.workbuddy.cn/activity/growth/buddy/travel/status` | `state`, `record_id`, `daily_limit_reached`, `reward_credit` |
| 领旅行积分 | `POST https://www.workbuddy.cn/activity/growth/buddy/travel/claim` | `{"record_id": ...}`（兼容 `{}`） |
| 可选地点 | `GET https://www.workbuddy.cn/activity/growth/buddy/travel/config` | `locations[].id`（动态获取，不写死） |
| 派猫出发 | `POST https://www.workbuddy.cn/activity/growth/buddy/travel/depart` | `{"location_id": id}` |

鉴权头：`Authorization: Bearer <accessToken>`、`X-User-Id: <JWT sub>`、`X-Product-Code: workbuddy`。

## 行为约定

- **先领再派**：`state=arrived` 先领积分，再重新拉状态判断能否派新；`daily_limit_reached=true` 或 `state=traveling` 直接跳过，绝不重复派。
- **签到结论独立**：脚本退出码只看签到成功与否；猫猫部分异常不影响签到结论，飞书卡片分「签到」「派猫猫」两块写，结论注明仅以签到为准。
- **手动触发**：Actions 支持 `workflow_dispatch`，可传 `location` 指定地点 id（留空则按服务端 config 随机）。
- **日志查看**：`python scripts/cloud_checkin.py --raw` 输出脱敏后的原始接口返回。

## 文件说明

```
scripts/
├── refresh_token.py      # 本机刷新：登录态 → GitHub Secret
├── wb_decrypt.mjs        # 本机解密助手（Node 内置 crypto，零依赖）
├── cloud_checkin.py      # 云端主脚本：签到 + 派猫 + 飞书
└── daily_routine.py      # 旧版本机直跑脚本（依赖本地 Skill，云端不用）
.github/workflows/
└── daily-checkin.yml     # GitHub Actions 定时任务
```
