"""publish_public／export_public 的防呆與發布流程。"""
from __future__ import annotations

import subprocess
from pathlib import Path

from tools import export_public, publish_public


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _repo(path: Path, origin: str | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "t")
    _git(path, "config", "user.email", "t@example.com")
    if origin:
        _git(path, "remote", "add", "origin", origin)
    return path


def test_is_public_remote():
    assert export_public.is_public_remote("https://github.com/yamasoo/text_2_visual_novel.git")
    assert export_public.is_public_remote("git@github.com:yamasoo/text_2_visual_novel.git")
    assert not export_public.is_public_remote("https://github.com/yamasoo/text_2_visual_novel-dev.git")
    assert not export_public.is_public_remote("")
    assert not export_public.is_public_remote(None)


def test_check_dest_refuses_overlap(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    assert export_public.check_dest(src, False, src)
    assert export_public.check_dest(src / "sub", False, src)
    assert export_public.check_dest(tmp_path, False, src)


def test_force_requires_public_git_repo(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "a.txt").write_text("x", encoding="utf-8")
    assert "不是 git repo" in export_public.check_dest(dest, True, src)
    _git(dest, "init", "-b", "main")
    assert "origin" in export_public.check_dest(dest, True, src)
    _git(dest, "remote", "add", "origin", "https://github.com/yamasoo/text_2_visual_novel.git")
    assert export_public.check_dest(dest, True, src) is None


def _git_ok(cwd: Path, *args: str) -> bool:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True).returncode == 0


def _make_source(tmp_path: Path) -> Path:
    src = _repo(tmp_path / "src")
    (src / "README.md").write_text("# demo\n", encoding="utf-8")
    (src / "ui").mkdir()
    (src / "ui" / "app.js").write_text("console.log(1)\n", encoding="utf-8")
    _git(src, "add", "-A")
    _git(src, "commit", "-m", "init")
    return src


def test_publish_dry_run_then_real_then_noop(tmp_path, monkeypatch):
    src = _make_source(tmp_path)
    bare = tmp_path / "text_2_visual_novel.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    pub = _repo(tmp_path / "pub", str(bare))
    monkeypatch.setattr(publish_public, "REPO", src)

    assert publish_public.main(["--public", str(pub), "--branch", "main", "--dry-run"]) == 0
    assert not _git_ok(bare, "rev-parse", "--verify", "refs/heads/main")

    assert publish_public.main(["--public", str(pub), "--branch", "main"]) == 0
    assert _git_ok(bare, "rev-parse", "--verify", "refs/heads/main")
    log = _git(bare, "log", "--format=%B", "-1", "main").stdout
    assert "publish: main@" in log
    assert "source: main " in log
    assert (pub / "README.md").is_file()
    assert (pub / "ui" / "app.js").is_file()

    assert publish_public.main(["--public", str(pub), "--branch", "main"]) == 0
    assert _git(bare, "rev-list", "--count", "main").stdout.strip() == "1"


def test_publish_refuses_dirty_tree(tmp_path, monkeypatch):
    src = _make_source(tmp_path)
    (src / "README.md").write_text("changed\n", encoding="utf-8")
    monkeypatch.setattr(publish_public, "REPO", src)
    assert publish_public.main(["--public", str(tmp_path / "nope")]) == 1


def test_publish_refuses_private_remote(tmp_path, monkeypatch):
    src = _make_source(tmp_path)
    pub = _repo(tmp_path / "pub", "https://github.com/yamasoo/text_2_visual_novel-dev.git")
    monkeypatch.setattr(publish_public, "REPO", src)
    assert publish_public.main(["--public", str(pub)]) == 1
