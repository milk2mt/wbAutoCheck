#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 签到 + 派猫猫旅行 + 飞书推送
通过 WBIPC 本地通道调用 API，无需明文 token。

运行条件：WorkBuddy 桌面端正在运行。
"""

import sys
import json
import base64
import os
import random
import re
import urllib.request
from datetime import datetime, timezone, timedelta

# 确保能导入 workbuddy_ipc
WB_LIB_PATH = r"E:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\plugins\workbuddy-builtin\skills\library"
sys.path.insert(0, WB_LIB_PATH)

try:
    from workbuddy_ipc import connect, WbipcError
except ImportError as e:
    print(f"[FATAL] 无法导入 workbuddy_ipc: {e}")
    print("请确认 WorkBuddy 已安装且版本支持 WBIPC。")
    sys.exit(1)

# ─── 配置 ───
FEISHU_WEBHOOK = os.environ.get("FEISHU_WEBHOOK", "")
TZ = timezone(timedelta(hours=8))
NOW = datetime.now(TZ)
TODAY_STR = NOW.strftime("%Y-%m-%d")


# ─── IPC HTTP 封装 ───
class WBApiClient:
    def __init__(self):
        self._client = None
        self._pipe = None

    def _ensure_connected(self):
        if self._pipe is None:
            self._client = connect()
            self._pipe = self._client.get_pipe("wb.request")

    def close(self):
        if self._client:
            self._client.close()
            self._client = None
            self._pipe = None

    def request(self, path, method="GET", body=None, params=None):
        """通过 IPC 发 HTTP 请求，返回 (status, parsed_json)。"""
        self._ensure_connected()
        req = {
            "method": method.upper(),
            "path": path,
            "headers": {"accept": "application/json"},
        }
        if params:
            req["query"] = {k: str(v) for k, v in params.items()}
        if body is not None:
            req["headers"]["content-type"] = "application/json"
            req["body"] = body

        try:
            result = self._pipe.invoke("http.fetch", req, timeout=30)
        except WbipcError as e:
            return 0, {"code": e.code, "msg": e.message, "raw": str(e)}
        except Exception as e:
            return 0, {"code": "EXCEPTION", "msg": str(e)}

        status = result.get("status", 0)
        body_b64 = result.get("body_b64", "")
        if body_b64:
            try:
                parsed = json.loads(base64.b64decode(body_b64))
            except Exception:
                parsed = {"raw": base64.b64decode(body_b64).decode("utf-8", "replace")}
        else:
            parsed = {}
        return status, parsed


def mask_token(text):
    """脱敏：替换 JWT 格式的 token。"""
    if not isinstance(text, str):
        return text
    return re.sub(r'eyJ[A-Za-z0-9_-]{20,}', '***TOKEN***', text)


# ─── 签到 ───
def do_checkin(api):
    """检查签到状态并执行签到。返回 (success, detail_dict)。"""
    print(f"\n[{NOW.strftime('%H:%M:%S')}] === 签到 ===")

    # 1. 查状态
    status_code, resp = api.request(
        "/v2/billing/meter/checkin-activity-status", "POST", {}
    )
    print(f"  状态查询: HTTP {status_code}, code={resp.get('code')}")

    if status_code != 200:
        return False, {"error": f"HTTP {status_code}", "resp": resp}

    data = resp.get("data", {})
    already = data.get("today_checked_in", False)
    streak = data.get("streak_days", 0)
    credit = data.get("daily_credit", 0)
    total = data.get("total_credits", 0)

    detail = {
        "already_checked_in": already,
        "streak_days": streak,
        "daily_credit": credit,
        "total_credits": total,
        "action": "checked_already" if already else "will_checkin",
    }

    if already:
        print(f"  今天已签到（连续 {streak} 天，累计 {total} 积分）")
        return True, detail  # 已签到也算成功

    # 2. 执行签到
    print("  执行签到...")
    status_code, resp = api.request("/v2/billing/meter/daily-checkin", "POST", {})
    print(f"  签到结果: HTTP {status_code}, code={resp.get('code')}, msg={resp.get('msg')}")

    code = resp.get("code")
    if status_code == 200 and code == 0:
        detail["action"] = "checked_in"
        detail["credit_earned"] = credit
        print(f"  ✓ 签到成功，获得 {credit} 积分")
        return True, detail
    elif code == 10001:
        detail["action"] = "checked_already"
        detail["already_checked_in"] = True
        return True, detail
    else:
        detail["action"] = "failed"
        detail["error"] = resp.get("msg", f"code={code}")
        print(f"  ✗ 签到失败: {resp.get('msg')}")
        return False, detail


# ─── 旅行 ───
def do_travel(api, location_id=None):
    """
    旅行流程：
    1. 查状态，如果有已到奖励先领
    2. 判断能否派新（检查 daily_limit_reached）
    3. 派新（指定或随机地点）
    返回 (success, detail_dict)
    """
    print(f"\n[{NOW.strftime('%H:%M:%S')}] === 派猫猫旅行 ===")

    detail = {"steps": []}

    # 1. 查旅行状态
    sc, resp = api.request("/activity/growth/buddy/travel/status")
    print(f"  旅行状态: HTTP {sc}")
    if sc != 200:
        return False, {"error": f"HTTP {sc}", "resp": resp}

    data = resp.get("data", {})
    state = data.get("state", "unknown")
    daily_limit = data.get("daily_limit_reached", True)
    detail["current_state"] = state
    detail["daily_limit_reached"] = daily_limit

    # 2. 如果有已到奖励，先领取
    if state == "arrived" or data.get("reward_credit", 0) > 0:
        print(f"  有已到奖励，尝试领取...")
        sc, resp = api.request("/activity/growth/buddy/travel/claim", "POST", {})
        print(f"  领取结果: HTTP {sc}, code={resp.get('code')}, msg={resp.get('msg')}")
        detail["claim_result"] = resp
        if resp.get("code") == 0:
            detail["steps"].append("claimed_reward")

    # 3. 判断能否派新
    if daily_limit:
        print("  今天已派过，跳过")
        detail["action"] = "already_departed_today"
        return True, detail

    if state not in ("idle", "arrived"):
        print(f"  当前状态 {state}，不能派新")
        detail["action"] = f"state_{state}"
        return True, detail  # 不算失败

    # 4. 获取地点列表
    sc, resp = api.request("/activity/growth/buddy/travel/config")
    if sc != 200:
        return False, {"error": f"config HTTP {sc}", "resp": resp}

    locations = resp.get("data", {}).get("locations", [])
    if not locations:
        return False, {"error": "无可用地点"}

    # 选择地点
    if location_id:
        loc = next((l for l in locations if l["id"] == location_id), None)
        if not loc:
            return False, {"error": f"地点 {location_id} 不存在"}
    else:
        loc = random.choice(locations)

    loc_id = loc["id"]
    loc_name = loc["name"]
    print(f"  派出猫猫前往「{loc_name}」(id={loc_id})...")

    # 5. 出发
    sc, resp = api.request("/activity/growth/buddy/travel/depart", "POST", {
        "location_id": loc_id
    })
    print(f"  出发结果: HTTP {sc}, code={resp.get('code')}, msg={resp.get('msg')}")

    detail["departed"] = True
    detail["location_id"] = loc_id
    detail["location_name"] = loc_name

    if resp.get("code") == 0:
        detail["action"] = "departed"
        print(f"  ✓ 猫猫已出发前往「{loc_name}」")
        return True, detail
    else:
        detail["action"] = "depart_failed"
        detail["error"] = resp.get("msg", f"code={resp.get('code')}")
        return True, detail  # 旅行失败不影响签到结论


# ─── 飞书推送 ───
def push_feishu(checkin_ok, checkin_detail, travel_ok, travel_detail):
    """推送结果到飞书。签到和旅行状态分开写。"""
    if not FEISHU_WEBHOOK:
        print("\n[飞书] Webhook 未配置，跳过推送")
        return

    elements = []

    # 签到区块
    ci_title = "✅ 签到成功" if checkin_ok else "❌ 签到失败"
    ci_lines = []
    if checkin_detail.get("already_checked_in"):
        ci_lines.append(f"已连续 {checkin_detail.get('streak_days', '?')} 天")
        ci_lines.append(f"今日积分: {checkin_detail.get('daily_credit', '?')}")
        ci_lines.append(f"累计积分: {checkin_detail.get('total_credits', '?')}")
    elif checkin_detail.get("action") == "checked_in":
        ci_lines.append(f"今日积分: +{checkin_detail.get('credit_earned', '?')}")
    else:
        ci_lines.append(f"原因: {checkin_detail.get('error', '未知')}")
    elements.append({
        "tag": "div",
        "text": {"tag": "lark_md", "content": f"**{ci_title}**\n" + "\n".join(ci_lines)}
    })

    elements.append({"tag": "hr"})

    # 旅行区块
    if travel_ok and travel_detail.get("departed"):
        tv_title = f"🐱 猫猫已出发 → {travel_detail.get('location_name', '?')}"
    elif travel_detail.get("action") == "already_departed_today":
        tv_title = "🐱 今天已派过"
    elif travel_detail.get("action", "").startswith("state_"):
        tv_title = f"🐱 当前状态: {travel_detail['action'].replace('state_', '')}"
    elif travel_ok and travel_detail.get("action") == "depart_failed":
        tv_title = f"⚠️ 派猫失败: {travel_detail.get('error', '?')}"
    else:
        tv_title = "⚠️ 旅行异常"
        if travel_detail.get("error"):
            tv_title += f" ({travel_detail['error']})"

    tv_lines = []
    if travel_detail.get("claim_result"):
        cr = travel_detail["claim_result"]
        if cr.get("code") == 0:
            tv_lines.append(f"已领取奖励: {cr.get('data', {}).get('reward_credit', '?')} 积分")
    tv_lines.append(f"每日限制: {'已达' if travel_detail.get('daily_limit_reached') else '未达'}")
    elements.append({
        "tag": "div",
        "text": {"tag": "lark_md", "content": f"**{tv_title}**\n" + "\n".join(tv_lines)}
    })

    # 整体结论
    overall = "✅ 签到成功" if checkin_ok else "❌ 签到失败"
    if not checkin_ok:
        overall += "（旅行结果仅供参考）"
    elements.append({"tag": "hr"})
    elements.append({
        "tag": "div",
        "text": {"tag": "lark_md", "content": f"**结论**: {overall}"}
    })
    elements.append({
        "tag": "div",
        "text": {"tag": "lark_md", "content": f"⏰ {NOW.strftime('%Y-%m-%d %H:%M')}"}
    })

    card = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": f"WorkBuddy 每日签到 | {TODAY_STR}"},
                "template": "green" if checkin_ok else "red"
            },
            "elements": elements
        }
    }

    # 脱敏并推送
    card_str = json.dumps(card, ensure_ascii=False)
    card_str = mask_token(card_str)
    card = json.loads(card_str)

    print(f"\n[飞书] 推送中...")
    try:
        req = urllib.request.Request(
            FEISHU_WEBHOOK,
            data=json.dumps(card).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )
        resp = urllib.request.urlopen(req, timeout=10)
        print(f"  飞书返回: {resp.status}")
        print(f"  响应: {resp.read().decode('utf-8', 'replace')[:200]}")
    except Exception as e:
        print(f"  飞书推送失败: {e}")


# ─── 主流程 ───
def main():
    print(f"[{NOW.strftime('%Y-%m-%d %H:%M:%S')} CST] WorkBuddy 自动化启动")

    api = WBApiClient()
    try:
        checkin_ok, checkin_detail = do_checkin(api)
        travel_ok, travel_detail = do_travel(api)
        push_feishu(checkin_ok, checkin_detail, travel_ok, travel_detail)

        exit_code = 0 if checkin_ok else 1

        # 打印脱敏原始返回
        print("\n" + "=" * 60)
        print("脱敏原始返回:")
        print("=" * 60)
        raw = json.dumps({
            "checkin": checkin_detail,
            "travel": {
                k: v for k, v in travel_detail.items()
                if k not in ("resp", "depart_resp", "claim_result")
            }
        }, ensure_ascii=False, indent=2)
        print(mask_token(raw))

        sys.exit(exit_code)

    except WbipcError as e:
        print(f"\n[FATAL] IPC 错误: {e.code} - {e.message}")
        print("请确认 WorkBuddy 桌面端正在运行。")
        sys.exit(2)
    finally:
        api.close()


if __name__ == "__main__":
    main()
