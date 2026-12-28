#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 每日签到 + 派猫猫旅行 · 云端版（GitHub Actions / 任意 CI）

零依赖：仅 Python 标准库；无本机登录态，长效令牌从环境变量 WB_REFRESH_TOKEN（GitHub Secret）读取。
接口均以本机实测请求为准（2026-12-28 验证）：
  ① POST https://copilot.tencent.com/v2/plugin/auth/token/refresh   X-Refresh-Token → accessToken
  ② POST https://www.workbuddy.cn/v2/billing/meter/checkin-activity-status  查签到状态
  ③ POST https://www.workbuddy.cn/v2/billing/meter/daily-checkin            仅未签时领取
  ④ GET  https://www.workbuddy.cn/activity/growth/buddy/travel/status       查旅行状态
  ⑤ POST https://www.workbuddy.cn/activity/growth/buddy/travel/claim        已到达先领奖励
  ⑥ GET  https://www.workbuddy.cn/activity/growth/buddy/travel/config       取可选地点
  ⑦ POST https://www.workbuddy.cn/activity/growth/buddy/travel/depart       空闲且未达上限才派

环境变量：
  WB_REFRESH_TOKEN  必填  长效令牌（GitHub Secret）
  FEISHU_WEBHOOK    选填  飞书机器人 webhook（GitHub Secret）

用法：
  python scripts/cloud_checkin.py [--location ID] [--raw] [--no-push]

