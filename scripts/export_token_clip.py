#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把长效令牌复制到剪贴板（用于填 GitHub Secret），**不在终端显示明文**。

用法：
    python scripts/export_token_clip.py

Windows 走内置 clip.exe；macOS 走 pbcopy；Linux 依次尝试
xclip / xsel / wl-copy，都没有就只打印脱敏信息并提示手动复制文件。
"""

import base64
import json
import os
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

RT_FILE = os.path.join(os.path.expanduser("~"), ".workbuddy", "checkin-rt.json")


def mask(t):
    return (t[:6] + "..." + t[-4:]) if t and len(t) > 12 else "<empty>"


def jwt_exp(t):
    try:
        p = str(t).split(".")[1]
        p += "=" * (-len(p) % 4)
        return json.loads(base64.urlsafe_b64decode(p).decode(
            "utf-8", "replace")).get("exp")
    except Exception:
        return None


def copy_to_clipboard(text):
    if sys.platform.startswith("win"):
        subprocess.run(["clip"], input=text.encode("utf-8"), check=True)
        return "clip.exe"
    if sys.platform == "darwin":
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        return "pbcopy"
    for cmd in (["xclip", "-selection", "clipboard"],
                ["xsel", "--clipboard", "--input"],
                ["wl-copy"]):
        try:
            subprocess.run(cmd, input=text.encode("utf-8"), check=True)
            return cmd[0]
        except Exception:
            continue
    return None


def main():
    if not os.path.isfile(RT_FILE):
        sys.stderr.write("未找到令牌文件 %s\n"
                         "请先运行：python scripts/rt_auth.py --export-rt --save\n"
                         % RT_FILE)
        return 1
    try:
        rt = (json.load(open(RT_FILE, encoding="utf-8")) or {}).get("rt")
    except Exception as e:
        sys.stderr.write("读取令牌文件失败：%s\n" % e)
        return 1
    if not rt:
        sys.stderr.write("令牌文件为空，请先导出："
                         "python scripts/rt_auth.py --export-rt --save\n")
        return 1

    how = copy_to_clipboard(rt)
    exp = jwt_exp(rt)
    print("长效令牌（脱敏）:", mask(rt))
    if exp:
        days = (exp - int(time.time())) / 86400.0
        print("有效期至        : %s（剩余 %.1f 天）"
              % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(exp)), days))
        if days < 7:
            print("⚠️ 即将过期，建议重新导出")
    if how:
        print("已复制到剪贴板  : 通过 %s" % how)
        print()
        print("现在去 GitHub 仓库 → Settings → Secrets and variables → Actions")
        print("→ New repository secret，名称填 WB_REFRESH_TOKEN，粘贴即可。")
    else:
        print()
        print("未能自动复制，请手动打开并复制 rt 字段内容：")
        print("  %s" % RT_FILE)
    print()
    print("⚠️ 令牌等同账号钥匙，不要粘贴到聊天、Issue 或任何公开位置。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
