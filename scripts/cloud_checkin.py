#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 每日签到 + 派猫猫旅行 · 云端版（GitHub Actions / 任意 CI）

与 daily_routine.py 的区别：
  - 零依赖：只用 Python 标准库，不 import 本机 Skill（云端 runner 上没有）
  - 无状态：长效令牌从环境变量 WB_REFRESH_TOKEN 读取，**不回写**
    （已实测：轮换出新令牌后旧令牌仍有效，所以固定 Secret 可反复使用）
  - 令牌过期预警：长效令牌剩余不足 7 天时在推送里告警，提醒更新 Secret

环境变量：
  WB_REFRESH_TOKEN  必填  长效令牌（GitHub Secret）
  FEISHU_WEBHOOK    选填  飞书机器人 webhook

流程：
  ① POST 刷新接口        → 拿到 accessToken
  ② GET  签到状态        → today_checked_in
  ③ 仅当今天没签才 POST 领取
  ④ GET  旅行状态        → arrived 领积分 / idle 且未达上限才派（带 location_id）

退出码：0 = 签到成功（含"今天已签"），1 = 签到失败。旅行失败不影响退出码。
"""

import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

TZ = timezone(timedelta(hours=8))
HTTP_TIMEOUT = 20

# ---- 接口（已实测；旅行接口域名与签到不同，且不带 /v2 前缀）----
REFRESH_API = "https://copilot.tencent.com/v2/plugin/auth/token/refresh"
BILLING_BASE = "https://www.codebuddy.cn/v2"
STATUS_PATH = "/billing/meter/checkin-activity-status"
CHECKIN_PATH = "/billing/meter/daily-checkin"

TRAVEL_BASE = "https://www.workbuddy.cn"
TRAVEL_STATUS = "/activity/growth/buddy/travel/status"
TRAVEL_CONFIG = "/activity/growth/buddy/travel/config"
TRAVEL_CLAIM = "/activity/growth/buddy/travel/claim"
TRAVEL_DEPART = "/activity/growth/buddy/travel/depart"

STATE_TEXT = {"idle": "空闲", "traveling": "旅行中", "arrived": "已到达"}
RT_WARN_DAYS = 7


def mask(t):
    return (t[:6] + "..." + t[-4:]) if t and len(t) > 12 else "<empty>"


def http(url, token=None, payload=None, method="POST", headers=None):
    data = None if (method == "GET" and payload is None) \
        else json.dumps(payload if payload is not None else {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "WorkBuddy-Cloud-Checkin/1.0")
    if token:
        req.add_header("Authorization", "Bearer %s" % token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, {"raw": raw}
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw)
            except json.JSONDecodeError:
                return e.code, {"raw": raw}
        except Exception:
            return e.code, {"raw": ""}
    except Exception as e:
        return -1, {"raw": str(e)[:200]}


def jwt_exp(t):
    """解析 JWT 的 exp（秒）；失败返回 None。"""
    try:
        p = str(t).split(".")[1]
        p += "=" * (-len(p) % 4)
        import base64
        return json.loads(base64.urlsafe_b64decode(p).decode(
            "utf-8", "replace")).get("exp")
    except Exception:
        return None


# ---------------------------------------------------------------------------
def refresh(rt):
    """用长效令牌换 accessToken。返回 (at, new_rt_or_None, err)。"""
    st, body = http(REFRESH_API, payload={}, method="POST", headers={
        "X-Refresh-Token": rt,
        "X-Auth-Refresh-Source": "plugin",
        "X-Domain": "copilot.tencent.com",
    })
    if st != 200 or not isinstance(body, dict) or body.get("code") != 0:
        return None, None, "刷新失败 HTTP %s / code=%s %s" % (
            st, (body or {}).get("code"), (body or {}).get("msg"))
    data = body.get("data") or {}
    at = data.get("accessToken") or ""
    if not at:
        return None, None, "刷新应答缺少 accessToken"
    return at, data.get("refreshToken"), None


def do_checkin(at):
    """查状态 → 今天没签才领。"""
    step = {"ok": False, "action": None}
    st, body = http(BILLING_BASE + STATUS_PATH, at, {})
    data = (body or {}).get("data") or {}
    step["status_http"] = st
    step["streak_days"] = data.get("streak_days")
    step["balance"] = data.get("total_credits") or data.get("balance")
    signed = bool(data.get("today_checked_in")) or str((body or {}).get("code")) == "10001"

    if st != 200:
        step["msg"] = "查询签到状态失败 HTTP %s" % st
        return step
    if signed:
        step.update(ok=True, action="skip_already_signed",
                    msg="今天已签到，跳过（不重复领取）")
        return step

    ck, cb = http(BILLING_BASE + CHECKIN_PATH, at, {})
    cb = cb or {}
    code, msg = str(cb.get("code", "")), cb.get("msg") or ""
    cd = cb.get("data") if isinstance(cb.get("data"), dict) else {}
    step["checkin_http"] = ck

    if code == "10001" or "已签到" in msg:
        step.update(ok=True, action="skip_already_signed", msg="接口返回已签到")
        return step
    if 200 <= ck < 300 and code in ("", "0", "200"):
        credit = cb.get("credit") or cd.get("credit") or cd.get("daily_credit")
        step.update(ok=True, action="checked_in", earned=credit,
                    streak_days=cb.get("streak_days") or cd.get("streak_days"),
                    balance=cd.get("total_credits") or step["balance"],
                    msg="领取成功 +%s 积分" % (credit if credit is not None else "?"))
        if cd.get("total_credits"):
            step["balance"] = cd["total_credits"]
        return step
    step["msg"] = "领取失败 HTTP %s / %s %s" % (ck, code, msg)
    return step


def do_travel(at, location_id=None):
    """查状态 → arrived 领 / idle 且未达上限才派（带 location_id）。"""
    step = {"ok": False, "action": None}
    st, body = http(TRAVEL_BASE + TRAVEL_STATUS, at, None, "GET")
    status = (body or {}).get("data") if st == 200 and (body or {}).get("code") == 0 else None
    if not isinstance(status, dict):
        step["msg"] = "查询旅行状态失败，已跳过写操作"
        return step

    state = status.get("state")
    step.update(state=state, state_text=STATE_TEXT.get(state, state),
                daily_limit_reached=status.get("daily_limit_reached"),
                reward_credit=status.get("reward_credit"))
    loc = status.get("location")
    step["location_name"] = loc.get("name") if isinstance(loc, dict) else None

    if state == "traveling":
        arrive, now = status.get("arrive_at"), status.get("server_now")
        if isinstance(arrive, int) and isinstance(now, int):
            step["remaining_seconds"] = max(0, arrive - now)
        step.update(ok=True, action="skip_traveling", msg="Buddy 旅行中，无需操作")
        return step

    if state == "arrived":
        cs, cbody = http(TRAVEL_BASE + TRAVEL_CLAIM, at, {})
        okc = cs == 200 and (cbody or {}).get("code") == 0
        step.update(ok=okc, action="claimed" if okc else "claim_failed",
                    msg=("已领取旅行奖励 +%s 积分"
                         % ((cbody or {}).get("data") or {}).get("reward_credit"))
                    if okc else "领取失败：%s" % ((cbody or {}).get("msg") or cs),
                    claim_http=cs)
        if not okc:
            return step
        st, body = http(TRAVEL_BASE + TRAVEL_STATUS, at, None, "GET")
        status = (body or {}).get("data") or status
        state = status.get("state")
        step["state"] = state
        step["daily_limit_reached"] = status.get("daily_limit_reached")

    if status.get("daily_limit_reached"):
        step.update(ok=True, action="skip_daily_limit", msg="今日派遣次数已用完")
        return step
    if state not in (None, "", "idle"):
        step.update(ok=True, action="skip_state", msg="状态 %s，不派遣" % state)
        return step

    _, cfg = http(TRAVEL_BASE + TRAVEL_CONFIG, at, None, "GET")
    locations = [l for l in (((cfg or {}).get("data") or {}).get("locations") or [])
                 if isinstance(l, dict) and l.get("id") is not None]
    step["available_locations"] = [{"id": l.get("id"), "name": l.get("name")}
                                   for l in locations]
    chosen = location_id
    if chosen is None:
        if not locations:
            step["msg"] = "未获取到可选地点，跳过派遣"
            return step
        chosen = random.choice([l["id"] for l in locations])

    ds, dbody = http(TRAVEL_BASE + TRAVEL_DEPART, at, {"location_id": chosen})
    okd = ds == 200 and (dbody or {}).get("code") == 0
    step.update(location_id=chosen, ok=okd,
                action="departed" if okd else "depart_failed",
                msg=("已派出 Buddy 前往【%s】"
                     % (((dbody or {}).get("data") or {}).get("location") or {}).get("name"))
                if okd else "派出失败：%s" % ((dbody or {}).get("msg") or ds),
                depart_http=ds)
    return step


def push_feishu(result):
    url = os.environ.get("FEISHU_WEBHOOK", "").strip()
    if not url:
        return {"skipped": True}
    # 令牌刷新失败等情况下 checkin/travel 不存在：用占位对象，避免 KeyError 崩溃
    ck = result.get("checkin") or {
        "ok": False, "msg": result.get("error", "未执行"),
        "streak_days": "-", "balance": "-"}
    tv = result.get("travel") or {
        "ok": False, "msg": "未执行（刷新失败或签到未成功）", "state_text": "-"}
    warn = result.get("token_warning")

    def block(label, ok, text):
        return "**%s %s**\n%s" % ("✅" if ok else "⚠️", label, text)

    els = [
        {"tag": "div", "text": {"tag": "lark_md", "content": block(
            "签到", ck.get("ok"),
            "%s｜连续 %s 天｜余额 %s" % (ck.get("msg", "-"),
                                    ck.get("streak_days", "-"),
                                    ck.get("balance", "-")))}},
        {"tag": "hr"},
        {"tag": "div", "text": {"tag": "lark_md", "content": block(
            "派猫猫", tv.get("ok"),
            "%s｜%s" % (tv.get("msg", "-"), tv.get("state_text", "-")))}},
    ]
    if warn:
        els += [{"tag": "hr"},
                {"tag": "div", "text": {"tag": "lark_md",
                                        "content": "🔑 **需要更新令牌**\n%s" % warn}}]
    els.append({"tag": "hr"})
    els.append({"tag": "div", "text": {"tag": "lark_md", "content":
                "**结论**：%s\n☁️ 云端执行 · %s" % (
                    "签到成功" if result["success"] else "签到未成功",
                    result["finished_at"])}})

    card = {"msg_type": "interactive", "card": {
        "header": {"title": {"tag": "plain_text",
                             "content": "WorkBuddy 每日签到 | %s" % result["date"]},
                   "template": "green" if result["success"] else "red"},
        "elements": els}}
    try:
        req = urllib.request.Request(
            url, data=json.dumps(card).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return {"sent": True, "http": resp.status}
    except Exception as e:
        return {"sent": False, "error": str(e)[:200]}


def main():
    argv = sys.argv[1:]
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    location_id = None
    if "--location" in argv:
        try:
            location_id = int(argv[argv.index("--location") + 1])
        except (ValueError, IndexError):
            pass

    rt = os.environ.get("WB_REFRESH_TOKEN", "").strip()
    now = datetime.now(TZ)
    result = {"date": now.strftime("%Y-%m-%d"),
              "finished_at": now.strftime("%Y-%m-%d %H:%M:%S"),
              "success": False}

    if not rt:
        result["error"] = "缺少环境变量 WB_REFRESH_TOKEN"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1

    # 令牌过期预警（长效令牌有效期 30 天，云端无法自动续）
    exp = jwt_exp(rt)
    if exp:
        days = (exp - int(time.time())) / 86400.0
        result["rt_days_left"] = round(days, 1)
        if days < RT_WARN_DAYS:
            result["token_warning"] = (
                "长效令牌将在 %.1f 天后过期（%s），请重新导出并更新 GitHub Secret "
                "WB_REFRESH_TOKEN" % (days, time.strftime(
                    "%Y-%m-%d", time.localtime(exp))))

    at, _new_rt, err = refresh(rt)
    if err:
        result["error"] = err
        result["hint"] = "长效令牌可能已过期或被撤销，请重新导出并更新 Secret"
    else:
        result["token"] = {"masked": mask(at)}
        result["checkin"] = do_checkin(at)
        result["travel"] = do_travel(at, location_id)
        result["success"] = bool(result["checkin"].get("ok"))

    result["feishu"] = push_feishu(result)
    # 输出里绝不带明文令牌
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
