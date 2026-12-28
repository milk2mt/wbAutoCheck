#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本机登录态 → GitHub Actions Secret 刷新脚本
=========================================
只在本地运行：从本机 WorkBuddy 登录态解出长效令牌（refreshToken），校验有效后写入仓库 Secret，
云端 Actions 仅从 Secret 读取，不接触本机登录态。明文令牌不落盘、不进仓库、不进日志。

用法：
    python scripts/refresh_token.py                 # 刷新并写入 WB_REFRESH_TOKEN
    python scripts/refresh_token.py --dry-run       # 仅解密+校验，不写 Secret
    python scripts/refresh_token.py --repo OWNER/REPO
    python scripts/refresh_token.py --secret WB_REFRESH_TOKEN

解释器：自动通过 shutil.which 动态查找 node / gh / python，不写死版本号。
依赖：node（解密助手，零 npm 依赖）；写 Secrets 走 REST API 时需 pynacl（pip install pynacl）。
"""

import base64
import json
import os
import shutil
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
DEFAULT_REPO = "milk2mt/wbAutoCheck"
DEFAULT_SECRET = "WB_REFRESH_TOKEN"
REFRESH_API = "https://copilot.tencent.com/v2/plugin/auth/token/refresh"
GH_API = "https://api.github.com"
HERE = os.path.dirname(os.path.abspath(__file__))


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
        return json.loads(base64.urlsafe_b64decode(p).decode("utf-8", "replace")).get("exp")
    except Exception:
        return None


def run_cmd(argv, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 30)
    return subprocess.run(argv, **kw)


# ---- ① 本机解密（通过 node 助手，stdout 走管道，不落盘）----
def read_local_rt():
    node = shutil.which("node")
    if not node:
        raise RuntimeError("未找到 node，请先安装 Node.js（仅用于本机解密登录态）")
    helper = os.path.join(HERE, "wb_decrypt.mjs")
    proc = run_cmd([node, helper, "--refresh"])
    if proc.returncode != 0:
        raise RuntimeError("本机登录态解密失败：%s" % (proc.stderr or proc.stdout).strip()[:400])
    return json.loads(proc.stdout)


# ---- ② 校验长效令牌 ----
def verify_refresh(rt):
    req = urllib.request.Request(REFRESH_API, data=b"{}", method="POST")
    for k, v in {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Refresh-Token": rt,
        "X-Auth-Refresh-Source": "plugin",
        "X-Domain": "copilot.tencent.com",
    }.items():
        req.add_header(k, v)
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


# ---- ③ GitHub 令牌解析 ----
def resolve_gh_token():
    for env in ("GH_TOKEN", "GITHUB_TOKEN"):
        v = os.environ.get(env, "").strip()
        if v:
            return v, "环境变量 %s" % env
    gh = shutil.which("gh")
    if gh:
        try:
            p = run_cmd([gh, "auth", "token"], timeout=10)
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.strip(), "gh auth token"
        except Exception:
            pass
    git = shutil.which("git")
    if git:
        try:
            env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
            p = run_cmd([git, "credential", "fill"],
                        input="protocol=https\nhost=github.com\n\n",
                        timeout=15, env=env)
            for line in p.stdout.splitlines():
                if line.startswith("password="):
                    return line.split("=", 1)[1], "git 凭据管理器"
        except Exception:
            pass
    return None, None


def gh_api(token, method, path, payload=None):
    req = urllib.request.Request(GH_API + path, method=method)
    for k, v in {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "User-Agent": "WorkBuddy-Token-Refresh/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }.items():
        req.add_header(k, v)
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


def set_secret_via_gh(repo, secret_name, value):
    gh = shutil.which("gh")
    if not gh:
        return False, "gh CLI 未安装"
    try:
        # 用 stdin 传值，避免明文出现在命令行参数里
        p = subprocess.run(
            [gh, "secret", "set", secret_name, "--repo", repo, "--body-file", "-"],
            input=value, capture_output=True, text=True, timeout=30)
        if p.returncode == 0:
            return True, "已写入 GitHub Secret（gh secret set）"
        return False, (p.stderr or p.stdout)[:300]
    except Exception as e:
        return False, "gh 调用失败：%s" % str(e)[:160]


def set_secret_via_api(token, repo, secret_name, value):
    try:
        from nacl.public import PublicKey, SealedBox
    except ImportError:
        return False, "缺少 PyNaCl，无法用 REST API 密封 Secret；请运行 pip install pynacl"
    st, pub = gh_api(token, "GET", "/repos/%s/actions/secrets/public-key" % repo)
    if st != 200:
        return False, "获取 public-key 失败 HTTP %s：%s" % (st, pub.get("message", pub))
    key_id, pub_b64 = pub.get("key_id"), pub.get("key")
    if not key_id or not pub_b64:
        return False, "public-key 应答缺少 key_id/key"
    try:
        box = SealedBox(PublicKey(base64.b64decode(pub_b64)))
        enc = base64.b64encode(box.encrypt(value.encode("utf-8"))).decode("ascii")
    except Exception as e:
        return False, "密封失败：%s" % str(e)[:160]
    st, res = gh_api(token, "PUT", "/repos/%s/actions/secrets/%s" % (repo, secret_name),
                     {"encrypted_value": enc, "key_id": key_id})
    if st in (201, 204):
        return True, "已写入 GitHub Secret（HTTP %s）" % st
    return False, "写入失败 HTTP %s：%s" % (st, res.get("message", res))


def main():
    argv = sys.argv[1:]
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    repo, secret_name = DEFAULT_REPO, DEFAULT_SECRET
    dry_run = "--dry-run" in argv
    if "--repo" in argv:
        repo = argv[argv.index("--repo") + 1]
    if "--secret" in argv:
        secret_name = argv[argv.index("--secret") + 1]

    now = datetime.now(TZ)
    result = {"date": now.strftime("%Y-%m-%d"), "finished_at": now.strftime("%Y-%m-%d %H:%M:%S"),
              "repo": repo, "secret": secret_name, "dry_run": dry_run, "ok": False}

    try:
        local = read_local_rt()
    except Exception as e:
        result["error"] = str(e)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1

    rt = local["refreshToken"]
    exp = jwt_exp(rt)
    result["local"] = {
        "auth_path": local["auth_path"],
        "key_id": local["key_id"],
        "domain": local["domain"],
        "uid": local["uid"],
        "refresh_token": {"masked": mask(rt), "length": len(rt)},
    }
    if exp:
        days = (exp - int(time.time())) / 86400.0
        result["local"]["refresh_token"]["expires_at"] = time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(exp))
        result["local"]["refresh_token"]["days_left"] = round(days, 1)
        if days <= 7:
            result["warning"] = "本机长效令牌剩余不足 7 天，请重新登录 WorkBuddy 客户端"

    ok, info = verify_refresh(rt)
    if not ok:
        result["error"] = "令牌校验失败：%s" % (info.get("msg") or info.get("error"))
        result["hint"] = "请重新登录 WorkBuddy 客户端后再运行本脚本"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    result["verified"] = True
    result["access_token_masked"] = info["access_token_masked"]

    if dry_run:
        result["ok"] = True
        result["note"] = "--dry-run：已完成解密与校验，未写入 Secret"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    gh_token, src = resolve_gh_token()
    if not gh_token:
        result["error"] = "未找到 GitHub 令牌（GH_TOKEN / GITHUB_TOKEN / gh auth token / git 凭据管理器）"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1

    ok_gh, msg_gh = set_secret_via_gh(repo, secret_name, rt)
    if not ok_gh:
        ok_gh, msg_gh = set_secret_via_api(gh_token, repo, secret_name, rt)
    result["github"] = {"token_source": src, "ok": ok_gh, "msg": msg_gh}
    result["ok"] = ok_gh
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if ok_gh else 1


if __name__ == "__main__":
    sys.exit(main())
