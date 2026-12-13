"""視覺實驗室「做成動態場景」：選項、姿勢、位置、輸出檔、錯誤輸入。"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from t2vn import art_gen, scene_lab, visual_lab
from tests.visual_lab.test_visual_lab import ASSET, env  # noqa: F401  (pytest fixture)


def add_background(config, work):
    path = work / "assets" / "bg" / "bg_room_day.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (640, 360), (120, 150, 130)).save(path)
    manifest = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
    manifest["assets"].append({"asset_id": "bg_room_day", "kind": "bg", "status": "processed", "file": "assets/bg/bg_room_day.png",
                               "names": {"zh-TW": "房間"}, "prompt_en": "room", "negative_prompt": "lowres"})
    art_gen._write_json(config, work / "manifest.json", manifest)


def test_options_come_from_scene_core(env):
    config, _, work, _ = env
    add_background(config, work)
    data = scene_lab.options()
    assert [p["id"] for p in data["poses"]] == ["stand", "sit", "recline", "lie"]
    assert {"window", "tea", "lamp", "candle"} <= {p["id"] for p in data["presets"]}
    assert {"indoor_day", "indoor_night", "candle"} <= {m["id"] for m in data["moods"]}
    assert [b["asset_id"] for b in scene_lab.backgrounds(work)] == ["bg_room_day"]


def test_build_scene_for_each_pose_and_wallpaper_engine(env):
    config, _, work, _ = env
    add_background(config, work)
    visual_lab.send(config, work, ASSET)
    heights = {}
    for pose in ("stand", "sit", "recline", "lie"):
        info = scene_lab.build(config, work, ASSET, {"bg_asset_id": "bg_room_day", "pose": pose, "position": "left",
                                                     "preset": "tea", "mood": "indoor_day", "wind": 0, "wallpaper_engine": pose == "lie"})
        html = scene_lab.html_file(work, ASSET).read_text(encoding="utf-8")
        cfg = json.loads(html.split("const CFG = ", 1)[1].split(";\n", 1)[0]) if "const CFG = " in html else None
        assert info["html"].endswith("scene/scene.html")
        if cfg:
            heights[pose] = cfg["stage"]["height"]
            assert cfg["stage"]["pose"] == pose and cfg["stage"]["feetX"] == 0.24
            assert cfg["defaults"] == {"preset": "tea", "mood": "indoor_day", "wind": 0}
    folder = scene_lab.scene_dir(work, ASSET) / "wallpaper_engine"
    assert (folder / "project.json").is_file() and (folder / "index.html").is_file()
    assert scene_lab.status(work, ASSET)["has_wallpaper_engine"]


@pytest.mark.parametrize("data", [
    {},                                                                  # 沒選背景
    {"bg_asset_id": "nope"},
    {"bg_asset_id": "bg_room_day", "pose": "fly"},
    {"bg_asset_id": "bg_room_day", "preset": "../x"},
    {"bg_asset_id": "bg_room_day", "mood": "purple"},
    {"bg_asset_id": "bg_room_day", "position": 1.5},
    {"bg_asset_id": "bg_room_day", "wind": 9},
])
def test_bad_input_is_rejected(env, data):
    config, _, work, _ = env
    add_background(config, work)
    visual_lab.send(config, work, ASSET)
    with pytest.raises(visual_lab.LabError):
        scene_lab.build(config, work, ASSET, data)


def test_api(env):
    config, book_id, work, app = env
    add_background(config, work)
    http = TestClient(app, base_url="http://127.0.0.1:7866")
    base = f"/api/books/{book_id}/lab"
    assert http.get(f"{base}/scene/options").json()["backgrounds"][0]["asset_id"] == "bg_room_day"
    assert http.post(f"{base}/{ASSET}/scene", json={"bg_asset_id": "bg_room_day"}).status_code == 400     # 還沒送進實驗室
    assert http.post(base + "/send", json={"asset_id": ASSET}).status_code == 200
    assert http.get(f"{base}/{ASSET}/scene").json()["has_scene"] is False
    assert http.get(f"{base}/{ASSET}/scene/file").status_code == 400
    r = http.post(f"{base}/{ASSET}/scene", json={"bg_asset_id": "bg_room_day", "pose": "sit", "position": "right"})
    assert r.status_code == 200 and r.json()["html"].endswith("scene.html")
    page = http.get(f"{base}/{ASSET}/scene/file")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]


def test_whole_mode_without_and_with_masks(env):
    """整張圖：不需要背景；沒有遮罩＝只做整張動態；有 mask.png／motion.png 就嵌入人物層與擺動遮罩。"""
    config, _, work, _ = env
    visual_lab.send(config, work, ASSET)
    info = scene_lab.build(config, work, ASSET, {"mode": "whole", "preset": "tea", "wind": 2})
    assert info["mode"] == "whole" and info["has_mask"] is False
    html = scene_lab.html_file(work, ASSET).read_text(encoding="utf-8")
    assert '"pose": "whole"' in html or '"pose":"whole"' in html
    folder = scene_lab.scene_dir(work, ASSET)
    base = Image.open(visual_lab.lab_dir(work, ASSET) / "base.png")
    mask = Image.new("L", base.size, 0)
    mask.paste(255, (base.width // 4, base.height // 5, base.width * 3 // 4, base.height * 9 // 10))
    mask.save(folder / "mask.png")
    mask.crop((0, 0, base.width, base.height)).save(folder / "motion.png")
    info = scene_lab.build(config, work, ASSET, {"mode": "whole", "wallpaper_engine": True})
    assert info["has_mask"] is True and info["has_motion"] is True
    assert (folder / "wallpaper_engine" / "project.json").is_file()
    with pytest.raises(visual_lab.LabError):
        scene_lab.build(config, work, ASSET, {"mode": "whole", "preset": "../x"})
