#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stars-vet 自更新器。

只从官方 GitHub 仓库 OStarsO/stars-vet 下载技能文件并写入本技能所在目录；
不会执行下载包里的任何脚本。更新成功后清除「跳过本次更新」标记。

用法:
    python3 self_update.py                 # 从官方仓库下载并更新到 main 最新版
    python3 self_update.py --source-zip <zip>  # 离线/测试：从本地 zip 更新
"""

import argparse
import base64
import io
import json
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from update_check import (  # noqa: E402
    REPO,
    SKILL_ROOT,
    clean_version,
    is_newer,
    load_state,
    save_state,
)

ZIP_URLS = [
    f"https://codeload.github.com/{REPO}/zip/refs/heads/main",
    f"https://api.github.com/repos/{REPO}/zipball/main",
]
API_TREE_URL = f"https://api.github.com/repos/{REPO}/git/trees/main?recursive=1"
API_BLOB_URL = f"https://api.github.com/repos/{REPO}/git/blobs/{{sha}}"
USER_AGENT = "Stars-vet-Self-Updater"
TIMEOUT = 20
REQUIRED_FILES = [
    "SKILL.md",
    "VERSION",
    "scripts/update_check.py",
    "scripts/self_update.py",
    "scripts/vet_skill.py",
    "scripts/strip_ads.py",
]


def _request_bytes(url, timeout=TIMEOUT):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json, application/zip, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(50 * 1024 * 1024)
    if not data:
        raise RuntimeError(f"空响应: {url}")
    return data


def _safe_extract(zip_bytes, dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for member in zf.infolist():
            name = member.filename.replace("\\", "/")
            p = PurePosixPath(name)
            if p.is_absolute() or ".." in p.parts:
                raise RuntimeError(f"压缩包包含不安全路径: {name}")
            zf.extract(member, dest)


def _locate_root(directory):
    directory = Path(directory)
    candidates = [directory] + [p for p in directory.iterdir() if p.is_dir()]
    for cand in candidates:
        if (cand / "SKILL.md").is_file() and (cand / "VERSION").is_file() and (cand / "scripts").is_dir():
            return cand
    raise RuntimeError("下载包中缺少 SKILL.md / VERSION / scripts")


def _download_via_api_tree(dest):
    """zip 下载失败时的回退：通过 GitHub API 按文件树逐个取 blob。"""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    tree = json.loads(_request_bytes(API_TREE_URL).decode("utf-8"))
    entries = tree.get("tree") or []
    count = 0
    for entry in entries:
        if entry.get("type") != "blob":
            continue
        rel = entry.get("path", "")
        parts = PurePosixPath(rel).parts
        if not rel or rel.startswith("/") or ".." in parts:
            continue
        blob = json.loads(_request_bytes(API_BLOB_URL.format(sha=entry["sha"])).decode("utf-8"))
        if blob.get("encoding") == "base64":
            data = base64.b64decode(blob["content"])
        else:
            data = blob["content"].encode("utf-8")
        target = dest.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        count += 1
    if count == 0:
        raise RuntimeError("GitHub API 文件树为空")
    return dest


def download_to_dir(work_dir, source_zip=None):
    work_dir = Path(work_dir)
    if source_zip:
        raw = Path(source_zip).read_bytes()
        _safe_extract(raw, work_dir / "zip")
        return _locate_root(work_dir / "zip")

    errors = []
    for url in ZIP_URLS:
        try:
            raw = _request_bytes(url)
            _safe_extract(raw, work_dir / "zip")
            return _locate_root(work_dir / "zip")
        except Exception as e:
            errors.append(f"{url}: {type(e).__name__}: {e}")

    try:
        api_dir = work_dir / "api"
        _download_via_api_tree(api_dir)
        return _locate_root(api_dir)
    except Exception as e:
        errors.append(f"api-tree: {type(e).__name__}: {e}")
    raise RuntimeError("; ".join(errors))


def run_update(source_zip=None):
    try:
        local_version = clean_version((SKILL_ROOT / "VERSION").read_text(encoding="utf-8-sig"))
    except Exception:
        local_version = None

    with tempfile.TemporaryDirectory(prefix="stars-vet-update-") as td:
        src_root = download_to_dir(td, source_zip)
        remote_version = clean_version((src_root / "VERSION").read_text(encoding="utf-8-sig"))

        if local_version is not None:
            if remote_version == local_version:
                return {
                    "status": "up_to_date",
                    "current": local_version,
                    "latest": remote_version,
                }
            if not is_newer(remote_version, local_version):
                raise RuntimeError(f"拒绝降级：远端 {remote_version} 低于本地 {local_version}")

        missing = [rel for rel in REQUIRED_FILES if not (src_root / rel).is_file()]
        if missing:
            raise RuntimeError("下载包缺少必要文件: " + ", ".join(missing))

        # 只合并复制官方文件；不删除技能目录里用户自己的额外文件。
        shutil.copytree(src_root, SKILL_ROOT, dirs_exist_ok=True)

    # 更新成功后清除「跳过本次更新」；保留「以后再也不更新」开关。
    state = load_state()
    if state.get("skipped_version"):
        state["skipped_version"] = None
        save_state(state)

    return {
        "status": "updated",
        "from": local_version,
        "to": remote_version,
        "root": str(SKILL_ROOT),
    }


def main():
    ap = argparse.ArgumentParser(description="Stars-vet 自更新器")
    ap.add_argument("--source-zip", default=None, help="离线/测试：使用本地 zip 包作为更新源")
    args = ap.parse_args()
    try:
        result = run_update(args.source_zip)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"status": "error", "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
