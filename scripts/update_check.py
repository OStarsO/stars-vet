#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stars-vet 更新检查与偏好管理。

只访问本技能的官方 GitHub 仓库 OStarsO/stars-vet，不访问任何被检查的目标技能。

用法:
    python3 update_check.py check             # 输出 JSON：是否有可用更新
    python3 update_check.py skip <version>    # 跳过指定版本的更新提醒
    python3 update_check.py disable           # 以后再也不更新（关闭检查与提醒）
    python3 update_check.py enable            # 取消「以后再也不更新」，恢复检查与提醒

偏好保存在用户目录 ~/.stars-vet/update-state.json，可用环境变量
STARS_VET_STATE_DIR 指定其他目录。这样更新技能本体不会清掉用户偏好。
"""

import argparse
import base64
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

REPO = "OStarsO/stars-vet"
REPO_URL = f"https://github.com/{REPO}"
SKILL_ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = Path(os.environ.get("STARS_VET_STATE_DIR") or (Path.home() / ".stars-vet")).expanduser()
STATE_FILE = STATE_DIR / "update-state.json"
DEFAULT_STATE = {"disabled": False, "skipped_version": None}
USER_AGENT = "Stars-vet-Update-Checker"
TIMEOUT = 5
VERSION_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)$")


def clean_version(value):
    """校验并规范化版本号。只接受数字和点，例如 1.2.0 / v1.2.0。"""
    text = str(value).lstrip("\ufeff").strip()
    m = VERSION_RE.match(text)
    if not m:
        raise ValueError(f"无效版本号: {value!r}")
    return m.group(1)


def version_key(value):
    parts = [int(x) for x in clean_version(value).split(".")]
    return tuple(parts)


def is_newer(remote, local):
    """远端版本是否比本地版本新（按数字段比较，1.10.0 > 1.9.0）。"""
    a, b = version_key(remote), version_key(local)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def read_local_version():
    path = SKILL_ROOT / "VERSION"
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        raise ValueError("VERSION 文件为空")
    return clean_version(text)


def load_state():
    state = dict(DEFAULT_STATE)
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            state["disabled"] = bool(data.get("disabled", False))
            skipped = data.get("skipped_version")
            if skipped:
                try:
                    state["skipped_version"] = clean_version(skipped)
                except ValueError:
                    state["skipped_version"] = None
    except FileNotFoundError:
        pass
    except (OSError, ValueError, json.JSONDecodeError):
        # 偏好文件损坏时使用默认值，不影响主任务。
        pass
    return state


def save_state(state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def _fetch_text(url, accept):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read(1024 * 1024).decode("utf-8")


def fetch_remote_version():
    """从官方 GitHub 仓库读取 main 分支的 VERSION。先 API，失败后再试 raw。"""
    errors = []
    api_url = f"https://api.github.com/repos/{REPO}/contents/VERSION?ref=main"
    try:
        data = json.loads(_fetch_text(api_url, "application/vnd.github+json"))
        content = base64.b64decode(data["content"]).decode("utf-8")
        return clean_version(content)
    except Exception as e:  # 网络、限流、格式错误都走回退/失败路径
        errors.append(f"api: {type(e).__name__}: {e}")
    raw_url = f"https://raw.githubusercontent.com/{REPO}/main/VERSION"
    try:
        return clean_version(_fetch_text(raw_url, "text/plain"))
    except Exception as e:
        errors.append(f"raw: {type(e).__name__}: {e}")
    raise RuntimeError(" | ".join(errors))


def run_check():
    result = {"status": "error"}
    try:
        current = read_local_version()
    except Exception as e:
        result["error"] = f"读取本地 VERSION 失败: {e}"
        return result
    result["current"] = current
    state = load_state()

    if state["disabled"]:
        result["status"] = "disabled"
        result["disabled"] = True
        return result

    try:
        latest = fetch_remote_version()
    except Exception as e:
        result["error"] = str(e)[:300]
        return result

    result["latest"] = latest
    if not is_newer(latest, current):
        result["status"] = "up_to_date"
    elif state["skipped_version"] == latest:
        result["status"] = "skipped"
        result["skipped_version"] = latest
    else:
        result["status"] = "update_available"
    return result


def cmd_skip(version):
    v = clean_version(version)
    state = load_state()
    state["skipped_version"] = v
    save_state(state)
    return {"status": "ok", "action": "skip", "skipped_version": v}


def cmd_disable():
    state = load_state()
    state["disabled"] = True
    save_state(state)
    return {"status": "ok", "action": "disable", "disabled": True}


def cmd_enable():
    state = load_state()
    state["disabled"] = False
    state["skipped_version"] = None
    save_state(state)
    return {"status": "ok", "action": "enable", "disabled": False}


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description="Stars-vet 更新检查与偏好管理")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="检查官方仓库是否有新版本")
    p_skip = sub.add_parser("skip", help="跳过指定版本的更新提醒")
    p_skip.add_argument("version", help="要跳过的远端版本号，例如 1.2.0")
    sub.add_parser("disable", help="以后再也不更新（关闭检查与提醒）")
    sub.add_parser("enable", help="取消以后再也不更新，恢复检查与提醒")
    args = ap.parse_args()

    try:
        if args.command == "check":
            emit(run_check())
        elif args.command == "skip":
            emit(cmd_skip(args.version))
        elif args.command == "disable":
            emit(cmd_disable())
        elif args.command == "enable":
            emit(cmd_enable())
    except Exception as e:
        emit({"status": "error", "error": f"{type(e).__name__}: {e}"})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
