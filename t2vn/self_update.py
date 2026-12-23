"""UI 一鍵更新檢查、安裝模式偵測與更新狀態輔助（對齊 Novel Studio self_update.py）。

快取、請求與日誌寫在專案根目錄的 ``.t2vn/``（不進 git），寫檔一律走 ``t2vn.atomic.write_atomic``。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__ as VERSION
from .atomic import write_atomic

PUBLIC_REPO = "yamasoo/text_2_visual_novel"
CACHE_REL = os.path.join(".t2vn", "update_cache.json")
REQUEST_REL = os.path.join(".t2vn", "update_request.json")
LOG_REL = os.path.join(".t2vn", "update.log")
CACHE_TTL_SECONDS = 6 * 3600
VALID_CHANNELS = ("stable", "dev")
DEFAULT_CHANNEL = "stable"

_GITHUB_SLUG_RE = re.compile(r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$", re.IGNORECASE)
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def normalize_channel(ch: Any) -> str:
    s = str(ch or "").strip().lower()
    return s if s in VALID_CHANNELS else DEFAULT_CHANNEL


def is_git_repo(root: str | Path) -> bool:
    """是否同時具備 .git 資料夾與可用的 git 指令。"""
    return (Path(root) / ".git").is_dir() and bool(shutil.which("git"))


def _run_git(root: str | Path, args: list[str], timeout: int = 5) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except (OSError, subprocess.SubprocessError):
        return 1, "", ""


def parse_repo_from_url(url: str | None) -> str:
    """從 git remote URL 擷取 ``owner/repo``；不是 GitHub URL 則回傳空字串。"""
    if not url:
        return ""
    m = _GITHUB_SLUG_RE.search(str(url).strip())
    return m.group(1) if m else ""


def resolve_repo(root: str | Path, configured_repo: str = "") -> str:
    """依優先序決定檢查更新的 GitHub repo：

    1. ``config.yaml`` 的 ``updates.repo``（明確指定且符合 ``owner/repo``）
    2. 本機 ``git remote get-url origin`` 解析出的 GitHub repo
    3. 預設公開版 repo（``yamasoo/text_2_visual_novel``）
    """
    explicit = str(configured_repo or "").strip()
    if explicit and _REPO_SLUG_RE.match(explicit):
        return explicit
    if is_git_repo(root):
        code, out, _ = _run_git(root, ["remote", "get-url", "origin"])
        if code == 0 and out:
            slug = parse_repo_from_url(out)
            if slug:
                return slug
    return PUBLIC_REPO


def current_commit(root: str | Path) -> str:
    if not is_git_repo(root):
        return ""
    code, out, _ = _run_git(root, ["rev-parse", "--short=7", "HEAD"])
    return out if code == 0 else ""


def current_branch(root: str | Path) -> str:
    if not is_git_repo(root):
        return ""
    code, out, _ = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    return out if code == 0 else ""


def git_dirty_files(root: str | Path) -> list[str]:
    """回傳 ``git status --porcelain`` 的變更清單（空串列代表工作區乾淨）。"""
    if not is_git_repo(root):
        return []
    code, out, _ = _run_git(root, ["status", "--porcelain"])
    if code != 0 or not out:
        return []
    return [line for line in out.splitlines() if line.strip()]


def parse_semver(text: Any) -> tuple[int, int, int] | None:
    """解析 ``'v1.5.0'`` 或 ``'1.5.0'`` 為 ``(1, 5, 0)``；無法解析回傳 None。"""
    m = re.match(r"^\s*v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?\s*$", str(text or ""))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest: Any, current: str = VERSION) -> bool:
    lv = parse_semver(latest)
    cv = parse_semver(current)
    if lv is None or cv is None:
        return False
    return lv > cv


def _read_cache(root: str | Path) -> dict[str, Any]:
    p = Path(root) / CACHE_REL
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_cache(root: str | Path, cache: dict[str, Any]) -> None:
    p = Path(root) / CACHE_REL
    try:
        write_atomic(p, json.dumps(cache, ensure_ascii=False, indent=2))
    except OSError:
        pass


def _github_get_json(url: str, timeout: int = 6) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"T2VN/{VERSION}",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if token.strip():
        headers["Authorization"] = "Bearer " + token.strip()
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def _git_ls_remote_fallback(root: str | Path, channel: str) -> dict[str, str] | None:
    """GitHub API 遇 403（速率限制）或私有 repo 404 時，在 Git 模式下改用 ``git ls-remote`` 查詢。"""
    if not is_git_repo(root):
        return None
    if channel == "dev":
        code, out, _ = _run_git(root, ["ls-remote", "origin", "refs/heads/dev"], timeout=10)
        if code == 0 and out:
            sha = out.split()[0].strip()[:7]
            if sha:
                return {"latest_commit": sha, "release_name": "dev @ " + sha}
        return None
    code, out, _ = _run_git(root, ["ls-remote", "--tags", "--refs", "origin", "v*"], timeout=10)
    if code == 0 and out:
        tags: list[tuple[tuple[int, int, int], str, str]] = []
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 2 or "refs/tags/" not in parts[1]:
                continue
            tag = parts[1].split("refs/tags/", 1)[1].strip()
            sv = parse_semver(tag)
            if sv:
                tags.append((sv, tag.lstrip("v"), tag))
        if tags:
            tags.sort(key=lambda x: x[0], reverse=True)
            _, ver, tag = tags[0]
            return {"latest_version": ver, "release_name": tag}
    return None


def check_update(
    root: str | Path,
    channel: str = DEFAULT_CHANNEL,
    force: bool = False,
    now: float | None = None,
    repo: str = "",
) -> dict[str, Any]:
    """檢查 GitHub 最新版本（stable）或 dev 最新 commit（dev）。

    結果快取在 ``.t2vn/update_cache.json``（預設 6 小時）。
    非 Git 安裝環境自動以 stable 通道檢查 Release Zipball。
    """
    now_ts = time.time() if now is None else float(now)
    git_mode = is_git_repo(root)
    req_ch = normalize_channel(channel)
    eff_ch = req_ch if git_mode else "stable"
    resolved_repo = resolve_repo(root, repo)
    github_api = f"https://api.github.com/repos/{resolved_repo}"
    cur_sha = current_commit(root)
    cur_branch = current_branch(root)
    dirty = git_dirty_files(root)

    cache_key = f"{resolved_repo}:{eff_ch}"
    cache = _read_cache(root)
    entry = cache.get(cache_key) if isinstance(cache.get(cache_key), dict) else None
    if not force and entry and (now_ts - float(entry.get("checked_at") or 0)) < CACHE_TTL_SECONDS:
        out = dict(entry)
        out.update(
            current_version=VERSION,
            current_commit=cur_sha,
            current_branch=cur_branch,
            repo=resolved_repo,
            git_mode=git_mode,
            mode="git" if git_mode else "zip",
            channel=eff_ch,
            requested_channel=req_ch,
            dirty=bool(dirty),
            dirty_count=len(dirty),
            dirty_files=dirty[:10],
            cached=True,
        )
        if eff_ch == "stable":
            out["has_update"] = is_newer_version(out.get("latest_version"), VERSION)
        else:
            latest_sha = str(out.get("latest_commit") or "")
            out["has_update"] = bool(
                latest_sha and cur_sha and not latest_sha.startswith(cur_sha) and not cur_sha.startswith(latest_sha)
            )
        return out

    base: dict[str, Any] = {
        "current_version": VERSION,
        "current_commit": cur_sha,
        "current_branch": cur_branch,
        "repo": resolved_repo,
        "git_mode": git_mode,
        "mode": "git" if git_mode else "zip",
        "channel": eff_ch,
        "requested_channel": req_ch,
        "dirty": bool(dirty),
        "dirty_count": len(dirty),
        "dirty_files": dirty[:10],
        "checked_at": now_ts,
        "cached": False,
        "has_update": False,
        "latest_version": "",
        "latest_commit": "",
        "release_name": "",
        "changelog": "",
        "published_at": "",
        "html_url": "",
        "zipball_url": "",
        "error": "",
    }

    try:
        if eff_ch == "stable":
            data = _github_get_json(github_api + "/releases/latest")
            tag = str(data.get("tag_name") or "").strip()
            ver = tag[1:] if tag.startswith("v") else tag
            base.update(
                latest_version=ver,
                release_name=str(data.get("name") or tag).strip(),
                changelog=str(data.get("body") or "").strip(),
                published_at=str(data.get("published_at") or "").strip(),
                html_url=str(data.get("html_url") or "").strip(),
                zipball_url=str(data.get("zipball_url") or "").strip(),
                has_update=is_newer_version(ver, VERSION),
            )
        else:
            data = _github_get_json(github_api + "/commits/dev")
            sha = str(data.get("sha") or "").strip()
            short_sha = sha[:7]
            commit_obj = data.get("commit") or {}
            msg = str(commit_obj.get("message") or "").strip()
            author_obj = commit_obj.get("committer") or commit_obj.get("author") or {}
            base.update(
                latest_commit=short_sha,
                release_name="dev @ " + short_sha,
                changelog=msg,
                published_at=str(author_obj.get("date") or "").strip(),
                html_url=str(data.get("html_url") or "").strip(),
                has_update=bool(short_sha and cur_sha and short_sha != cur_sha),
            )
    except urllib.error.HTTPError as e:
        if e.code in (403, 404) and git_mode:
            fb = _git_ls_remote_fallback(root, eff_ch)
            if fb:
                base.update(fb)
                if eff_ch == "stable":
                    base["has_update"] = is_newer_version(base.get("latest_version"), VERSION)
                else:
                    latest_sha = str(base.get("latest_commit") or "")
                    base["has_update"] = bool(latest_sha and cur_sha and latest_sha != cur_sha)
                base["html_url"] = f"https://github.com/{resolved_repo}"
                base["error"] = ""
            else:
                remaining = e.headers.get("X-RateLimit-Remaining") if e.headers else None
                base["error"] = (
                    "GitHub API 已達速率限制（HTTP 403），請稍後再試或設定 GITHUB_TOKEN。"
                    if (e.code == 403 and remaining == "0")
                    else f"GitHub 回應錯誤（HTTP {e.code}）"
                )
        else:
            remaining = e.headers.get("X-RateLimit-Remaining") if e.headers else None
            base["error"] = (
                "GitHub API 已達速率限制（HTTP 403），請稍後再試或設定 GITHUB_TOKEN。"
                if (e.code == 403 and remaining == "0")
                else f"GitHub 回應錯誤（HTTP {e.code}）"
            )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        base["error"] = f"無法連線至 GitHub 檢查更新：{e}"

    if not base["error"]:
        cache[cache_key] = {
            k: base[k]
            for k in (
                "checked_at",
                "latest_version",
                "latest_commit",
                "release_name",
                "changelog",
                "published_at",
                "html_url",
                "zipball_url",
            )
        }
        _write_cache(root, cache)
    return base


def write_update_request(
    root: str | Path,
    channel: str = DEFAULT_CHANNEL,
    mode: str = "git",
    repo: str = "",
) -> Path:
    p = Path(root) / REQUEST_REL
    payload = {
        "channel": normalize_channel(channel),
        "mode": "git" if mode == "git" else "zip",
        "repo": resolve_repo(root, repo),
        "from_version": VERSION,
        "requested_at": time.time(),
    }
    write_atomic(p, json.dumps(payload, ensure_ascii=False, indent=2))
    return p


def read_update_log_tail(root: str | Path, max_lines: int = 80) -> str:
    p = Path(root) / LOG_REL
    if not p.is_file():
        return ""
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        return "".join(lines[-max_lines:])
    except OSError:
        return ""
