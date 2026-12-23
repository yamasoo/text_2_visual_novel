"""text_2_visual_novel 外部更新腳本（僅使用 Python 標準庫）。

由 start_studio.bat 在主程式以 Exit Code 42 結束後呼叫：
  1. 依 .t2vn/update_request.json（或 --channel）決定 stable / dev 通道。
  2. Git 模式：檢查工作區乾淨後執行 git fetch + git pull --ff-only。
  3. Zip 模式：下載最新 GitHub Release zipball，依排除清單安全覆蓋（絕不碰 works/、config.yaml、.env、venv/、.t2vn/、models/）。
  4. 比對 requirements.txt SHA-256，有變動才呼叫 pip install。
  5. 所有紀錄附加寫入 .t2vn/update.log。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_REPO = "yamasoo/text_2_visual_novel"
REQUEST_PATH = os.path.join(ROOT, ".t2vn", "update_request.json")
LOG_PATH = os.path.join(ROOT, ".t2vn", "update.log")
REQ_FILE = os.path.join(ROOT, "requirements.txt")

# Zipball 覆蓋時嚴格排除的頂層目錄與檔名
EXCLUDE_TOP_DIRS = {
    ".git", ".venv", "venv", ".t2vn", "works", "models", "build", "out",
    "reports", ".claude", "__pycache__", ".pytest_cache", ".ruff_cache", ".cache",
}
EXCLUDE_FILES = {"config.yaml", "config.yaml.bak"}
EXCLUDE_SUFFIXES = (".bak", ".pyc")


def log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def sha256_file(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_git_repo() -> bool:
    return os.path.isdir(os.path.join(ROOT, ".git")) and bool(shutil.which("git"))


def run_cmd(args: list[str], cwd: str = ROOT) -> tuple[int, str, str]:
    log("$ " + " ".join(args))
    proc = subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.stdout.strip():
        for line in proc.stdout.strip().splitlines():
            log("  " + line)
    if proc.stderr.strip():
        for line in proc.stderr.strip().splitlines():
            log("  " + line)
    return proc.returncode, proc.stdout, proc.stderr


def load_request() -> dict:
    if not os.path.isfile(REQUEST_PATH):
        return {}
    try:
        with open(REQUEST_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def remove_request() -> None:
    try:
        if os.path.isfile(REQUEST_PATH):
            os.remove(REQUEST_PATH)
    except OSError:
        pass


def should_exclude(rel_parts: list[str]) -> bool:
    if not rel_parts:
        return True
    top = rel_parts[0]
    if top in EXCLUDE_TOP_DIRS:
        return True
    if top == ".env" or top.startswith(".env."):
        return True
    if len(rel_parts) == 1 and top in EXCLUDE_FILES:
        return True
    if len(rel_parts) >= 2 and top == "vendor" and rel_parts[1] in ("fonts", "wildcards"):
        return True
    if any(p == "__pycache__" for p in rel_parts):
        return True
    if rel_parts[-1].endswith(EXCLUDE_SUFFIXES):
        return True
    return False


def update_via_git(channel: str) -> int:
    branch = "dev" if channel == "dev" else "main"
    code, out, _ = run_cmd(["git", "status", "--porcelain"])
    if code != 0:
        log("ERROR: git status failed")
        return 1
    if out.strip():
        log("ERROR: working tree has uncommitted changes; aborting update.")
        return 1

    code, _, _ = run_cmd(["git", "fetch", "origin", "--tags"])
    if code != 0:
        log("ERROR: git fetch failed")
        return 1

    code, cur_br, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    if code == 0 and cur_br.strip() != branch:
        c2, _, _ = run_cmd(["git", "checkout", branch])
        if c2 != 0:
            c2, _, _ = run_cmd(["git", "checkout", "-b", branch, f"origin/{branch}"])
            if c2 != 0:
                log(f"ERROR: failed to switch to branch {branch}")
                return 1

    code, _, _ = run_cmd(["git", "pull", "--ff-only", "origin", branch])
    if code != 0:
        log(f"ERROR: git pull --ff-only origin {branch} failed")
        return 1
    return 0


def _github_get(url: str, timeout: int = 30) -> bytes:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "T2VN-Updater"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if token.strip():
        headers["Authorization"] = "Bearer " + token.strip()
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def update_via_zip(repo: str) -> int:
    api = f"https://api.github.com/repos/{repo or DEFAULT_REPO}/releases/latest"
    log(f"Fetching release metadata from {api} ...")
    try:
        meta = json.loads(_github_get(api, timeout=15).decode("utf-8", errors="replace"))
    except Exception as e:
        log(f"ERROR: failed to fetch release metadata: {e}")
        return 1
    zip_url = str(meta.get("zipball_url") or "").strip()
    if not zip_url:
        log("ERROR: release has no zipball_url")
        return 1

    tmp_dir = tempfile.mkdtemp(prefix="t2vn_upd_")
    try:
        zip_path = os.path.join(tmp_dir, "release.zip")
        log(f"Downloading {zip_url} ...")
        with open(zip_path, "wb") as f:
            f.write(_github_get(zip_url, timeout=120))
        with zipfile.ZipFile(zip_path, "r") as zf:
            copied = 0
            for info in zf.infolist():
                if info.is_dir():
                    continue
                parts = [p for p in info.filename.replace("\\", "/").split("/") if p]
                if len(parts) <= 1:
                    continue
                rel_parts = parts[1:]  # strip GitHub's top-level <repo>-<sha>/ prefix
                if should_exclude(rel_parts):
                    continue
                if any(p == ".." for p in rel_parts):
                    continue
                dest = os.path.join(ROOT, *rel_parts)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(info, "r") as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                copied += 1
        log(f"Extracted {copied} files from release zipball.")
        return 0
    except Exception as e:
        log(f"ERROR: zipball update failed: {e}")
        return 1
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="T2VN self-updater")
    ap.add_argument("--channel", default="")
    ap.add_argument("--repo", default="")
    args = ap.parse_args(argv)

    req = load_request()
    channel = (args.channel or req.get("channel") or "stable").strip().lower()
    if channel not in ("stable", "dev"):
        channel = "stable"
    repo = (args.repo or req.get("repo") or DEFAULT_REPO).strip()
    mode = req.get("mode") or ("git" if is_git_repo() else "zip")

    log(f"=== T2VN Updater start (mode={mode}, channel={channel}, repo={repo}) ===")
    req_before = sha256_file(REQ_FILE)

    rc = update_via_git(channel) if (mode == "git" and is_git_repo()) else update_via_zip(repo)
    remove_request()
    if rc != 0:
        log(f"=== Update failed (rc={rc}) ===")
        return rc

    req_after = sha256_file(REQ_FILE)
    if req_after and req_after != req_before:
        log("requirements.txt changed; running pip install -r requirements.txt ...")
        pip_rc, _, _ = run_cmd([sys.executable, "-m", "pip", "install", "-r", REQ_FILE])
        if pip_rc != 0:
            log("WARNING: pip install exited with non-zero status")

    log("=== Update finished successfully ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
