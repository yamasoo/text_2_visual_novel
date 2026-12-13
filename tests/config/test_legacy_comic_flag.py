"""config.yaml 的 features.legacy_comic（舊版漫畫開關，2026-12-03）：解析、設定頁讀寫。"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from t2vn.config import ConfigError, parse_config
from t2vn.settings import apply_settings, read_settings


def _raw(tmp_path: Path, **extra) -> dict:
    lib = tmp_path / "library"
    lib.mkdir(exist_ok=True)
    raw = {"project_root": str(tmp_path / "proj"), "book_library": {"path": str(lib), "access": "read_only"}}
    raw.update(extra)
    return raw


def test_legacy_comic_defaults_off(tmp_path: Path) -> None:
    assert parse_config(_raw(tmp_path)).legacy_comic is False
    assert parse_config(_raw(tmp_path, features={"legacy_comic": True})).legacy_comic is True


def test_legacy_comic_must_be_bool(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        parse_config(_raw(tmp_path, features={"legacy_comic": "yes"}))
    with pytest.raises(ConfigError):
        parse_config(_raw(tmp_path, features=["legacy_comic"]))


def test_settings_toggle_round_trip(tmp_path: Path) -> None:
    (tmp_path / "proj").mkdir()
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(_raw(tmp_path), allow_unicode=True), encoding="utf-8")

    cfg = apply_settings(path, {"features": {"legacy_comic": True}})
    assert cfg.legacy_comic is True
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["features"] == {"legacy_comic": True}
    assert read_settings(cfg, path)["features"]["legacy_comic"] is True

    cfg = apply_settings(path, {"features": {"legacy_comic": False}})
    assert cfg.legacy_comic is False
    assert "features" not in yaml.safe_load(path.read_text(encoding="utf-8"))   # 預設值不寫進檔案
