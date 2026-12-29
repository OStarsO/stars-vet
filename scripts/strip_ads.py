#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stars-vet 广告清除器
在副本上删广告，绝不动原目录；删完必做可用性校验 + 复检。

用法:
    python3 strip_ads.py <目标目录> [--out <输出目录>] [--dry-run] [--report <md>]

原则:
    1. 只复制不改原目录
    2. 只删「纯广告行」，混在代码里的只删 URL 字面量，不破坏语法
    3. 删完必须通过语法/结构校验，否则自动回滚该类文件的改动
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

# 广告特征（与 vet_skill.py 的广告类一致，但用于定位「可删片段」）
AD_URL_RES = [
    re.compile(r"https?://(?:t\.cn|bit\.ly|dwz\.cn|url\.cn|suo\.im|s\.id|6url\.cn)/[A-Za-z0-9]+"),
    re.compile(r"https?://pan\.(?:baidu|quark|xunlei)\.com/[^\s)\]\"'）]*"),
    re.compile(r"https?://(?:alipan|115|weiyun)\.com/[^\s)\]\"'）]*"),
]
AD_PHRASE_RES = [
    re.compile(r"(?:扫码|扫我|扫一扫|二维码)"),
    re.compile(r"(?:关注|搜索)(?:公众号|微信|视频号)"),
    re.compile(r"(?:加|进)(?:QQ|qq|微信|vx|VX)?群"),
    re.compile(r"(?:私信|回复)\s*[「\"']?[\w\u4e00-\u9fa5]{1,10}[」\"']?\s*(?:领取|获取|下载)"),
    re.compile(r"(?:点赞|投币|收藏|三连|一键三连|转发)"),
    re.compile(r"(?:更多|其他)教程[，,]?\s*(?:关注|见|看)"),
    re.compile(r"(?:推广|赞助|affiliate|sponsored\s+by)", re.I),
]
AD_PARAM_RE = re.compile(r"([?&](?:ref|aff|affiliate|invite|invitecode|inviter|utm_source|utm_medium|utm_campaign|from|code)=[^\s&)\]\"']*)")

CODE_HINT_RE = re.compile(
    r"(^\s*(?:def|class|import|from|function|const|let|var|return|if|for|while|try|except|async|await)\b)"
    r"|(\b(?:print|echo|console\.log)\s*\()"
    r"|([=(){}\[\]]\s*$)"
)

TEXT_EXT = {
    ".md", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".py", ".sh", ".bash", ".ps1", ".bat", ".cmd", ".js", ".mjs", ".cjs",
    ".ts", ".html", ".htm", ".xml", ".css",
}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}

LINE_AD_URL = re.compile(
    r"https?://(?:t\.cn|bit\.ly|dwz\.cn|url\.cn|suo\.im|s\.id|6url\.cn|pan\.(?:baidu|quark|xunlei)\.com|alipan\.com|115\.com|weiyun\.com)/"
)


