#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 每日签到 + 派猫猫旅行（显式流程版）

流程严格按四步走，每步都先看状态再决定动不动手：

  签到
    ① GET  签到状态  → today_checked_in
    ② 仅当「今天还没签」才 POST 领取（已签直接跳过，绝不重复领）

  派猫猫
    ③ GET  旅行状态  → state / daily_limit_reached
    ④ state=arrived            → POST claim  领取旅行积分
       state=idle 且未达上限    → GET config 取地点 → POST depart（带 location_id）
       state=traveling         → 什么都不做

令牌：走 rt_auth 的「短期复用」策略 —— accessToken 未过期直接复用，
      过期或被判失效才用 refreshToken 续期，并自动重试一次。

用法：
    python daily_routine.py                 # 完整跑（签到 + 旅行）
    python daily_routine.py --check-only    # 只看状态，不做任何写操作
    python daily_routine.py --location 3    # 指定派往地点 id（不指定则随机）
    python daily_routine.py --no-travel     # 只签到
    python daily_routine.py --no-push       # 不推飞书
    python daily_routine.py --force-refresh # 强制换一次新令牌

依赖：本机已配置长效令牌（~/.workbuddy/checkin-rt.json）
      python scripts/rt_auth.py --export-rt --save
输出：结构化 JSON + 可选飞书卡片（FEISHU_WEBHOOK 环境变量）
"""

import base64
import json
import os
import random
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

# ---- Skill 的签到实现：接口路径、鉴权头、幂等判定全部复用官方脚本 ----
SKILL_SCRIPTS = r"C:\Users\Administrator\.workbuddy\skills" \
                r"\totorosir-workbuddy-checkin\scripts"
if SKILL_SCRIPTS not in sys.path:
    sys.path.insert(0, SKILL_SCRIPTS)

try:
    import rt_auth
    import workbuddy_checkin as wc
except ImportError as e:
    sys.stderr.write("无法加载签到 Skill 模块（%s）\n"
                     "请确认已安装 totorosir-workbuddy-checkin\n" % e)
    sys.exit(2)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

TZ = timezone(timedelta(hours=8))
TRAVEL_STATE_TEXT = {
    "idle": "空闲（可派遣）",
    "traveling": "旅行中",
    "arrived": "已到达，待领取",
}


# ---------------------------------------------------------------------------
# 令牌：短期复用 + 失效自动续期重试
# ---------------------------------------------------------------------------
def acquire_token(force=False):
    """取可用 accessToken。返回 (token, info_dict)。

    复用的令牌若被接口判失效，由调用方触发 force 重取。
    """
    rt = rt_auth.read_rt()
    if not rt:
        return None, {"err": "未配置长效令牌，先运行：python scripts/rt_auth.py "
                             "--export-rt --save"}
    acq = rt_auth._acquire_token(rt, force=force)
    if acq["err"]:
        return None, {"err": acq["err"]}
    return acq["at"], {"reused": acq["reused"], "rotated": acq["rotated"]}


# ---------------------------------------------------------------------------
# 步骤 1+2：签到（先查状态，今天没签才领）
# ---------------------------------------------------------------------------
def do_checkin(token, dry_run=False):
    """返回 (step_dict, need_refresh)。

    need_refresh=True 表示令牌疑似失效，调用方应换令牌后重试。
    """
    step = {"step": "checkin", "ok": False}
    base = rt_auth.BILLING_BASE

    st_code, st_body = wc.api_call(base, wc.STATUS_PATH, token)
    step["status_http"] = st_code

    data = st_body.get("data") if isinstance(st_body, dict) else None
    data = data if isinstance(data, dict) else {}
    today_signed = bool(data.get("today_checked_in")) or \
        str(st_body.get("code")) == "10001"
    step["today_checked_in"] = today_signed
    step["streak_days"] = data.get("streak_days")
    step["balance_before"] = data.get("total_credits") or data.get("balance")

    if st_code != 200 or (isinstance(st_body, dict)
                          and str(st_body.get("code")) not in ("0", "200", "")):
        step["msg"] = "查询签到状态失败：HTTP %s / %s" % (
            st_code, (st_body or {}).get("msg") or (st_body or {}).get("code"))
        # 401/403 之类说明令牌有问题
        step["_need_refresh"] = st_code in (401, 403)
        return step, step["_need_refresh"]

    if today_signed:
        step.update(ok=True, action="skip_already_signed",
                    msg="今天已签到，跳过（不重复领取）",
                    balance=step["balance_before"])
        return step, False

    if dry_run:
        step.update(ok=True, action="would_checkin",
                    msg="今天尚未签到（--check-only 模式，未领取）")
        return step, False

    # ---- 今天还没签 → 领取 ----
    ck_code, ck_body = wc.api_call(base, wc.CHECKIN_PATH, token)
    step["checkin_http"] = ck_code
    ck_data = ck_body.get("data") if isinstance(ck_body, dict) else {}
    ck_data = ck_data if isinstance(ck_data, dict) else {}
    msg = (ck_body or {}).get("msg") or ""
    code = str((ck_body or {}).get("code", ""))

    if code == "10001" or "已签到" in msg:
        step.update(ok=True, action="skip_already_signed",
                    msg="接口返回已签到（幂等保护）")
        return step, False

    if 200 <= ck_code < 300 and code in ("", "0", "200"):
        credit = (ck_body.get("credit") or ck_data.get("credit")
                  or ck_data.get("daily_credit") or ck_data.get("today_credit"))
        step.update(ok=True, action="checked_in", earned=credit,
                    streak_days=ck_body.get("streak_days")
                    or ck_data.get("streak_days"),
                    balance=wc._extract_balance(ck_body) or step["balance_before"],
                    msg="领取成功 +%s 积分" % (credit if credit is not None else "?"))
        return step, False

    step["msg"] = "领取失败：HTTP %s / %s %s" % (ck_code, code, msg)
    step["_need_refresh"] = ck_code in (401, 403)
    return step, step["_need_refresh"]


# ---------------------------------------------------------------------------
# 步骤 3+4：派猫猫（先查状态，到达就领、空闲且未达上限才派）
# ---------------------------------------------------------------------------
def do_travel(token, location_id=None, dry_run=False):
    """返回 (step_dict, need_refresh)。旅行失败不影响签到结论。"""
    step = {"step": "travel", "ok": False}

    status = wc._travel_get(token, wc.TRAVEL_STATUS_PATH)
    if status is None:
        step["msg"] = "查询旅行状态失败，已跳过全部写操作"
        step["_need_refresh"] = True   # 可能是令牌失效，交给调用方判断
        return step, True

    state = status.get("state")
    step["state"] = state
    step["state_text"] = TRAVEL_STATE_TEXT.get(state, state)
    step["daily_limit_reached"] = status.get("daily_limit_reached")
    loc = status.get("location")
    step["location_name"] = loc.get("name") if isinstance(loc, dict) else None
    step["reward_credit"] = status.get("reward_credit")

    if state == "traveling":
        arrive, now = status.get("arrive_at"), status.get("server_now")
        if isinstance(arrive, int) and isinstance(now, int):
            step["remaining_seconds"] = max(0, arrive - now)
        step.update(ok=True, action="skip_traveling",
                    msg="Buddy 正在旅行中，无需操作")
        return step, False

    # ---- 已到达 → 先领积分 ----
    if state == "arrived":
        if dry_run:
            step.update(ok=True, action="would_claim",
                        msg="已到达，可领 %s 积分（--check-only 未领取）"
                            % step["reward_credit"])
            return step, False
        res = wc.travel_claim(token)
        step["claim"] = res
        step["ok"] = bool(res.get("success"))
        step["action"] = res.get("action")
        step["msg"] = res.get("message")
        if not res.get("success"):
            return step, str(res.get("code")) in ("401", "403") or \
                str(res.get("message", "")).find("401") >= 0
        # 领完重新拉一次状态，才能判断能否继续派遣
        fresh = wc._travel_get(token, wc.TRAVEL_STATUS_PATH)
        if isinstance(fresh, dict):
            status = fresh
            state = status.get("state")
            step["state"] = state
            step["daily_limit_reached"] = status.get("daily_limit_reached")

    # ---- 空闲 → 判断上限 → 派出（带 location_id）----
    if status.get("daily_limit_reached"):
        step.update(ok=True, action="skip_daily_limit",
                    msg="今日派遣次数已用完，跳过派遣")
        return step, False

    if state not in (None, "", "idle"):
        step.update(ok=True, action="skip_state",
                    msg="当前状态 %s，不执行派遣" % state)
        return step, False

    config = wc._travel_get(token, wc.TRAVEL_CONFIG_PATH) or {}
    locations = [l for l in (config.get("locations") or [])
                 if isinstance(l, dict) and l.get("id") is not None]
    step["available_locations"] = [{"id": l.get("id"), "name": l.get("name")}
                                   for l in locations]

    chosen = location_id
    if chosen is None:
        if not locations:
            step["msg"] = "未能获取可选地点列表，跳过派遣"
            return step, False
        chosen = random.choice([l["id"] for l in locations])

    if dry_run:
        step.update(ok=True, action="would_depart", location_id=chosen,
                    msg="空闲可派遣（--check-only 未派出）")
        return step, False

    res = wc.travel_depart(token, chosen, locations)
    step["depart"] = res
    step["location_id"] = chosen
    step["ok"] = bool(res.get("success"))
    step["action"] = res.get("action")
    step["msg"] = res.get("message")
    return step, False


# ---------------------------------------------------------------------------
# 飞书推送
# ---------------------------------------------------------------------------
def push_feishu(result):
    url = os.environ.get("FEISHU_WEBHOOK", "").strip()
    if not url:
        return {"skipped": True, "reason": "未配置 FEISHU_WEBHOOK"}
    ck, tv = result["checkin"], result["travel"]

    def line(label, ok, text):
        return "**%s %s**\n%s" % ("✅" if ok else "⚠️", label, text)

    elements = [
        {"tag": "div", "text": {"tag": "lark_md", "content": line(
            "签到", ck.get("ok"),
            "%s｜连续 %s 天｜余额 %s" % (ck.get("msg", "-"),
                                    ck.get("streak_days", "-"),
                                    ck.get("balance", "-")))}},
        {"tag": "hr"},
        {"tag": "div", "text": {"tag": "lark_md", "content": line(
            "派猫猫", tv.get("ok"),
            "%s｜状态 %s%s" % (tv.get("msg", "-"),
                              tv.get("state_text", "-"),
                              "｜地点 %s" % tv.get("location_name")
                              if tv.get("location_name") else ""))}},
        {"tag": "hr"},
        {"tag": "div", "text": {"tag": "lark_md", "content":
            "**结论**：%s\n🕐 %s" % (
                "签到成功" if result["success"] else "签到未成功",
                result["finished_at"])}},
    ]
    card = {"msg_type": "interactive", "card": {
        "header": {"title": {"tag": "plain_text",
                             "content": "WorkBuddy 每日签到 | %s" % result["date"]},
                   "template": "green" if result["success"] else "red"},
        "elements": elements}}

    req = urllib.request.Request(url, data=json.dumps(card).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return {"sent": True, "http": resp.status,
                    "resp": resp.read().decode("utf-8", "replace")[:200]}
    except Exception as e:
        return {"sent": False, "error": str(e)[:200]}


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main():
    argv = sys.argv[1:]
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0

    dry_run = "--check-only" in argv or "--dry-run" in argv
    no_travel = "--no-travel" in argv
    no_push = "--no-push" in argv
    force = "--force-refresh" in argv
    verbose = "--verbose" in argv or "-v" in argv

    location_id = None
    if "--location" in argv:
        try:
            location_id = int(argv[argv.index("--location") + 1])
        except (ValueError, IndexError):
            sys.stderr.write("--location 需为整数地点 id，已忽略\n")

    now = datetime.now(TZ)
    result = {
        "date": now.strftime("%Y-%m-%d"),
        "finished_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "dry_run": dry_run,
        "success": False,
    }

    # ---- 取令牌（短期复用）----
    token, tinfo = acquire_token(force=force)
    if not token:
        result["error"] = tinfo["err"]
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    result["token"] = {"reused": tinfo["reused"], "rotated": tinfo["rotated"],
                       "masked": wc.mask_token(token)}

    # ---- 签到 ----
    ck, need_refresh = do_checkin(token, dry_run=dry_run)
    if need_refresh and tinfo["reused"]:
        # 复用的令牌失效 → 强制续期后重试一次
        token2, tinfo2 = acquire_token(force=True)
        if token2:
            token = token2
            result["token"] = {"reused": False, "rotated": True,
                               "retried": True,
                               "masked": wc.mask_token(token)}
            ck, _ = do_checkin(token, dry_run=dry_run)
    result["checkin"] = ck
    result["checkin"].pop("_need_refresh", None)

    # ---- 旅行（失败不影响签到结论）----
    if no_travel:
        result["travel"] = {"step": "travel", "skipped": True}
    else:
        tv, tv_need = do_travel(token, location_id=location_id, dry_run=dry_run)
        if tv_need and result["token"].get("reused"):
            token2, tinfo2 = acquire_token(force=True)
            if token2:
                token = token2
                result["token"] = {"reused": False, "rotated": True,
                                   "retried": True,
                                   "masked": wc.mask_token(token)}
                tv, _ = do_travel(token, location_id=location_id,
                                  dry_run=dry_run)
        tv.pop("_need_refresh", None)
        result["travel"] = tv

    # ---- 结论：只看签到 ----
    result["success"] = bool(ck.get("ok"))
    if not no_push and not dry_run:
        result["feishu"] = push_feishu(result)

    if verbose:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        brief = {k: v for k, v in result.items() if k != "checkin"}
        print(json.dumps(brief, ensure_ascii=False, indent=2))
        print("checkin.action = %s | %s" % (ck.get("action"), ck.get("msg")))

    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
