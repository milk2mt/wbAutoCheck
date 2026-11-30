#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 长效令牌 → 本机 + GitHub Secret 自动导出脚本
========================================================

做什么（按顺序，任一步失败都明确报错，不盲目继续）：
  ① 从 WorkBuddy 登录态解密出长效令牌（refresh token）
     —— 复用签到 Skill 的「通道 A」解密能力（AES-256-GCM，密钥在
        本机可自动定位），无需任何手工 DevTools 操作。
  ② 用该令牌调一次刷新接口，确认它真的有效（避免把坏令牌写进 Secret）。
  ③ 保存到本机 ~/.workbuddy/checkin-rt.json（让 daily_routine.py 可用）。
  ④ 写入 GitHub Actions Secret（默认 WB_REFRESH_TOKEN / milk2mt/wbAutoCheck）：
       - 优先用 gh CLI：gh secret set
       - 否则用 GitHub REST API + libsodium 密封（需 PyNaCl）
       - 令牌来源：环境变量 GH_TOKEN/GITHUB_TOKEN → gh auth token
         → git 凭据管理器（Git Credential Manager）

用法：
    python scripts/export_token_to_github.py                 # 一键续期：健康则跳过，临近到期才续
    python scripts/export_token_to_github.py --force         # 强制续期（忽略剩余天数，总是重导）
    python scripts/export_token_to_github.py --threshold 10  # 剩余 ≤10 天才续（默认 7）
    python scripts/export_token_to_github.py --repo OWNER/REPO
    python scripts/export_token_to_github.py --secret WB_REFRESH_TOKEN
    python scripts/export_token_to_github.py --no-save-local   # 不写本机文件
    python scripts/export_token_to_github.py --no-github       # 只导出本机
    python scripts/export_token_to_github.py --dry-run         # 只解密+校验，不落盘不写 Secret

一键续期逻辑（默认模式）：
  ① 读本机 checkin-rt.json 的当前令牌
  ② 用刷新接口实测是否有效 + 看剩余天数
  ③ 健康且剩余天数 > 阈值（默认 7 天）→ 跳过，输出 action=skip_no_renew
  ④ 失效或剩余 ≤ 阈值 → 自动走「解密→校验→写本机→写 GitHub Secret」全流程

依赖：
  - 签到 Skill（totorosir-workbuddy-checkin）已安装（解密能力）
  - 写 GitHub Secret 走 API 时需要 PyNaCl：pip install pynacl
  - GitHub 令牌：见上面「令牌来源」

