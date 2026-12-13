"""t2vn_cg 差分圖 AVG 場景打包器與單檔 HTML 驗證測試。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image, ImageDraw

from t2vn_cg import build_demo, extract_diff_patch, init_manifest, load_manifest, pack_folder


def _extract_embedded_json(html: str, marker: str) -> dict:
    """從封裝好的 HTML 取出注入的 CONFIG 或 ASSETS JSON。"""
    m = re.search(rf"const {marker} = (\{{.*?\}});", html, flags=re.DOTALL)
    assert m is not None, f"HTML 中找不到 {marker}"
    return json.loads(m.group(1))


def test_extract_diff_patch_rgb_auto_crop():
    base = Image.new("RGB", (400, 300), (40, 40, 60))
    var = base.copy()
    d = ImageDraw.Draw(var)
    d.rectangle([150, 80, 210, 120], fill=(240, 120, 140))

    res = extract_diff_patch(base, var, diff_mode="auto", pad=4)
    assert res is not None
    patch, rect = res
    assert patch.mode == "RGBA"
    # 裁切後的局部區塊應遠小於整張圖
    assert patch.width < 120 and patch.height < 90
    assert 0.30 <= rect[0] <= 0.40
    assert 0.20 <= rect[1] <= 0.30
    assert 0.14 <= rect[2] <= 0.25
    assert 0.12 <= rect[3] <= 0.25


def test_extract_diff_patch_rgba_overlay():
    base = Image.new("RGB", (400, 300), (30, 30, 30))
    overlay = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    d.ellipse([20, 20, 60, 60], fill=(200, 240, 255, 220))

    res = extract_diff_patch(base, overlay, diff_mode="auto", pad=2)
    assert res is not None
    patch, rect = res
    assert patch.width < 60 and patch.height < 60
    assert rect[0] < 0.1 and rect[1] < 0.1


def test_extract_diff_patch_identical_returns_none():
    base = Image.new("RGB", (200, 200), (80, 90, 100))
    assert extract_diff_patch(base, base.copy(), diff_mode="diff") is None


def test_init_manifest_and_pack_folder(tmp_path: Path):
    src = tmp_path / "cg_src"
    src.mkdir()
    base = Image.new("RGB", (320, 180), (50, 50, 70))
    base.save(src / "base.png")

    expr = base.copy()
    ImageDraw.Draw(expr).rectangle([120, 40, 180, 80], fill=(245, 160, 170))
    expr.save(src / "expr_blush.png")

    sweat = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
    ImageDraw.Draw(sweat).ellipse([100, 50, 120, 80], fill=(220, 240, 255, 210))
    sweat.save(src / "fx_sweat.png")

    manifest = init_manifest(src, title="測試差分", write=True)
    assert manifest["base"] == "base.png"
    group_ids = [g["id"] for g in manifest["groups"]]
    assert "expression" in group_ids
    assert "overlays" in group_ids

    loaded, root = load_manifest(src)
    assert root == src
    assert loaded["title"] == "測試差分"

    out_html = tmp_path / "out.html"
    pack_folder(src, out_html)
    html = out_html.read_text(encoding="utf-8")
    assert "/*__CG_CONFIG__*/null" not in html
    assert "/*__CG_ASSETS__*/null" not in html

    cfg = _extract_embedded_json(html, "CFG")
    assets = _extract_embedded_json(html, "ASSETS")
    assert cfg["title"] == "測試差分"
    assert len(cfg["layers"]) == 2
    assert "base" in assets
    for layer in cfg["layers"]:
        assert layer["key"] in assets
        assert assets[layer["key"]].startswith("data:image/webp;base64,")
        # 確認局部裁切生效（寬高皆小於整張圖）
        assert layer["rect"][2] < 0.5 and layer["rect"][3] < 0.5


def test_build_demo_end_to_end(tmp_path: Path):
    out_html = tmp_path / "demo.html"
    work_dir = tmp_path / "demo_src"
    build_demo(out_html, work_dir=work_dir)

    assert out_html.is_file()
    assert (work_dir / "scene.json").is_file()
    html = out_html.read_text(encoding="utf-8")
    cfg = _extract_embedded_json(html, "CFG")
    assets = _extract_embedded_json(html, "ASSETS")

    assert cfg["id"] == "demo_avg_cg"
    assert cfg["ctrl"]["motion"] is True
    assert cfg["ctrl"]["jiggle"] is True
    assert cfg["face"]["eyes"] is not None
    assert cfg["face"]["mouth"] is not None
    assert len(cfg["script"]) == 5
    assert len(cfg["layers"]) == 5  # outfit_half + expr_blush + expr_ecstatic + fx_blush + fx_sweat
    assert "ctrl" in assets
    # 體積檢查：全套 960x540 + 5 組差分 + 眼口 + 2 遮罩，封裝成單檔應遠小於 500 KB
    assert out_html.stat().st_size < 500 * 1024


def test_auto_scene_three_track_classification():
    from t2vn_cg import auto_scene

    act = auto_scene.classify("1girl, katana, sparks, dynamic pose")
    assert act["genre"] == "sword" and act["track"] == "action"

    # 非戰鬥圖預設走 drama，不再誤判為刀劍
    drama = auto_scene.classify("1girl, classroom, window, smiling")
    assert drama["genre"] == "drama" and drama["track"] == "drama"

    # allow_adult=False（預設 SFW）時，成人標籤不會觸發 adult 軌道
    nsfw_blocked = auto_scene.classify("1girl, nsfw, ahegao, fellatio")
    assert nsfw_blocked["genre"] == "drama" and nsfw_blocked["track"] == "drama"

    # allow_adult=True 時才啟用 adult 軌道
    nsfw_on = auto_scene.classify("1girl, nsfw, ahegao, fellatio", allow_adult=True)
    assert nsfw_on["genre"] == "adult" and nsfw_on["track"] == "adult"

    # 檢查劇本與 manifest 輸出帶入 adult_mode / track 與新演出
    im = Image.new("RGB", (640, 800), (40, 30, 50))
    m_drama = auto_scene.make_manifest(im, drama, "daily", "base.png")
    assert m_drama["track"] == "drama" and m_drama["adult_mode"] is False
    m_adult = auto_scene.make_manifest(im, nsfw_on, "r18_test", "base.png")
    assert m_adult["track"] == "adult" and m_adult["adult_mode"] is True
    assert any("loupe" in s for s in m_adult["script"])


def test_adult_mode_feature_flag_default_and_save(tmp_path: Path):
    import yaml
    from t2vn.config import parse_config
    from t2vn.settings import apply_settings, read_settings

    (tmp_path / "proj").mkdir()
    lib = tmp_path / "lib"
    lib.mkdir()
    raw = {"project_root": str(tmp_path / "proj"), "book_library": {"path": str(lib), "access": "read_only"}}
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")

    loaded = parse_config(raw)
    assert loaded.adult_mode is False
    assert read_settings(loaded, cfg_file)["features"]["adult_mode"] is False

    # 開啟 adult_mode
    loaded_on = apply_settings(cfg_file, {"features": {"adult_mode": True}})
    assert loaded_on.adult_mode is True
    assert read_settings(loaded_on, cfg_file)["features"]["adult_mode"] is True
    assert yaml.safe_load(cfg_file.read_text(encoding="utf-8"))["features"] == {"adult_mode": True}

    # 關閉 adult_mode（不殘留在檔案中）
    loaded_off = apply_settings(cfg_file, {"features": {"adult_mode": False}})
    assert loaded_off.adult_mode is False
    assert "features" not in yaml.safe_load(cfg_file.read_text(encoding="utf-8"))


def test_adult_closeup_emotions_and_inpaint_helpers():
    import numpy as np
    from t2vn import avg_lab

    # 成人向特寫表情僅在 r18 提示詞中開放
    meta = {"prompt": {"positive": "1girl"}, "info": {"genre": "drama", "label": "日常"}, "size": [896, 1152]}
    msg_sfw = avg_lab.build_messages(meta, rating="all")[1]["content"]
    msg_r18 = avg_lab.build_messages(meta, rating="r18")[1]["content"]
    assert "rolling_eyes" not in msg_sfw
    assert "rolling_eyes" in msg_r18 and "tongue_out" in msg_r18

    # 靠上緣的臉框裁切不會超出頂邊（避免灰邊干擾）
    crop = avg_lab._crop_square([0.42, 0.04, 0.58, 0.16], (896, 1152))
    assert crop[0] >= 0 and crop[1] >= 0 and crop[2] <= 896 and crop[3] <= 1152

    # 外圈校色應修正亮度漂移
    base = Image.new("RGB", (200, 200), (200, 170, 150))
    shifted = Image.new("RGB", (200, 200), (215, 185, 165))  # +15 偏亮
    mask = Image.new("L", (200, 200), 0)
    ImageDraw.Draw(mask).ellipse([70, 70, 130, 130], fill=255)
    fixed = avg_lab._match_ring_color(base, shifted, mask)
    arr = np.asarray(fixed, dtype=np.float32)
    assert abs(arr[100, 100, 0] - 200) < 2.0


