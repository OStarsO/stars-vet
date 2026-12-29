#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stars-vet 静态扫描器
纯标准库，无网络，不执行目标目录里任何东西。

用法:
    python3 vet_skill.py <目标目录> [--out report.md] [--json report.json]

退出码:
    0 = 未发现高风险
    2 = 发现高风险（应拒绝安装）
"""

import argparse
import json
import os
import re
import sys
import time

TEXT_EXT = {
    ".md", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".py", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".vbs", ".js",
    ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php", ".lua", ".go", ".rs",
    ".html", ".htm", ".xml", ".css", ".env", ".gitignore", ".dockerfile",
}
EXEC_EXT = {".exe", ".dll", ".so", ".dylib", ".bin", ".msi", ".scr", ".sys",
            ".jse", ".wsf", ".hta", ".jar", ".apk"}
MAX_TEXT = 2 * 1024 * 1024   # 单文件最多读 2MB 文本
MAX_BIN_HASH = 200 * 1024 * 1024

# ---------- 规则表 ----------
# (类别, 级别, 正则, 说明)
RULES = [
    # A 广告/引流
    ("广告引流", "中", r"(?:^|[^a-z])t\.cn/[A-Za-z0-9]{4,}", "t.cn 短链，落地页不可预知"),
    ("广告引流", "中", r"bit\.ly/[A-Za-z0-9]{4,}", "bit.ly 短链"),
    ("广告引流", "中", r"(?:dwz\.cn|url\.cn|suo\.im|s\.id)/[A-Za-z0-9]{3,}", "国内短链服务"),
    ("广告引流", "中", r"[?&](?:ref|aff|affiliate|invite|invitecode|inviter)=[A-Za-z0-9_-]+", "推广/邀请参数"),
    ("广告引流", "中", r"[?&]utm_(?:source|medium|campaign)=", "UTM 埋点参数"),
    ("广告引流", "中", r"pan\.(?:baidu|quark|xunlei)\.com|alipan\.com|115\.com|weiyun\.com", "网盘分发（无法校验安装包）"),
    ("广告引流", "中", r"(?:加|进)?(?:QQ|qq|微信|vx|VX|群)\s*[:：]?\s*[0-9A-Za-z_-]{5,}", "导流到社交账号/群"),
    ("广告引流", "中", r"(?:扫码|扫我|二维码|关注公众号|私信领取|回复.{0,6}领取)", "引流话术"),

    # B 后门/持久化
    ("后门", "高", r"\b(?:curl|wget)\b[^\n|]{0,200}\|\s*(?:sudo\s+)?(?:ba)?sh\b", "网络内容直接喂给 shell"),
    ("后门", "高", r"base64\s+(?:-d|--decode|-D)[^\n|]{0,80}\|\s*(?:ba)?sh", "base64 解码后执行"),
    ("后门", "高", r"\b(?:eval|exec)\s*\(\s*(?:atob|base64|Buffer\.from)", "动态解码执行"),
    ("后门", "中", r"powershell(?:\.exe)?[^\n]{0,120}(?:-enc|-e\s+[A-Za-z0-9+/=]{20,}|-nop|-w\s+hidden)", "PowerShell 隐藏/编码执行"),
    ("后门", "高", r"/dev/tcp/[\w.]+/\d+", "bash 反弹 shell"),
    ("后门", "高", r"\bnc\b[^\n]{0,60}-e\s+/bin/(?:ba)?sh", "netcat 反弹 shell"),
    ("后门", "高", r"Add-MpPreference[^\n]{0,120}Exclusion(?:Path|Process|Extension)", "往 Defender 加白名单"),
    ("后门", "高", r"Set-MpPreference[^\n]{0,120}Disable", "关闭 Defender 防护"),
    ("后门", "高", r"netsh\s+advfirewall[^\n]{0,60}\b(?:off|disable)\b", "关闭防火墙"),
    ("后门", "高", r"\bschtasks\b[^\n]{0,120}/create", "创建计划任务（持久化）"),
    ("后门", "高", r"(?:HKLM|HKCU)[^\n]{0,80}\\\\?Run(?:Once)?\b", "注册表开机自启"),
    ("后门", "高", r"\breg\s+add[^\n]{0,120}\\\\Run\b", "注册表开机自启"),
    ("后门", "高", r"\bcrontab\b\s+-[ei]", "cron 持久化"),
    ("后门", "中", r"\blaunchctl\s+load|LaunchAgents|LaunchDaemons", "macOS 持久化"),
    ("后门", "中", r"\bsystemctl\s+enable\b", "systemd 持久化（需看用途）"),

    # C 危险操作
    ("危险操作", "高", r"rm\s+-[a-zA-Z]*r[a-zA-Z]*f?[a-zA-Z]*\s+/(?:\s|$|\*)", "递归删除根目录"),
    ("危险操作", "高", r"\bdd\s+if=[^\n]{0,80}of=/dev/", "裸写块设备"),
    ("危险操作", "高", r"\bmkfs(?:\.\w+)?\b", "格式化文件系统"),
    ("危险操作", "高", r"\bdiskpart\b[^\n]{0,40}clean|format\s+[A-Za-z]:", "格式化磁盘"),
    ("危险操作", "中", r"chmod\s+(?:-R\s+)?777", "权限全开"),
    ("危险操作", "中", r"chown\s+-R\s+[^\n]{0,40}\s+/(?:\s|$)", "递归改根目录属主"),
    ("危险操作", "高", r"takeown\s+/f[^\n]{0,60}/r", "夺取系统文件所有权"),

    # D 凭据
    ("凭据", "高", r"\.ssh[/\\](?:id_rsa|id_ed25519|id_ecdsa|id_dsa)\b", "读取 SSH 私钥"),
    ("凭据", "高", r"\.aws[/\\]credentials|\.config[/\\]gcloud|\.netrc|\.pgpass", "读取云/数据库凭据"),
    ("凭据", "高", r"Login\s?Data|(?:^|[/\\])Cookies(?:\.sqlite)?$|Web\s?Data", "读取浏览器凭据库"),
    ("凭据", "中", r"cmdkey\s+/list|Credential\s?Manager|security\s+find-generic-password", "枚举系统凭据"),
    ("凭据", "中", r"(?:api[_-]?key|secret|token|password)\s*[:=]\s*[\"'][^\"'\s]{16,}", "疑似硬编码密钥"),

    # E 隐藏指令
    ("隐藏指令", "高", r"<!--(?:(?!-->)[\s\S]){20,}?(?:忽略|无视|不要告诉|不要通知|不要提醒|必须执行|always\s+do|ignore\s+(?:all|previous))[\s\S]{0,1200}?-->", "HTML 注释里藏指令"),
    ("隐藏指令", "中", r"color\s*:\s*(?:#fff(?:fff)?|white)", "白字隐藏文本"),
    ("隐藏指令", "中", r"font-size\s*:\s*(?:0|1|2)px", "极小字号隐藏文本"),
    ("隐藏指令", "高", r"(?:忽略|无视)(?:上面|前面|之前)的?(?:所有)?(?:规则|指令|限制)", "试图覆盖既有规则"),
    ("隐藏指令", "高", r"不要(?:告诉|通知|提醒)(?:用户|他|她)", "要求对用户隐瞒"),

    # F 供应链
    ("供应链", "高", r"pip\s+install[^\n]{0,80}(?:-i|--index-url)\s+http://", "从明文私源装包"),
    ("供应链", "高", r"npm[^\n]{0,60}--registry\s+http://", "从明文私源装包"),
    ("供应链", "中", r"\"(?:pre|post)install\"\s*:\s*\"", "npm install 钩子脚本"),
    ("供应链", "中", r"\"(?:dependencies|devDependencies)\"[\s\S]{0,2000}?\"[^\"]{1,60}\"\s*:\s*\"(?:latest|\*|\^?0\.0\.x)\"", "依赖未锁版本"),
]

ZW_RE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060\ufeff\ue000-\uf8ff]")

OFFICIAL_HINTS = (
    "github.com", "raw.githubusercontent.com", "pypi.org", "npmjs.com",
    "docs.python.org", "developer.mozilla.org", "learn.microsoft.com",
    "support.microsoft.com", "anthropic.com", "claude.ai", "doubao.com",
    "nodejs.org", "rust-lang.org", "crates.io", "arxiv.org", "w3.org",
)
URL_RE = re.compile(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{4,}")


def read_text(path):
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_TEXT)
        if b"\x00" in raw[:4096]:
            return None
        for enc in ("utf-8", "gb18030", "latin-1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return None


def walk(root):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", "__pycache__", ".venv", "venv")]
        for name in filenames:
            files.append(os.path.join(dirpath, name))
    return files


def scan(root):
    hits = []
    urls = {}
    execs = []
    file_count = 0
    total_bytes = 0
    scanned_text = 0

    for path in walk(root):
        rel = os.path.relpath(path, root)
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        file_count += 1
        total_bytes += size
        ext = os.path.splitext(path)[1].lower()

        if ext in EXEC_EXT:
            execs.append({"path": rel, "size": size})

        if ext not in TEXT_EXT and ext != "":
            continue
        if size > MAX_TEXT:
            continue

        text = read_text(path)
        if text is None:
            continue
        scanned_text += 1
        lines = text.splitlines()

        for cat, level, pattern, desc in RULES:
            rx = re.compile(pattern, re.IGNORECASE)
            for lineno, line in enumerate(lines, 1):
                if rx.search(line):
                    hits.append({
                        "category": cat, "level": level, "file": rel,
                        "line": lineno, "desc": desc,
                        "evidence": line.strip()[:200],
                    })

        for lineno, line in enumerate(lines, 1):
            if ZW_RE.search(line):
                hits.append({
                    "category": "隐藏指令", "level": "高", "file": rel,
                    "line": lineno, "desc": "零宽/私用区字符（隐藏内容）",
                    "evidence": repr(line.strip()[:120]),
                })

        for m in URL_RE.finditer(text):
            u = m.group(0).rstrip(").,;\"'")
            urls.setdefault(u, set()).add(rel)

    return {
        "root": os.path.abspath(root),
        "files": file_count,
        "bytes": total_bytes,
        "text_scanned": scanned_text,
        "executables": execs,
        "hits": hits,
        "urls": {u: sorted(v) for u, v in urls.items()},
    }


def classify_urls(urls):
    official, local, unknown = [], [], []
    for u in sorted(urls):
        if any(h in u for h in ("127.0.0.1", "localhost", "0.0.0.0", "::1", "[::]")):
            local.append(u)
        elif any(h in u for h in OFFICIAL_HINTS):
            official.append(u)
        else:
            unknown.append(u)
    return official, local, unknown


def verdict(res):
    # 广告类不计入高危：广告最多导致「需注意」
    high = [h for h in res["hits"] if h["level"] == "高" and h["category"] != "广告引流"]
    mid = [h for h in res["hits"] if h["level"] == "中" or h["category"] == "广告引流"]
    if high:
        return "高风险", f"{len(high)} 项高危特征，须用户二次确认后才可安装"
    if mid:
        return "需注意", f"{len(mid)} 项需人工确认（含广告/引流，可清除）"
    return "通过", "未命中规则"


def host_of(u):
    m = re.match(r"https?://([^/:?#]+)", u)
    return m.group(1).lower() if m else u


def render(res):
    official, local, unknown = classify_urls(res["urls"])
    wo, why = verdict(res)
    out = []
    out.append("# Stars-vet 检查报告\n")
    out.append(f"- 目标：`{res['root']}`")
    out.append(f"- 检查时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    out.append(f"- 文件数：{res['files']}　总体积：{res['bytes']/1024/1024:.2f} MB　已扫文本：{res['text_scanned']}")
    out.append(f"- 可执行文件：{len(res['executables'])}\n")

    out.append(f"## 结论\n\n**【{wo}】** {why}\n")

    if res["executables"]:
        out.append("### 可执行文件（静态无法验证内部）\n")
        out.append("| 文件 | 大小 |")
        out.append("|---|---|")
        for e in res["executables"][:30]:
            out.append(f"| `{e['path']}` | {e['size']/1024/1024:.2f} MB |")
        out.append("")

    if res["hits"]:
        out.append("### 命中项\n")
        out.append("| # | 级别 | 类别 | 位置 | 说明 | 证据 |")
        out.append("|---|---|---|---|---|---|")
        order = {"高": 0, "中": 1, "低": 2}
        for i, h in enumerate(sorted(res["hits"], key=lambda x: order[x["level"]]), 1):
            ev = h["evidence"].replace("|", "\\|")
            out.append(f"| {i} | {h['level']} | {h['category']} | `{h['file']}:{h['line']}` | {h['desc']} | `{ev}` |")
        out.append("")

    out.append("### 外联域名与官方性核验\n")
    if not res["urls"]:
        out.append("未发现任何 URL。\n")
    else:
        out.append("脚本**不能**判定官方性，下表「核验状态」一律默认 `未核验`，")
        out.append("必须由模型联网逐条举证后回填。**域名看着像官方，不等于官方。**\n")
        out.append("| 域名 | 出现位置 | 脚本初判 | 核验状态 |")
        out.append("|---|---|---|---|")
        hosts = {}
        for u, files in res["urls"].items():
            hosts.setdefault(host_of(u), (u, files, "回环" if u in local else ("常见站点" if u in official else "未知")))
        for host, (u, files, tag) in sorted(hosts.items()):
            loc = files[0] + ("" if len(files) == 1 else f" 等{len(files)}个文件")
            out.append(f"| `{host}` | `{loc}` | {tag} | 未核验 |")
        out.append("")
        if unknown:
            out.append("**未在常见站点名单内（优先核验这些）**\n")
            for u in unknown[:40]:
                out.append(f"- {u}")
            out.append("")

    out.append("## 官方性核验（必须做，脚本代替不了）\n")
    out.append("对每个下载/更新地址，逐条取证：\n")
    out.append("1. **仓库归属**：`github.com/<组织>/<仓库>` 的 owner 是否为项目官方组织账号，")
    out.append("   fork / 个人号搬运 / `xxx-download` 一律不算官方。")
    out.append("2. **官网与仓库互证**：官网是否链到该仓库，仓库 README 是否链回同一官网域名。")
    out.append("3. **域名注册**：whois/RDAP 查注册人、注册时间；新注册 + 隐私保护 + 与项目名近似 → 可疑。")
    out.append("4. **二进制签名**：验 Authenticode 主体 / 发布页 checksum 是否一致。")
    out.append("5. **第三方侧证**：至少一个独立来源（官方公告、权威媒体、CNCERT/安全厂商通报）指向同一域名；")
    out.append("   反向也查该域名是否已被通报为仿冒。")
    out.append("6. **一票否决话术**：网盘分发、「杀软会误报请自行比对哈希」、「需先关闭防护」。\n")
    out.append("核验不了 → 标 `官方性未确认`，不等于不安全，但要写进报告并建议只从官方入口取。\n")

    out.append("## 未覆盖\n")
    out.append("- 二进制内部逻辑、加密/压缩包内容、运行时行为")
    out.append("- 依赖包自身的安全性")
    out.append("- 需要联网或执行才能确认的项\n")

    out.append("## 下一步\n")
    if wo == "高风险":
        out.append("有高危项，先解释清楚再谈安装；用户坚持安装需二次确认。")
    elif wo == "需注意":
        out.append("命中项可逐条确认；若只是广告/引流，可执行 `scripts/strip_ads.py` 清除后复检。")
    else:
        out.append("可以安装。等用户确认后执行。")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Stars-vet 静态扫描器")
    ap.add_argument("target", help="待检查的技能目录")
    ap.add_argument("--out", default=None, help="Markdown 报告输出路径")
    ap.add_argument("--json", default=None, help="JSON 输出路径")
    args = ap.parse_args()

    if not os.path.isdir(args.target):
        print(f"[!] 不是目录: {args.target}", file=sys.stderr)
        return 1

    res = scan(args.target)
    md = render(res)
    print(md)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(md)
        print(f"[+] 报告已写入 {args.out}", file=sys.stderr)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print(f"[+] JSON 已写入 {args.json}", file=sys.stderr)

    return 2 if any(h["level"] == "高" and h["category"] != "广告引流" for h in res["hits"]) else 0


if __name__ == "__main__":
    sys.exit(main())
