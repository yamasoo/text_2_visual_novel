"""把私有 repo 的 HEAD 匯出，commit 到公開 repo 的分支上並 push（不 checkout 公開工作樹）。

用法：
    python tools/publish_public.py              # 匯出目前分支的 HEAD → 公開 repo 的 main
    python tools/publish_public.py --dry-run    # 只算差異，不 push
    python tools/publish_public.py --public ..\\text_2_visual_novel_public --branch main

流程：
1. 私有樹要乾淨（不然拒絕；--allow-dirty 才放行），來源是 HEAD 的 detached worktree
   （等同 checkout，保留 autocrlf／.gitattributes 的結果；不是磁碟現況）。
2. 在暫存資料夾做白名單匯出＋改寫＋FORBIDDEN 掃描（沿用 tools/export_public.py）。
3. 用 git plumbing（暫存 GIT_INDEX_FILE ＋ --work-tree）在公開 repo 的 origin/<branch> 上建立
   commit，再 push <commit>:refs/heads/<branch>；不動公開 repo 的工作樹與分支指標。
4. 公開工作樹若乾淨且正停在同一分支，push 後自動 reset --hard 到 origin/<branch>。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from tools import export_public
except ImportError:  # python tools/publish_public.py
    import export_public

REPO = Path(__file__).resolve().parents[1]
DEFAULT_PUBLIC = REPO.parent / "text_2_visual_novel_public"


def _git(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, check: bool = True):
    r = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失敗：{(r.stderr or r.stdout).strip()}")
    return r


def snapshot_head(src: Path, dest: Path, sha: str) -> None:
    """把 src 的 sha 展開成 detached worktree（檔案內容與 checkout 相同）。"""
    subprocess.run(["git", "-C", str(src), "worktree", "add", "--detach", "--quiet", str(dest), sha],
                   capture_output=True, check=True)


def drop_snapshot(src: Path, dest: Path) -> None:
    subprocess.run(["git", "-C", str(src), "worktree", "remove", "--force", str(dest)],
                   capture_output=True, check=False)


def normalize_eol(out: Path) -> int:
    """把匯出樹的文字檔一律改回 LF（Windows checkout 會給 CRLF，公開 repo 的 blob 是 LF）。"""
    changed = 0
    for path in out.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in export_public.TEXT_SUFFIXES:
            continue
        raw = path.read_bytes()
        fixed = raw.replace(b"\r\n", b"\n")
        if fixed != raw:
            path.write_bytes(fixed)
            changed += 1
    return changed


def publish_into(pub: Path, snap: Path, out: Path, scratch: Path, branch: str, sha: str, *,
                 src_branch: str, message: str = "", dry_run: bool = False) -> int:
    """snap（HEAD 快照）→ 匯出到 out → 在 pub 的 origin/<branch> 上建 commit → push（branch 是公開 repo 的分支）。"""
    gitdir = pub / ".git"
    print("[2/4] 匯出＋改寫＋掃描 …")
    rc = export_public.export(out, force=False, git=False, source=snap)
    if rc != 0:
        print("[error] 匯出失敗（見上面訊息）；沒有 push", file=sys.stderr)
        return 1
    files = sum(1 for p in out.rglob("*") if p.is_file())
    normalize_eol(out)

    env = os.environ.copy()
    env["GIT_INDEX_FILE"] = str(scratch / "index")
    base = ["--git-dir", str(gitdir), "--work-tree", str(out)]
    try:
        _git([*base, "add", "-A"], cwd=out, env=env)
        tree = _git([*base, "write-tree"], cwd=out, env=env).stdout.strip()
        _git(["--git-dir", str(gitdir), "fetch", "origin",
              f"+refs/heads/{branch}:refs/remotes/origin/{branch}"], check=False)
        r = _git(["--git-dir", str(gitdir), "rev-parse", "--verify",
                  f"refs/remotes/origin/{branch}"], check=False)
        parent = r.stdout.strip() if r.returncode == 0 else ""
        if parent:
            ptree = _git(["--git-dir", str(gitdir), "rev-parse", f"{parent}^{{tree}}"]).stdout.strip()
            if ptree == tree:
                print(f"[ok] 沒有變更：匯出內容與 origin/{branch} 相同")
                return 0
        title = message or f"publish: {src_branch}@{sha[:7]}"
        msg = f"{title}\n\nsource: {src_branch} {sha}\nexported: {files} files\n"
        cargs = ["--git-dir", str(gitdir), "commit-tree", tree]
        if parent:
            cargs += ["-p", parent]
        cargs += ["-m", msg]
        commit = _git(cargs).stdout.strip()
        if parent:
            stat = _git(["--git-dir", str(gitdir), "diff", "--stat", parent, commit]).stdout.strip()
        else:
            stat = _git(["--git-dir", str(gitdir), "show", "--stat", "--format=", commit]).stdout.strip()
        print(stat.splitlines()[-1] if stat else "(new commit)")
    except RuntimeError as error:
        print(f"[error] {error}", file=sys.stderr)
        return 1
    if dry_run:
        print(f"[dry-run] 會 push {commit[:7]} → origin/{branch}；沒有實際推送")
        return 0
    print(f"[3/4] push {commit[:7]} → origin/{branch} …")
    try:
        _git(["--git-dir", str(gitdir), "push", "origin", f"{commit}:refs/heads/{branch}"])
    except RuntimeError as error:
        print(f"[error] {error}", file=sys.stderr)
        return 1

    print("[4/4] 更新公開工作樹（若乾淨且在同一分支）…")
    cur = _git(["-C", str(pub), "branch", "--show-current"], check=False).stdout.strip()
    wt = _git(["-C", str(pub), "status", "--porcelain"], check=False).stdout.strip()
    if cur == branch and not wt:
        _git(["-C", str(pub), "fetch", "origin", branch], check=False)
        _git(["-C", str(pub), "reset", "--hard", f"origin/{branch}"], check=False)
        print(f"[ok] 公開工作樹已更新到 origin/{branch}")
    else:
        print(f"[note] 公開工作樹在 {cur or '(detached)'!r} 分支或有未提交改動，未動它；要同步請 git -C \"{pub}\" switch {branch} && git pull --ff-only")
    print(f"[ok] 已發佈 {src_branch}@{sha[:7]} → origin/{branch}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Publish the private repo HEAD to the public repo.")
    ap.add_argument("--public", default=str(DEFAULT_PUBLIC), help="公開版 checkout 路徑")
    ap.add_argument("--branch", default="main", help="公開 repo 的目標分支（預設 main）")
    ap.add_argument("--message", default="", help="commit 標題（預設 publish: <branch>@<sha>）")
    ap.add_argument("--dry-run", action="store_true", help="只匯出與計算差異，不 push")
    ap.add_argument("--allow-dirty", action="store_true", help="允許私有樹有未提交的改動（仍然只發佈 HEAD）")
    args = ap.parse_args(argv)

    src = REPO
    pub = Path(args.public).resolve()
    try:
        dirty = _git(["status", "--porcelain"], cwd=src).stdout.strip()
        if dirty and not args.allow_dirty:
            print("[error] 私有 repo 有未提交的改動；先 commit，或用 --allow-dirty（發佈的仍是 HEAD）", file=sys.stderr)
            return 1
        src_branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=src).stdout.strip()
        sha = _git(["rev-parse", "HEAD"], cwd=src).stdout.strip()
    except RuntimeError as error:
        print(f"[error] {error}", file=sys.stderr)
        return 1
    if not (pub / ".git").is_dir():
        print(f"[error] 找不到公開 repo：{pub}", file=sys.stderr)
        return 1
    url = _git(["-C", str(pub), "remote", "get-url", "origin"], check=False).stdout.strip()
    if not export_public.is_public_remote(url):
        print(f"[error] {pub} 的 origin 不是公開 repo：{url!r}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="t2vn_publish_") as td_name:
        td = Path(td_name)
        snap, out = td / "snap", td / "out"
        out.mkdir()
        print(f"[1/4] 取快照 {src_branch}@{sha[:7]} …")
        try:
            snapshot_head(src, snap, sha)
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or b"").decode("utf-8", "replace").strip()
            print(f"[error] 無法建立 HEAD 快照：{detail}", file=sys.stderr)
            return 1
        try:
            return publish_into(pub, snap, out, td, args.branch, sha, src_branch=src_branch,
                                message=args.message, dry_run=args.dry_run)
        finally:
            drop_snapshot(src, snap)


if __name__ == "__main__":
    raise SystemExit(main())
