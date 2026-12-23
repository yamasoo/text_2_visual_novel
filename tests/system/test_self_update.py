"""自更新模組、設定欄位、API 端點與 UI 靜態檢查測試。"""
from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from t2vn import __version__, self_update
from t2vn.config import ConfigError, parse_config
from t2vn.server import create_app
from t2vn.settings import apply_settings, read_settings


def _make_raw_config(tmp_path: Path) -> dict:
    lib = tmp_path / "lib"
    lib.mkdir(exist_ok=True)
    proj = tmp_path / "proj"
    proj.mkdir(exist_ok=True)
    return {
        "project_root": str(proj),
        "book_library": {"path": str(lib), "access": "read_only"},
        "books": [],
    }


def test_semver_and_repo_parsing():
    assert self_update.parse_semver("v1.5.0") == (1, 5, 0)
    assert self_update.parse_semver("1.6.2-beta") == (1, 6, 2)
    assert self_update.parse_semver("invalid") is None
    assert self_update.is_newer_version("1.6.0", "1.5.0") is True
    assert self_update.is_newer_version("1.5.0", "1.5.0") is False
    assert self_update.is_newer_version("1.4.9", "1.5.0") is False

    assert self_update.parse_repo_from_url("https://github.com/yamasoo/text_2_visual_novel.git") == "yamasoo/text_2_visual_novel"
    assert self_update.parse_repo_from_url("git@github.com:yamasoo/text_2_visual_novel-dev.git") == "yamasoo/text_2_visual_novel-dev"
    assert self_update.parse_repo_from_url("https://gitlab.com/foo/bar.git") == ""


def test_resolve_repo_priority(tmp_path: Path):
    # 非 git 目錄且未指定時回傳公開版預設
    assert self_update.resolve_repo(tmp_path) == self_update.PUBLIC_REPO
    # 明確指定優先
    assert self_update.resolve_repo(tmp_path, "alice/custom_repo") == "alice/custom_repo"


def test_check_update_cache_and_offline_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def fake_get(url: str, timeout: int = 6):
        calls["n"] += 1
        return {
            "tag_name": "v9.9.9",
            "name": "v9.9.9",
            "body": "release notes",
            "published_at": "2026-12-23T00:00:00Z",
            "html_url": "https://github.com/yamasoo/text_2_visual_novel/releases/tag/v9.9.9",
            "zipball_url": "https://api.github.com/repos/yamasoo/text_2_visual_novel/zipball/v9.9.9",
        }

    monkeypatch.setattr(self_update, "_github_get_json", fake_get)
    r1 = self_update.check_update(tmp_path, channel="stable", force=False, now=1000.0)
    assert r1["has_update"] is True
    assert r1["latest_version"] == "9.9.9"
    assert r1["cached"] is False
    assert calls["n"] == 1

    # TTL 內走快取不重打 API
    r2 = self_update.check_update(tmp_path, channel="stable", force=False, now=1000.0 + 60.0)
    assert r2["cached"] is True
    assert r2["has_update"] is True
    assert calls["n"] == 1

    # force=True 忽略快取
    r3 = self_update.check_update(tmp_path, channel="stable", force=True, now=1000.0 + 60.0)
    assert r3["cached"] is False
    assert calls["n"] == 2

    # 斷線時降級回傳 error，不炸例外
    def fail_net(url: str, timeout: int = 6):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(self_update, "_github_get_json", fail_net)
    r4 = self_update.check_update(tmp_path, channel="stable", force=True, now=2000.0)
    assert r4["error"]
    assert r4["has_update"] is False


def test_update_request_and_log(tmp_path: Path):
    req_path = self_update.write_update_request(tmp_path, channel="dev", mode="git", repo="yamasoo/text_2_visual_novel")
    data = json.loads(req_path.read_text(encoding="utf-8"))
    assert data["channel"] == "dev"
    assert data["mode"] == "git"
    assert data["from_version"] == __version__

    assert self_update.read_update_log_tail(tmp_path) == ""
    log_path = tmp_path / self_update.LOG_REL
    log_path.write_text("line1\nline2\n", encoding="utf-8")
    assert "line2" in self_update.read_update_log_tail(tmp_path)


def test_config_and_settings_updates_field(tmp_path: Path):
    import yaml

    raw = _make_raw_config(tmp_path)
    cfg = parse_config(raw, base_dir=tmp_path)
    assert cfg.updates == {"auto_check": True, "channel": "stable", "repo": ""}

    bad = dict(raw, updates={"channel": "nightly"})
    with pytest.raises(ConfigError):
        parse_config(bad, base_dir=tmp_path)

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    cfg2 = apply_settings(cfg_path, {"updates": {"auto_check": False, "channel": "dev"}})
    assert cfg2.updates["auto_check"] is False
    assert cfg2.updates["channel"] == "dev"
    view = read_settings(cfg2, cfg_path, 7866)
    assert view["updates"]["auto_check"] is False
    assert view["updates"]["channel"] == "dev"


def test_server_health_and_update_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = parse_config(_make_raw_config(tmp_path), base_dir=tmp_path)
    app = create_app(cfg, llm_factory=lambda *a, **kw: None)
    client = TestClient(app, base_url="http://127.0.0.1:7866")

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    body = r_health.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__

    monkeypatch.setattr(self_update, "_github_get_json", lambda url, timeout=6: {"tag_name": f"v{__version__}", "body": ""})
    r_chk = client.get("/api/system/check-update?force=1")
    assert r_chk.status_code == 200
    assert r_chk.json()["has_update"] is False

    r_log = client.get("/api/system/update-log")
    assert r_log.status_code == 200
    assert "log" in r_log.json()

    # 未透過 uvicorn_server 啟動時回 400 提示改用 start_studio.bat
    r_upd = client.post("/api/system/update", json={"channel": "stable"})
    assert r_upd.status_code == 400


def test_ui_static_links_and_cards():
    repo = Path(__file__).resolve().parents[2]
    shell_js = (repo / "ui" / "shell.js").read_text(encoding="utf-8")
    settings_js = (repo / "ui" / "page_settings.js").read_text(encoding="utf-8")
    single_js = (repo / "ui" / "page_single.js").read_text(encoding="utf-8")
    index_html = (repo / "templates" / "index.html").read_text(encoding="utf-8")

    assert "nav_foot" in shell_js
    assert "T2VN_REPO" in shell_js
    assert "T2VNUpdate" in shell_js
    assert "版本與更新" in settings_js
    assert "/ui/t2vn_update.js" in index_html
    assert "輸出影片／動圖" in single_js
    assert "匯出 MiniMax 參考幀包" in single_js
