#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy Token 刷新脚本（本地运行）
======================================
功能: 从本机 WorkBuddy 登录态读取 token，输出为 GitHub Secret 格式
用途: 配合 GitHub Actions 使用，定期刷新云端 token

运行方式:
  # 方式 1: 输出到 stdout（配合 gh secret set 使用）
  python refresh-token.py | gh secret set WB_TOKEN --body-file - --repo YOUR_ORG/YOUR_REPO

  # 方式 2: 输出 JSON 供人工检查
  python refresh-token.py --json

  # 方式 3: 输出为 shell 变量（eval 到当前 shell）
  eval "$(python refresh-token.py --export)"

输出格式（默认 stdout 模式）:
  <accessToken>   （纯 JWT 字符串，适合 pipe 到 gh secret set）

退出码:
  0 = 成功获取 token
  1 = 获取失败（token 加密 / 文件不存在 / 已过期）
  2 = 参数错误
"""

import json
import os
import sys
import time
from pathlib import Path

VERSION = "2.0.0"

# 登录态文件候选路径（Windows 优先）
def auth_candidates():
    cands = []
    home = Path.home()
    localappdata = os.environ.get("LOCALAPPDATA", "")
    appdata = os.environ.get("APPDATA", "")
    # Windows
    if localappdata:
        cands.append(Path(localappdata) / "CodeBuddyExtension/Data/Public/auth/workbuddy-desktop.info")
    if appdata:
        cands.append(Path(appdata) / "CodeBuddyExtension/Data/Public/auth/workbuddy-desktop.info")
    # macOS
    cands.append(Path.home() / "Library/Application Support/CodeBuddyExtension/Data/Public/auth/workbuddy-desktop.info")
    # Linux
    cands.append(Path.home() / ".config/CodeBuddyExtension/Data/Public/auth/workbuddy-desktop.info")
    # 兜底
    cands.append(Path.home() / ".workbuddy/auth/workbuddy-desktop.info")
    return cands


def find_auth_file():
    for p in auth_candidates():
        if p.is_file():
            return p
    return None


def mask(s, keep=12):
    if not s or len(s) <= keep:
        return s or "<empty>"
    return s[:keep] + "..." + s[-4:]


def decrypt_envelope(envelope_str):
    """
    尝试解密 $wbEncrypted 信封
    返回: 解密后的字符串，或 None（解密失败）
    注意: 当前版本的信封使用 AES-256-GCM，密钥由 Electron 原生绑定提供，
          纯脚本无法解密。此函数保留用于未来可能的格式变更。
    """
    try:
        env_obj = json.loads(__import__("base64").b64decode(envelope_str))
        # 检查信封结构
        if "ciphertext" in env_obj and "nonce" in env_obj:
            print(f"[decrypt] 信封结构: suite={env_obj.get('suite')}, "
                  f"keyId={env_obj.get('keyId')}, "
                  f"nonce_len={len(env_obj.get('nonce',''))}, "
                  f"ciphertext_len={len(env_obj.get('ciphertext',''))}")
            # 当前无法解密：密钥来自 Electron 原生绑定
            print("[decrypt] 加密信封，密钥来自 Electron workbuddyStorage 原生绑定，纯脚本无法解密")
            return None
    except Exception as e:
        print(f"[decrypt] 信封解析失败: {e}")
        return None
    return None


def read_token(auth_path):
    """
    从登录态文件读取 token
    返回: (token_string, domain, user_id) 或 (None, error_message, "")
    """
    try:
        with open(auth_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return None, f"读取文件失败: {e}", ""

    auth = data.get("auth", {})
    if not auth:
        return None, "登录态文件中无 auth 字段", ""

    token = auth.get("accessToken")
    domain = auth.get("domain", "www.codebuddy.cn")
    user_id = data.get("account", {}).get("uid", "")

    if not token:
        return None, "登录态文件中无 accessToken", ""

    # 检查 token 是否为加密信封
    if isinstance(token, dict):
        if token.get("$wbEncrypted") == 1:
            envelope = token.get("envelope", "")
            print(f"[warn] accessToken 为加密信封 (AES-256-GCM)")
            print(f"  keyId: {json.loads(__import__('base64').b64decode(envelope)).get('keyId', '?')}")
            print(f"  envelope_len: {len(envelope)}")
            # 尝试解密
            decrypted = decrypt_envelope(envelope)
            if decrypted:
                print(f"[ok] 解密成功: {mask(decrypted)}")
                return decrypted, domain, user_id
            # 解密失败：给出明确指引
            return None, (
                "accessToken 已升级为 AES-256-GCM 加密存储，纯脚本无法解密。\n"
                "解决方案（任选其一）:\n"
                "  1. 在 WorkBuddy 设置中关闭「静态加密」(At-Rest Encryption)，重启客户端后重试\n"
                "  2. 手动从 WorkBuddy DevTools 提取明文 token\n"
                "  3. 使用 refreshToken 调用 OAuth2 token 端点刷新（需先获取 refreshToken 明文）\n"
                "  4. 等待官方/社区发布解密脚本\n\n"
                "当前状态: 签到/旅行功能仍可通过 GUI 正常使用，\n"
                "          但 GitHub Actions 自动化无法获取凭据。"
            ), ""
        else:
            return None, f"accessToken 为未知对象格式: {list(token.keys())}", ""

    if not isinstance(token, str):
        return None, f"accessToken 类型异常: {type(token).__name__}", ""

    # 检查过期时间
    expires_at = auth.get("expiresAt")
    if expires_at:
        # 兼容 epoch 毫秒/秒
        exp = int(expires_at)
        if exp > 10**11:
            exp = exp / 1000.0
        if exp <= time.time():
            expire_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(exp))
            return None, f"登录态已过期（过期时间 {expire_str}），请重新登录 WorkBuddy", ""

    return token, domain, user_id


def main():
    # 解析参数
    output_mode = "token"  # 默认: 纯 token
    if "--json" in sys.argv:
        output_mode = "json"
    elif "--export" in sys.argv:
        output_mode = "export"
    elif "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__)
        sys.exit(0)

    print(f"[init] WorkBuddy Token Refresher v{VERSION}", file=sys.stderr)

    # 1) 定位登录态文件
    auth_path = find_auth_file()
    if not auth_path:
        print("[error] 未找到登录态文件，请确认 WorkBuddy 已登录", file=sys.stderr)
        sys.exit(1)
    print(f"[ok] 登录态文件: {auth_path}", file=sys.stderr)

    # 2) 读取 token
    result = read_token(auth_path)
    if result is None or (isinstance(result, tuple) and result[0] is None):
        error_msg = result[1] if isinstance(result, tuple) and len(result) > 1 else str(result)
        print(f"\n[error] {error_msg}", file=sys.stderr)
        sys.exit(1)

    token, domain, user_id = result
    print(f"[ok] Token 获取成功: {mask(token)}", file=sys.stderr)
    print(f"[ok] Domain: {domain}", file=sys.stderr)
    print(f"[ok] User-Id: {user_id}", file=sys.stderr)

    # 3) 按模式输出
    if output_mode == "token":
        # 纯 token，适合 pipe 到 gh secret set
        print(token)
    elif output_mode == "json":
        result = {
            "token": token,
            "domain": domain,
            "user_id": user_id,
            "token_preview": mask(token),
            "token_length": len(token),
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif output_mode == "export":
        # shell 变量导出格式
        # 注意: token 可能包含特殊字符，需要安全引用
        import shlex
        print(f"export WB_TOKEN={shlex.quote(token)}")
        print(f"export WB_USER_ID={shlex.quote(user_id)}")
        print(f"export WB_DOMAIN={shlex.quote(domain)}")

    sys.exit(0)


if __name__ == "__main__":
    main()