输出：结构化 JSON；退出码 0=成功/无需续期，1=失败。
"""

import base64
import json
import os
import subprocess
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

# ---- 默认值（可用 --repo / --secret 覆盖）----
DEFAULT_REPO = "milk2mt/wbAutoCheck"
DEFAULT_SECRET = "WB_REFRESH_TOKEN"

RT_FILE = os.path.join(os.path.expanduser("~"), ".workbuddy", "checkin-rt.json")

# ---- 签到 Skill 的脚本目录（解密能力所在）----
SKILL_SCRIPTS = os.path.join(
    os.path.expanduser("~"), ".workbuddy", "skills",
    "totorosir-workbuddy-checkin", "scripts")

REFRESH_API = "https://copilot.tencent.com/v2/plugin/auth/token/refresh"
GH_API = "https://api.github.com"


def log(*a):
    print(*a, file=sys.stderr)


def mask(t, keep=6, tail=4):
    if not t or len(t) <= keep + tail:
        return t or "<empty>"
    return "%s...%s" % (t[:keep], t[-tail:])


def jwt_exp(t):
    try:
        p = str(t).split(".")[1]
        p += "=" * (-len(p) % 4)
        return json.loads(base64.urlsafe_b64decode(p).decode(
            "utf-8", "replace")).get("exp")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# ① 解密长效令牌（复用 Skill 的通道 A 能力）
# ---------------------------------------------------------------------------
def import_decryptor():
    """导入 workbuddy_checkin，返回其模块。"""
    if SKILL_SCRIPTS not in sys.path:
        sys.path.insert(0, SKILL_SCRIPTS)
    try:
        import workbuddy_checkin as wc
        return wc
    except ImportError as e:
        raise RuntimeError(
            "无法加载签到 Skill 的 workbuddy_checkin 模块（%s）。\n"
            "请确认已安装 totorosir-workbuddy-checkin，或设置环境变量\n"
            "WB_SKILL_SCRIPTS 指向其 scripts 目录。" % e)


def extract_refresh_token(wc):
    """从候选登录态解密 refreshToken。返回 (rt, auth_path)。"""
    errors = []
    for p in wc._auth_candidates():
        if not os.path.isfile(p):
            continue
        try:
            with open(p, "r", encoding="utf-8") as f:
                auth = json.load(f).get("auth", {})
            raw = auth.get("refreshToken")
            if raw is None:
                errors.append((p, "缺少 refreshToken 字段"))
                continue
            rt = wc.decrypt_access_token_field(raw)
            if not rt:
                errors.append((p, "解密结果为空"))
                continue
            return rt, p
        except Exception as e:
            errors.append((p, str(e)[:160]))
    raise RuntimeError(
        "所有候选登录态均无法解密长效令牌（共 %d 个）：\n" % len(errors)
        + "\n".join("  - %s: %s" % (pp, ee) for pp, ee in errors)
        + "\n请确认 WorkBuddy 客户端已登录且以同一 Windows 用户运行本脚本。")


# ---------------------------------------------------------------------------
# ② 校验令牌有效性（调刷新接口）
# ---------------------------------------------------------------------------
def verify_refresh(rt):
    """用长效令牌换一次 accessToken。返回 (ok, info)。"""
    req = urllib.request.Request(REFRESH_API, data=b"{}", method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "WorkBuddy-Token-Export/1.0")
    req.add_header("X-Refresh-Token", rt)
    req.add_header("X-Auth-Refresh-Source", "plugin")
    req.add_header("X-Domain", "copilot.tencent.com")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            body = {"code": -1, "msg": "HTTP %s" % e.code}
    except Exception as e:
        return False, {"error": str(e)[:200]}
    if body.get("code") != 0 or not isinstance(body.get("data"), dict):
        return False, {"code": body.get("code"), "msg": body.get("msg")}
    return True, {"access_token_masked": mask(body["data"].get("accessToken") or "")}


# ---------------------------------------------------------------------------
# ③ 保存本机
# ---------------------------------------------------------------------------
def save_local(rt):
    os.makedirs(os.path.dirname(RT_FILE), exist_ok=True)
    data = {"v": 2, "rt": rt, "source": "export",
            "saved_at": int(time.time()), "version": "3.1.7"}
    tmp = RT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, RT_FILE)
    return RT_FILE


# ---------------------------------------------------------------------------
# ④ GitHub 令牌解析
# ---------------------------------------------------------------------------
def resolve_gh_token():
    """返回 GitHub 令牌字符串；找不到返回 None。"""
    for env in ("GH_TOKEN", "GITHUB_TOKEN"):
        v = os.environ.get(env, "").strip()
        if v:
            return v, "环境变量 %s" % env
    # gh auth token
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True,
                             text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip(), "gh auth token"
    except Exception:
        pass
    # git 凭据管理器
    try:
        proc = subprocess.run(["git", "credential", "fill"],
                              input="protocol=https\nhost=github.com\n",
                              capture_output=True, text=True, timeout=10)
        for line in proc.stdout.splitlines():
            if line.startswith("password="):
                return line.split("=", 1)[1], "git 凭据管理器"
    except Exception:
        pass
    return None, None


def gh_api(token, method, path, payload=None):
    req = urllib.request.Request(GH_API + path, method=method)
    req.add_header("Authorization", "Bearer %s" % token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "WorkBuddy-Token-Export/1.0")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if payload is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(payload).encode("utf-8")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"message": raw[:300]}


def set_secret_via_api(token, repo, secret_name, value):
    """GitHub REST API + libsodium 密封写 Secret。返回 (ok, msg)。"""
    try:
        from nacl.public import PublicKey, SealedBox
    except ImportError:
        return False, ("缺少 PyNaCl，无法用 API 加密写 Secret。\n"
                       "请先运行：pip install pynacl\n"
                       "或用 gh CLI：gh secret set %s --repo %s" %
                       (secret_name, repo))
    st, pub = gh_api(token, "GET",
                     "/repos/%s/actions/secrets/public-key" % repo)
    if st != 200:
        return False, "获取 public-key 失败 HTTP %s：%s" % (st, pub.get("message", pub))
    key_id = pub.get("key_id")
    pub_b64 = pub.get("key")
    if not key_id or not pub_b64:
        return False, "public-key 应答缺少 key_id/key"
    try:
        box = SealedBox(PublicKey(base64.b64decode(pub_b64)))
        encrypted = box.encrypt(value.encode("utf-8"))
        enc_b64 = base64.b64encode(encrypted).decode("ascii")
    except Exception as e:
        return False, "密封失败：%s" % str(e)[:160]
    st, res = gh_api(token, "PUT",
                     "/repos/%s/actions/secrets/%s" % (repo, secret_name),
                     {"encrypted_value": enc_b64, "key_id": key_id})
    if st in (201, 204):
        return True, "已写入 GitHub Secret（HTTP %s）" % st
    return False, "写入失败 HTTP %s：%s" % (st, res.get("message", res))


def set_secret_via_gh(repo, secret_name, value):
    """gh CLI 路径。返回 (ok, msg)。"""
    try:
        proc = subprocess.run(
            ["gh", "secret", "set", secret_name, "--repo", repo,
             "--body", value],
            capture_output=True, text=True, timeout=30)
    except Exception as e:
        return False, "gh 调用失败：%s" % str(e)[:160]
    if proc.returncode == 0:
        return True, "已写入 GitHub Secret（gh secret set）"
    return False, "gh secret set 失败：%s" % (proc.stderr or proc.stdout)[:300]


# ---------------------------------------------------------------------------
# 一键续期：检查是否需要续
# ---------------------------------------------------------------------------
def read_local_rt():
    """读本机 checkin-rt.json 的 rt；无则 None。"""
    try:
        with open(RT_FILE, "r", encoding="utf-8") as f:
            return (json.load(f) or {}).get("rt") or None
    except Exception:
        return None


def auto_check(local_rt, threshold):
    """判断是否需要续期。返回 (needs_renew, info)。

    判据：刷新接口实测有效 且 剩余天数 > threshold → 不续；
    其余（无令牌 / 实测失效 / 剩余不足）→ 续。
    """
    if not local_rt:
        return True, {"reason": "本机未配置长效令牌（checkin-rt.json 不存在或为空）"}
    exp = jwt_exp(local_rt)
    days = (exp - int(time.time())) / 86400.0 if exp else None
    ok_v, _ = verify_refresh(local_rt)   # 实测为准，避免只看 exp
    if ok_v and days is not None and days > threshold:
        return False, {"days_left": round(days, 1), "verified": True}
    reasons = []
    if not ok_v:
        reasons.append("令牌已失效/被拒")
    if days is not None and days <= threshold:
        reasons.append("剩余 %.1f 天（≤ 阈值 %d 天）" % (days, threshold))
    if not reasons:
        reasons.append("剩余天数未知")
    return True, {"reason": "；".join(reasons), "verified": ok_v,
                  "days_left": round(days, 1) if days is not None else None}


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main():
    argv = sys.argv[1:]
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0

    repo = DEFAULT_REPO
    secret_name = DEFAULT_SECRET
    save_local_ok = "--no-save-local" not in argv
    do_github = "--no-github" not in argv
    dry_run = "--dry-run" in argv
    force = "--force" in argv
    threshold = 7
    if "--threshold" in argv:
        try:
            threshold = max(1, int(argv[argv.index("--threshold") + 1]))
        except (ValueError, IndexError):
            pass

    if "--repo" in argv:
        i = argv.index("--repo")
        if i + 1 < len(argv):
            repo = argv[i + 1]
    if "--secret" in argv:
        i = argv.index("--secret")
        if i + 1 < len(argv):
            secret_name = argv[i + 1]

    now = datetime.now(TZ)
    result = {
        "date": now.strftime("%Y-%m-%d"),
        "finished_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "dry_run": dry_run,
        "ok": False,
    }

    # ---- 一键续期：先判断是否需要续（默认模式；--force 或 --dry-run 跳过判断）----
    auto = (not force) and (not dry_run)
    if auto:
        local_rt = read_local_rt()
        needs, auto_info = auto_check(local_rt, threshold)
        result["auto_check"] = auto_info
        if not needs:
            result.update(ok=True, action="skip_no_renew",
                          note="令牌健康（剩余 %.1f 天，实测有效），无需续期"
                               % auto_info["days_left"])
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        result["action"] = "renew"
        log("[续期] %s" % auto_info.get("reason"))

    # ---- ① 解密 ----
    try:
        wc = import_decryptor()
        rt, auth_path = extract_refresh_token(wc)
    except Exception as e:
        result["error"] = "解密长效令牌失败：%s" % e
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    exp = jwt_exp(rt)
    result["refresh_token"] = {"masked": mask(rt), "length": len(rt)}
    if exp:
        days = (exp - int(time.time())) / 86400.0
        result["refresh_token"]["expires_at"] = time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(exp))
        result["refresh_token"]["days_left"] = round(days, 1)
        if days < threshold:
            result["refresh_token"]["warning"] = (
                "登录态令牌剩余不足 %d 天（%.1f 天），请尽快重新登录 "
                "WorkBuddy 以刷新登录态，否则下次续期将无新令牌可取"
                % (threshold, days))
    result["auth_path"] = auth_path
    log("[ok] 解密成功：%s（%s）" % (mask(rt), auth_path))

    if dry_run:
        result["ok"] = True
        result["note"] = "--dry-run：已完成解密与展示，未落盘、未写 Secret"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    # ---- ② 校验有效性 ----
    ok_v, info_v = verify_refresh(rt)
    if not ok_v:
        result["error"] = "令牌校验失败（%s）——不写入，请重新登录 WorkBuddy" % (
            info_v.get("msg") or info_v.get("error"))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    result["verified"] = True
    log("[ok] 令牌有效，刷新接口正常（accessToken=%s）"
        % info_v.get("access_token_masked"))

    # ---- ③ 保存本机 ----
    if save_local_ok:
        try:
            p = save_local(rt)
            result["local_saved"] = {"path": p,
                                     "note": "已写回本机，daily_routine.py 可用"}
            log("[ok] 已保存本机：%s" % p)
        except Exception as e:
            result["local_saved"] = {"path": RT_FILE, "error": str(e)[:160]}
            log("[warn] 保存本机失败：%s" % e)

    # ---- ④ 写 GitHub Secret ----
    if do_github:
        token, token_src = resolve_gh_token()
        if not token:
            result["github"] = {
                "ok": False,
                "error": "未找到 GitHub 令牌（检查 GH_TOKEN/GITHUB_TOKEN、"
                         "gh auth status、或 git 凭据管理器）"}
            log("[warn] 未找到 GitHub 令牌，跳过写 Secret")
        else:
            gh = {"repo": repo, "secret": secret_name, "token_source": token_src}
            # 优先 gh CLI，其次 REST API
            use_api = True
            try:
                r = subprocess.run(["gh", "--version"], capture_output=True,
                                   text=True, timeout=10)
                if r.returncode == 0:
                    ok, msg = set_secret_via_gh(repo, secret_name, rt)
                    gh.update(ok=ok, msg=msg)
                    use_api = False
            except Exception:
                pass
            if use_api:
                ok, msg = set_secret_via_api(token, repo, secret_name, rt)
                gh.update(ok=ok, msg=msg)
            result["github"] = gh
            log("[%s] GitHub Secret：%s" % ("ok" if gh.get("ok") else "warn",
                                            gh.get("msg")))

    # ---- 结论 ----
    result["ok"] = bool(
        result.get("local_saved", {}).get("path")
        or (result.get("github") or {}).get("ok"))
    result["summary"] = (
        "本机已保存" if result.get("local_saved", {}).get("path") else "本机未保存"
    ) + "；GitHub Secret " + ("已更新" if (result.get("github") or {}).get("ok")
                              else "未更新/失败")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
