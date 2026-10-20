# WorkBuddy 每日签到自动化

每日自动签到 + 派猫猫旅行 + 飞书推送。通过 WBIPC 本地通道调用 API，无需明文 token。

## 架构

```
┌─────────────────────────────────────────────────────┐
│  本地机器（需 WorkBuddy 桌面端运行中）                   │
│                                                     │
│  Windows 任务计划 (每日 09:00)                        │
│    → checkin-and-travel.py                          │
│      1. 通过 WBIPC 连接 WorkBuddy                    │
│      2. 签到（幂等：已签到跳过）                        │
│      3. 派猫猫旅行（先领已到积分，再判断能否派新）         │
│      4. 推送飞书（签到和旅行状态分开写）                 │
└─────────────────────────────────────────────────────┘
```

## 快速开始

### 1. 安装 Python

确保已安装 Python 3.8+（脚本使用系统 Python 3.14）。

### 2. 配置飞书 Webhook（可选）

```bash
# 设置环境变量（持久化）
setx FEISHU_WEBHOOK "https://open.feishu.cn/open-apis/bot/v2/hook/your-webhook-id"
```

或在 Windows 任务计划中配置环境变量。

### 3. 手动测试

```bash
cd F:\herman\workbuddy\workbuddy-automation
python scripts\checkin-and-travel.py
```

### 4. 设置每日自动执行

```bash
# 运行设置脚本
scripts\setup-task.bat
```

输入执行时间（默认 09:00），任务计划会自动创建。

## 前置条件

- **WorkBuddy 桌面端必须运行中**（脚本通过 WBIPC 管道通信）
- Python 3.8+
- Windows 10+

## 文件说明

```
workbuddy-automation/
├── scripts/
│   ├── checkin-and-travel.py   # 主脚本：签到 + 旅行 + 飞书
│   └── setup-task.bat          # Windows 任务计划设置
├── .github/
│   └── workflows/
│       └── daily-checkin.yml   # GitHub Actions 配置（备用）
└── README.md
```

## 功能详情

### 签到

| 步骤 | API | 说明 |
|------|-----|------|
| 查状态 | `POST /v2/billing/meter/checkin-activity-status` | 检查今天是否已签到 |
| 签到 | `POST /v2/billing/meter/daily-checkin` | 执行签到（幂等） |

- 已签到 → 跳过，返回成功
- 未签到 → 执行签到，返回积分
- `code=10001`（已签到）也视为成功

### 旅行

| 步骤 | API | 说明 |
|------|-----|------|
| 查状态 | `GET /activity/growth/buddy/travel/status` | 查当前状态和每日限制 |
| 领积分 | `POST /activity/growth/buddy/travel/claim` | 领取已到奖励 |
| 查地点 | `GET /activity/growth/buddy/travel/config` | 获取可选地点 |
| 出发 | `POST /activity/growth/buddy/travel/depart` | 派出猫猫 |

- 先领已到积分
- 检查 `daily_limit_reached`，今天已派过则跳过
- 随机选择地点派出
- 旅行失败不影响签到退出码

### 飞书推送

- 签到和旅行状态分区块展示
- 绿色卡片（成功）/ 红色卡片（失败）
- 包含连续天数、积分、地点等信息

## 已知问题

- **旅行出发 API**：`/activity/growth/buddy/travel/depart` 目前返回 `400 invalid request`，可能是 API 变更或需要特定请求格式。签到功能不受影响。

## 退出码

| 退出码 | 含义 |
|--------|------|
| 0 | 签到成功（已签到或新签到） |
| 1 | 签到失败 |
| 2 | IPC 连接失败（WorkBuddy 未运行） |

## 故障排查

| 问题 | 原因 | 解决 |
|------|------|------|
| IPC 连接失败 | WorkBuddy 未运行 | 启动 WorkBuddy 桌面端 |
| 签到失败 | 网络/API 问题 | 检查网络连接 |
| 旅行出发失败 | API 兼容性问题 | 签到不受影响，可忽略 |
| 飞书未推送 | Webhook 未配置 | 设置 `FEISHU_WEBHOOK` 环境变量 |