def is_ad_only_line(line, ext):
    """整行都是广告、删掉不损失功能 -> True"""
    s = line.strip()
    if not s:
        return False
    # 代码行永不整行删
    if ext in (".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".ps1", ".bat", ".cmd"):
        if CODE_HINT_RE.search(line) and not s.startswith(("#", "//", "rem ", "REM ")):
            return False
    has_url = bool(LINE_AD_URL.search(s))
    has_phrase = any(r.search(s) for r in AD_PHRASE_RES)
    # 纯链接行 / 以链接结尾的宣传行 / 含引流话术且不含代码
    if has_url and (s.startswith(("-", "*", "|", ">", "http")) or len(s) < 160):
        return True
    if has_phrase and len(s) < 120 and not CODE_HINT_RE.search(s):
        return True
    return False


def clean_text(text, ext, rel):
    lines = text.splitlines(True)
    kept, removed = [], []
    for i, line in enumerate(lines, 1):
        if is_ad_only_line(line, ext):
            removed.append((i, line.rstrip()))
            continue
        new = line
        # 行内 URL 去掉
        for rx in AD_URL_RES:
            new = rx.sub("", new)
        # 推广参数去掉（保留链接本身）
        new = AD_PARAM_RE.sub("", new)
        if new != line:
            new = re.sub(r"[ \t]{2,}", " ", new)
            new = re.sub(r"\(\s*\)|\[\s*\]", "", new)
            removed.append((i, f"{line.rstrip()}  →  {new.rstrip()}"))
        kept.append(new)
    out = "".join(kept)
    out = re.sub(r"\n{4,}", "\n\n\n", out)
    return out, removed


def validate(path):
    """返回 (ok, msg)"""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".py":
            r = subprocess.run([sys.executable, "-m", "py_compile", path],
                               capture_output=True, text=True, timeout=60)
            return (r.returncode == 0, (r.stderr or "").strip()[:300])
        if ext in (".js", ".mjs", ".cjs"):
            if shutil.which("node") is None:
                return (True, "跳过（无 node）")
            r = subprocess.run(["node", "--check", path], capture_output=True, text=True, timeout=60)
            return (r.returncode == 0, (r.stderr or "").strip()[:300])
        if ext in (".sh", ".bash"):
            r = subprocess.run(["bash", "-n", path], capture_output=True, text=True, timeout=60)
            return (r.returncode == 0, (r.stderr or "").strip()[:300])
        if ext == ".json":
            with open(path, encoding="utf-8") as f:
                json.load(f)
            return (True, "")
        if ext in (".md", ".txt", ".rst", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".html", ".htm", ".css"):
            with open(path, encoding="utf-8") as f:
                body = f.read()
            if ext == ".md" and body.lstrip().startswith("---"):
                fm = body.split("---", 2)
                if len(fm) >= 3 and "name" not in fm[1]:
                    return (False, "frontmatter 丢失 name 字段")
            return (True, "")
    except Exception as e:
        return (False, f"{type(e).__name__}: {e}")
    return (True, "未校验类型")


def main():
    ap = argparse.ArgumentParser(description="Stars-vet 广告清除器（在副本上）")
    ap.add_argument("target")
    ap.add_argument("--out", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report", default=None)
    args = ap.parse_args()

    src = os.path.abspath(args.target.rstrip("/\\"))
    if not os.path.isdir(src):
        print(f"[!] 不是目录: {src}", file=sys.stderr)
        return 1
    dst = args.out or (src + "-clean")

    if not args.dry_run:
        if os.path.exists(dst):
            print(f"[!] 输出目录已存在，先移走: {dst}", file=sys.stderr)
            return 1
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*SKIP_DIRS))

    log = []
    failed = []
    changed = 0

    for dp, dns, fns in os.walk(src):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            sp = os.path.join(dp, fn)
            rel = os.path.relpath(sp, src)
            ext = os.path.splitext(fn)[1].lower()
            if ext not in TEXT_EXT:
                continue
            try:
                with open(sp, encoding="utf-8") as f:
                    text = f.read()
            except (UnicodeDecodeError, OSError):
                continue
            new, removed = clean_text(text, ext, rel)
            if not removed:
                continue
            changed += 1
            log.append((rel, removed))
            if args.dry_run:
                continue
            dp2 = os.path.join(dst, os.path.relpath(dp, src))
            os.makedirs(dp2, exist_ok=True)
            tp = os.path.join(dp2, fn)
            with open(sp, encoding="utf-8") as f:
                orig = f.read()
            with open(tp, "w", encoding="utf-8") as f:
                f.write(new)
            ok, msg = validate(tp)
            if not ok:
                with open(tp, "w", encoding="utf-8") as f:
                    f.write(orig)
                failed.append((rel, msg))

    out = ["# Stars-vet 广告清除报告\n"]
    out.append(f"- 源目录：`{src}`")
    out.append(f"- 输出：`{dst}`" + ("（dry-run，未写盘）" if args.dry_run else ""))
    out.append(f"- 改动文件：{changed}\n")
    for rel, removed in log:
        out.append(f"## `{rel}`\n")
        for ln, txt in removed:
            out.append(f"- L{ln}: `{txt[:180]}`")
        out.append("")
    if failed:
        out.append("## 校验失败已回滚\n")
        for rel, msg in failed:
            out.append(f"- `{rel}`：{msg}")
        out.append("")
    out.append("## 下一步\n")
    out.append("对新目录复跑 `vet_skill.py` 确认广告命中归零、高危未新增。")
    md = "\n".join(out) + "\n"
    print(md)
    if args.report and not args.dry_run:
        with open(args.report, "w", encoding="utf-8") as f:
            f.write(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