退出码：0 = 签到成功（含"今天已签"），1 = 签到失败。旅行失败不影响退出码。
"""

import base64
import json
import os
import random
import re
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

# ---- 实测接口 ----
REFRESH_API = "https://copilot.tencent.com/v2/plugin/auth/token/refresh"
BILLING_BASE = "https://www.workbuddy.cn/v2"
STATUS_PATH = "/billing/meter/checkin-activity-status"
CHECKIN_PATH = "/billing/meter/daily-checkin"

TRAVEL_BASE = "https://www.workbuddy.cn"
TRAVEL_STATUS = "/activity/growth/buddy/travel/status"
TRAVEL_CONFIG = "/activity/growth/buddy/travel/config"
TRAVEL_CLAIM = "/activity/growth/buddy/travel/claim"
TRAVEL_DEPART = "/activity/growth/buddy/travel/depart"

STATE_TEXT = {"idle": "空闲", "traveling": "旅行中", "arrived": "已到达"}
RT_WARN_DAYS = 7
TOKEN_RE = re.compile(r"eyJ[A-Za-z0-9_-]{20,}")


def sanitize(obj):
    """兜底脱敏：任何漏出的 JWT 形态字符串都打码。"""
    if isinstance(obj, str):
        return TOKEN_RE.sub("***TOKEN***", obj)
    if isinstance(obj, dict):
        return {k: sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize(v) for v in obj]
    return obj


def mask(t):
    return (t[:6] + "..." + t[-4:]) if t and len(t) > 12 else "<empty>"


def jwt_claim(t, name):
    """从 JWT payload 读取非敏感声明（如 exp、sub），失败返回 None。"""
    try:
        p = str(t).split(".")[1]
        p += "=" * (-len(p) % 4)
        return json.loads(base64.urlsafe_b64decode(p).decode("utf-8", "replace")).get(name)
    except Exception:
        return None


def http(url, token=None, payload=None, method="POST", headers=None):
    data = None if (method == "GET" and payload is None) \
        else json.dumps(payload if payload is not None else {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "WorkBuddy-Cloud-Checkin/1.0")
    if token:
        req.add_header("Authorization", "Bearer %s" % token)
        uid = jwt_claim(token, "sub")
        if uid:
            req.add_header("X-User-Id", uid)
        req.add_header("X-Product-Code", "workbuddy")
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


def refresh(rt):
    """用长效令牌换 accessToken。"""
    st, body = http(REFRESH_API, payload={}, method="POST", headers={
        "X-Refresh-Token": rt,
        "X-Auth-Refresh-Source": "plugin",
        "X-Domain": "copilot.tencent.com",
    })
    if st != 200 or not isinstance(body, dict) or body.get("code") != 0:
        return None, "刷新失败 HTTP %s / code=%s %s" % (
            st, (body or {}).get("code"), (body or {}).get("msg"))
    data = body.get("data") or {}
    at = data.get("accessToken") or ""
    if not at:
        return None, "刷新应答缺少 accessToken"
    return at, None


def do_checkin(at, raw=None):
    """查状态 → 今天没签才领。"""
    step = {"ok": False, "action": None}
    st, body = http(BILLING_BASE + STATUS_PATH, at, {})
    if raw is not None:
        raw["checkin_status"] = {"http": st, "body": body}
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
    if raw is not None:
        raw["daily_checkin"] = {"http": ck, "body": cb}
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
        return step
    step["msg"] = "领取失败 HTTP %s / %s %s" % (ck, code, msg)
    return step


def do_travel(at, location_id=None, raw=None):
    """查状态 → arrived 先 claim → idle 且未达上限才 depart。"""
    step = {"ok": False, "action": None}
    st, body = http(TRAVEL_BASE + TRAVEL_STATUS, at, None, "GET")
    if raw is not None:
        raw["travel_status"] = {"http": st, "body": body}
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
        if isinstance(arrive, int) and isinstance(now, int) and arrive > 0:
            step["remaining_seconds"] = max(0, arrive - now)
        step.update(ok=True, action="skip_traveling", msg="Buddy 旅行中，无需操作")
        return step

    if state == "arrived":
        # 实测 claim 接受 {"record_id": ...}，也兼容客户端的空 body 调用
        payloads = [{"record_id": status["record_id"]}] if status.get("record_id") else []
        payloads.append({})
        okc, cbody = False, {}
        for i, payload in enumerate(payloads):
            cs, cbody = http(TRAVEL_BASE + TRAVEL_CLAIM, at, payload)
            if raw is not None:
                raw["travel_claim" + ("" if i == 0 else "_fallback")] = {"http": cs, "body": cbody}
            okc = cs == 200 and (cbody or {}).get("code") == 0
            if okc:
                break
        step["claim_http"] = cs if payloads else None
        step.update(ok=okc, action="claimed" if okc else "claim_failed",
                    msg=("已领取旅行奖励 +%s 积分" % ((cbody or {}).get("data") or {}).get("reward_credit"))
                    if okc else "领取失败：%s" % ((cbody or {}).get("msg") or cs))
        if not okc:
            return step
        # 领完重新拉状态，才能判断能否继续派遣
        st, body = http(TRAVEL_BASE + TRAVEL_STATUS, at, None, "GET")
        if raw is not None:
            raw["travel_status_after_claim"] = {"http": st, "body": body}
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

    cs, cfg = http(TRAVEL_BASE + TRAVEL_CONFIG, at, None, "GET")
    if raw is not None:
        raw["travel_config"] = {"http": cs, "body": cfg}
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
    if raw is not None:
        raw["travel_depart"] = {"http": ds, "body": dbody}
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
        return {"skipped": True, "reason": "未配置 FEISHU_WEBHOOK"}
    ck = result.get("checkin") or {
        "ok": False, "msg": result.get("error", "未执行"),
        "streak_days": "-", "balance": "-"}
    tv = result.get("travel") or {
        "ok": False, "msg": "未执行（刷新失败）", "state_text": "-"}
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
            "%s｜状态 %s" % (tv.get("msg", "-"), tv.get("state_text", "-")))}},
    ]
    if warn:
        els += [{"tag": "hr"},
                {"tag": "div", "text": {"tag": "lark_md",
                                        "content": "🔑 **需要更新令牌**\n%s" % warn}}]
    els.append({"tag": "hr"})
    els.append({"tag": "div", "text": {"tag": "lark_md", "content":
                "**结论**：%s（仅以签到为准）\n☁️ 云端执行 · %s" % (
                    "签到成功" if result["success"] else "签到未成功",
                    result["finished_at"])}})

    card = {"msg_type": "interactive", "card": {
        "header": {"title": {"tag": "plain_text",
                             "content": "Buddy 加油站 | %s" % result["date"]},
                   "template": "green" if result["success"] else "red"},
        "elements": els}}
    try:
        req = urllib.request.Request(
            url, data=json.dumps(card).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return {"sent": True, "http": resp.status,
                    "resp": resp.read().decode("utf-8", "replace")[:200]}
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
    raw = {} if "--raw" in argv else None

    if not rt:
        result["error"] = "缺少环境变量 WB_REFRESH_TOKEN"
        print(json.dumps(sanitize(result), ensure_ascii=False, indent=2))
        return 1

    exp = jwt_claim(rt, "exp")
    if exp:
        days = (exp - int(time.time())) / 86400.0
        result["rt_days_left"] = round(days, 1)
        if days < RT_WARN_DAYS:
            result["token_warning"] = (
                "长效令牌将在 %.1f 天后过期（%s），请重新运行刷新脚本并更新 Secret "
                "WB_REFRESH_TOKEN" % (days, time.strftime(
                    "%Y-%m-%d", time.localtime(exp))))

    at, err = refresh(rt)
    if err:
        result["error"] = err
        result["hint"] = "长效令牌可能已过期或被撤销，请重新运行本机 refresh_token.py"
    else:
        result["token"] = {"masked": mask(at)}
        result["checkin"] = do_checkin(at, raw)
        result["travel"] = do_travel(at, location_id, raw)
        result["success"] = bool(result["checkin"].get("ok"))

    if "--no-push" not in argv:
        result["feishu"] = push_feishu(result)
    if raw is not None:
        result["raw"] = raw

    # 输出里绝不带明文令牌
    print(json.dumps(sanitize(result), ensure_ascii=False, indent=2))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
