"""場景設定的「版面」選項：自動不寫進設定（頁面依圖片方向決定），完整顯示／填滿才會寫。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
nodes = pytest.importorskip("t2vn_scene.nodes")


def _config(fit_mode):
    req = nodes.T2VNSceneConfig.INPUT_TYPES()["required"]
    preset = req["preset"][0][0]
    return nodes.T2VNSceneConfig().run(preset, "依預設", -1, 0.9, 0.05, False, fit_mode)[0]


def test_config_offers_three_choices_default_auto():
    spec = nodes.T2VNSceneConfig.INPUT_TYPES()["required"]["fit_mode"]
    assert spec[0] == nodes.FIT_MODES and len(nodes.FIT_MODES) == 3
    assert spec[1]["default"].endswith("auto")


@pytest.mark.parametrize("idx,expect", [(0, "auto"), (1, "fit"), (2, "cover")])
def test_build_whole_passes_the_choice_to_assemble(monkeypatch, idx, expect):
    seen = {}
    monkeypatch.setattr(nodes, "_assemble", lambda *a, **k: seen.update(k) or ("x.html", ""))
    rng = np.random.default_rng(1)
    img = (rng.random((1, 64, 48, 3))).astype(np.float32)          # 直圖、非純色
    nodes.T2VNSceneBuildWhole().run(img, _config(nodes.FIT_MODES[idx]), "t")
    assert str(seen["fit_mode"]).split("|")[-1].strip() == expect


def test_assemble_only_writes_forced_modes():
    import inspect

    src = inspect.getsource(nodes._assemble)
    assert 'fit in ("fit", "cover")' in src or "fit in ('fit', 'cover')" in src
