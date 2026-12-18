"""t2vn_scene（動態場景）：地圖、組裝、Wallpaper Engine 匯出、ComfyUI 節點、workflow 連線一致性。"""
import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from t2vn_scene import scene_core

ROOT = Path(__file__).resolve().parents[2] / "t2vn_scene"


def bg_image(w=640, h=360):
    im = Image.new("RGB", (w, h), (120, 170, 230))                    # 天空
    ImageDraw.Draw(im).rectangle([0, int(h * 0.55), w, h], fill=(70, 110, 60))
    return im


def sprite(w=80, h=160):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle([20, 10, 60, h - 1], fill=(200, 30, 30, 255))
    return im


def config_of(html):
    return json.loads(re.search(r"const CFG = (\{.*?\});\nconst ASSETS", html, re.S).group(1))


def test_maps_depth_sky_and_water_default_off():
    m = scene_core.make_maps(bg_image())
    assert m.size[0] == 960 and m.mode == "RGB"
    r, g, b = (np.asarray(c, dtype=np.float32) for c in m.split())
    assert r[-5].mean() > r[5].mean() + 40        # 越下面越近
    assert b[10].mean() > b[-10].mean() + 40      # 天空遮罩在上面
    assert g.max() == 0                            # 水面預設不猜


def test_maps_uses_external_depth():
    depth = Image.linear_gradient("L").resize((640, 360)).rotate(180)   # 上面白、下面黑（和預設相反）
    m = scene_core.make_maps(bg_image(), depth=depth)
    r = np.asarray(m.split()[0], dtype=np.float32)
    assert r[5].mean() > r[-5].mean() + 40


def test_build_without_and_with_character():
    html = scene_core.build_html(bg_image(), name="t")
    cfg = config_of(html)
    assert cfg["character"] is None and "data:image/jpeg;base64," in html and "/*__" not in html.split("const ASSETS")[0][-200:]
    html = scene_core.build_html(bg_image(), character=sprite(), eyes=sprite(), sun=(0.8, 0.1), stage={"height": 0.7}, defaults={"preset": "snow", "wind": 3})
    cfg = config_of(html)
    assert cfg["character"] == {"aspect": 0.5, "w": 80, "h": 160, "eyes": True, "mouth": False}
    assert cfg["stage"]["height"] == 0.7 and cfg["stage"]["feetX"] == 0.58 and cfg["sun"] == [0.8, 0.1]
    assert cfg["defaults"] == {"preset": "snow", "wind": 3}


def test_layer_size_mismatch_is_rejected():
    with pytest.raises(ValueError):
        scene_core.build_html(bg_image(), character=sprite(), eyes=sprite(40, 80))


def test_every_preset_and_mood_in_python_exists_in_the_template():
    html = (ROOT / "template.html").read_text(encoding="utf-8")
    for k in scene_core.PRESET_IDS:
        assert re.search(rf"\b{k}:\s*\{{ name:", html), k
    for k in scene_core.MOOD_IDS:
        assert re.search(rf"\b{k}:\s*\{{ name:", html), k


def test_wallpaper_engine_project(tmp_path):
    html = scene_core.build_html(bg_image(), defaults={"preset": "rain", "wind": 4})
    out = scene_core.export_wallpaper_engine(html, tmp_path / "we", title="雨", preview=bg_image(), defaults={"preset": "rain", "wind": 4})
    proj = json.loads((out / "project.json").read_text(encoding="utf-8"))
    assert proj["type"] == "web" and proj["file"] == "index.html" and (out / "index.html").is_file() and (out / "preview.jpg").is_file()
    props = proj["general"]["properties"]
    assert props["preset"]["value"] == "rain" and props["wind"]["value"] == 4
    assert {o["value"] for o in props["preset"]["options"]} == set(scene_core.PRESET_IDS)
    # 範本裡真的有讀這些屬性
    for key in props:
        assert f"p.{key}" in html or key == "preset" or key == "mood", key


def test_comfy_nodes_round_trip(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(from_numpy=lambda a: a))
    from t2vn_scene import nodes
    monkeypatch.setattr(nodes, "_out_dir", lambda: tmp_path)
    bg = np.asarray(bg_image(), dtype=np.float32)[None] / 255
    ch = np.asarray(sprite(), dtype=np.float32)[None] / 255                 # 4 通道（RGBA VAE 的輸出）
    maps, = nodes.T2VNSceneMaps().run(bg)
    assert maps.shape[-1] == 3
    out = nodes.T2VNSceneBuild().run(bg, "測試/場景", "春·櫻吹雪 | sakura", "黃昏 | dusk", 3, 0.9, 0.05, 0.58, 0.935, 0.82, True, maps=maps, character=ch, clean_character=False)
    path, we = (Path(x) for x in out["result"])
    cfg = config_of(path.read_text(encoding="utf-8"))
    assert cfg["defaults"] == {"preset": "sakura", "mood": "dusk", "wind": 3} and cfg["character"]["w"] == 80
    assert (we / "project.json").is_file()
    # LoadImage 風格：RGB＋遮罩（1＝透明）
    mask = 1 - ch[0, ..., 3][None]
    out = nodes.T2VNSceneBuild().run(bg, "x", "晴·光塵 | clear", "依預設", -1, 0.9, 0.05, 0.58, 0.935, 0.82, False, character=ch[..., :3], character_mask=mask)
    assert config_of(Path(out["result"][0]).read_text(encoding="utf-8"))["defaults"] == {"preset": "clear"}
    # 不存在的實驗室資料夾要講清楚
    with pytest.raises(FileNotFoundError):
        nodes.T2VNSceneBuild().run(bg, "x", "晴·光塵 | clear", "依預設", -1, 0.9, 0.05, 0.58, 0.935, 0.82, False, lab_folder=str(tmp_path / "nope"))


def test_workflow_files_are_internally_consistent():
    spec = importlib.util.spec_from_file_location("make_workflows", ROOT.parent / "tools" / "make_scene_workflows.py")
    mw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mw)
    files = sorted((ROOT.parent / "workflows").glob("scene_*.json"))
    assert files, "workflows/ 底下沒有任何 scene_*.json"
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        assert mw.check(d, f.name), f.name
    # 節點在 workflow 裡的名字和實際註冊的一致（以實際存在的 workflow 檔為準，不在測試裡寫死數量）
    from t2vn_scene import nodes
    registered = set(nodes.NODE_CLASS_MAPPINGS)
    names = set()
    for f in files:
        names |= {n["type"] for n in json.loads(f.read_text(encoding="utf-8"))["nodes"] if n["type"].startswith("T2VN_")}
    assert names <= registered, names - registered
    assert {"T2VN_SceneMaps", "T2VN_SceneBuild", "T2VN_SceneRender"} <= names


def test_render_one_frame_if_a_browser_is_available(tmp_path):
    pytest.importorskip("playwright")
    from playwright.sync_api import sync_playwright
    html = tmp_path / "s.html"
    html.write_text(scene_core.build_html(bg_image(), character=sprite()), encoding="utf-8")
    try:
        with sync_playwright() as p:
            for kw in ({"channel": "chrome"}, {"channel": "msedge"}, {}):
                try:
                    br = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"], **kw)
                    break
                except Exception:  # noqa: BLE001
                    br = None
            if br is None:
                pytest.skip("找不到瀏覽器")
            pg = br.new_page(viewport={"width": 320, "height": 180})
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(html.as_uri() + "?manual=1&ui=0&loop=4&preset=snow")
            pg.wait_for_function("window.__ready===true", timeout=60000)
            a = pg.evaluate("window.__renderAt(0)")
            b = pg.evaluate("window.__renderAt(1.5)")
            br.close()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"無法啟動 WebGL：{e}")
    assert not errors and a.startswith("data:image/png") and a != b


def test_clean_character_removes_haze_shadow_and_position_map():
    from PIL import ImageDraw
    sc = scene_core
    im = Image.new("RGBA", (400, 800), (0, 0, 0, 0))
    a = np.asarray(im).copy()
    a[..., 3] = 40                                   # 全圖淡霧（= 四角方框）
    im = Image.fromarray(a, "RGBA")
    d = ImageDraw.Draw(im)
    d.rectangle((170, 100, 230, 700), fill=(240, 200, 170, 255))            # 身體
    d.ellipse((60, 690, 340, 740), fill=(150, 145, 175, 255))               # 腳底橢圓影子
    out, rep = sc.clean_character(im)
    al = np.asarray(out.getchannel("A"))
    assert al[:20, :20].max() == 0 and al[-20:, -20:].max() == 0             # 底噪清掉
    assert al[400, 200] == 255                                               # 身體還在
    assert al[715, 80] == 0 and al[715, 320] == 0                            # 影子兩端清掉
    assert sc.POSITIONS["left"] < sc.POSITIONS["center"] < sc.POSITIONS["right"]
    html = sc.build_html(Image.new("RGB", (64, 36), (90, 120, 90)), character=im, clean=True, stage={"feetX": sc.POSITIONS["left"]})
    assert '"feetX": 0.24' in html


def test_poses_and_indoor_presets():
    sc = scene_core
    assert list(sc.POSES) == ["stand", "sit", "recline", "lie"]
    im = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    from PIL import ImageDraw
    ImageDraw.Draw(im).rectangle((20, 60, 380, 190), fill=(200, 150, 150, 255))        # 橫躺的身體
    bg = Image.new("RGB", (64, 36), (90, 120, 90))
    for pose in sc.POSES:
        html = sc.build_html(bg, character=im, pose=pose, stage={"feetX": 0.5}, clean=True)
        cfg = config_of(html)
        assert cfg["stage"]["pose"] == pose and "width" not in cfg["stage"]
        assert cfg["character"]["w"] < 400 and cfg["character"]["h"] < 200               # 裁到角色範圍
    lie = config_of(sc.build_html(bg, character=im, pose="lie", clean=True))["stage"]
    assert abs(lie["height"] * lie_aspect(lie, bg) - 0.56) < 0.02                      # 躺：寬度占背景寬度約 0.56
    for key in ("window", "tea", "lamp", "candle"):
        assert key in sc.PRESET_IDS and f"{key}:" in (sc.TEMPLATE.read_text(encoding="utf-8"))


def lie_aspect(stage, bg):
    return 360 / 130 / (bg.width / bg.height)          # 裁後寬高比 ÷ 背景寬高比（cw = ch * aspect / bgAspect）


def test_explicit_width_sets_size_for_any_pose():
    from PIL import ImageDraw
    im = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle((0, 40, 399, 199), fill=(200, 150, 150, 255))
    bg = Image.new("RGB", (160, 90), (90, 120, 90))
    cfg = config_of(scene_core.build_html(bg, character=im, pose="lie", stage={"width": 0.9}, clean=True))
    ch = cfg["character"]
    assert abs(cfg["stage"]["height"] * ch["aspect"] / (160 / 90) - 0.9) < 0.02 and "width" not in cfg["stage"]


def test_simple_node_uses_pose_defaults_and_offsets(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(from_numpy=lambda a: a))
    from t2vn_scene import nodes
    monkeypatch.setattr(nodes, "_out_dir", lambda: tmp_path)
    sc = scene_core
    st = sc.pose_stage("lie", "left", 0.05, 1.5, -0.02)
    assert st["feetX"] == 0.29 and abs(st["width"] - 0.84) < 1e-6 and abs(st["feetY"] - 0.86) < 1e-6 and "height" not in st
    assert "width" not in sc.pose_stage("stand") and sc.pose_stage("stand")["height"] == 0.82
    bg = np.asarray(bg_image(), dtype=np.float32)[None] / 255
    ch = np.asarray(sprite(), dtype=np.float32)[None] / 255
    out = nodes.T2VNSceneBuildSimple().run(bg, "簡易", "室內·窗光塵 | window", "依預設", -1, "躺 | lie", "右 | right", 0.0, 1.0, 0.0, False, character=ch)
    cfg = config_of(Path(out["result"][0]).read_text(encoding="utf-8"))
    assert cfg["stage"]["pose"] == "lie" and cfg["stage"]["feetX"] == 0.76 and cfg["defaults"]["preset"] == "window"
    assert "T2VN_SceneBuildSimple" in nodes.NODE_CLASS_MAPPINGS


def test_whole_image_nodes_with_and_without_mask(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(from_numpy=lambda a: a))
    from t2vn_scene import nodes
    monkeypatch.setattr(nodes, "_out_dir", lambda: tmp_path)
    img = np.asarray(bg_image(), dtype=np.float32)[None] / 255
    h, w = img.shape[1:3]
    cfg, = nodes.T2VNSceneConfig().run("室內·窗光塵 | window", "依預設", 2, 0.8, 0.1, False)
    assert cfg["preset"].endswith("window") and cfg["wind_level"] == 2
    out = nodes.T2VNSceneBuildWhole().run(img, cfg, "整張無遮罩")
    c1 = config_of(Path(out["result"][0]).read_text(encoding="utf-8"))
    assert c1["character"] is None and c1["defaults"]["preset"] == "window"
    mask = np.zeros((1, h, w), dtype=np.float32)
    mask[0, h // 4: h * 3 // 4, w // 3: w * 2 // 3] = 1.0
    out = nodes.T2VNSceneBuildWhole().run(img, cfg, "整張有遮罩", character_mask=mask)
    c2 = config_of(Path(out["result"][0]).read_text(encoding="utf-8"))
    assert c2["stage"]["pose"] == "whole" and c2["stage"]["height"] == 1.0
    assert abs(c2["character"]["aspect"] - w / h) < 1e-3 and c2["character"]["eyes"] is False
    plate, char = scene_core.whole_layers(Image.fromarray((img[0] * 255).astype(np.uint8)), Image.fromarray((mask[0] * 255).astype(np.uint8)))
    assert char.getpixel((w // 2, h // 2))[3] == 255 and char.getpixel((2, 2))[3] == 0 and plate.size == (w, h)
    assert "T2VN_SceneConfig" in nodes.NODE_CLASS_MAPPINGS and "T2VN_SceneBuildWhole" in nodes.NODE_CLASS_MAPPINGS


def test_whole_layers_guards_and_band_plate():
    import pytest
    w, h = 400, 225
    im = Image.fromarray((np.random.RandomState(1).rand(h, w, 3) * 255).astype(np.uint8))
    with pytest.raises(ValueError):
        scene_core.whole_layers(Image.new("RGB", (w, h), (255, 255, 255)), None)
    huge = Image.new("L", (w, h), 255)                         # 遮罩佔滿畫面 → 忽略
    plate, char = scene_core.whole_layers(im, huge)
    assert char is None and plate.size == (w, h)
    m = np.zeros((h, w), np.uint8)
    m[50:180, 100:300] = 255
    plate, char = scene_core.whole_layers(im, Image.fromarray(m))
    a, p0 = np.asarray(plate).astype(int), np.asarray(im).astype(int)
    assert char is not None and np.abs(a[115, 200] - p0[115, 200]).sum() == 0        # 人物內部不動
    assert np.abs(a[52, 200] - p0[52, 200]).sum() > 0                                # 邊緣內側一圈被換掉
    assert np.abs(a[10, 10] - p0[10, 10]).sum() == 0                                 # 人物外不動


def test_whole_node_keeps_colors_and_soft_alpha(tmp_path, monkeypatch):
    """回歸：PIL 圖不可被當成 0–1 張量再乘 255（會整張變白、透明度變成非 0 即 255）。"""
    import base64, io as _io, re as _re
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(from_numpy=lambda a: a))
    from t2vn_scene import nodes
    monkeypatch.setattr(nodes, "_out_dir", lambda: tmp_path)
    img = np.random.RandomState(3).rand(1, 270, 480, 3).astype(np.float32)
    mask = np.zeros((1, 270, 480), np.float32)
    mask[0, 60:200, 100:300] = 1
    cfg = {"preset": "晴·光塵 | clear", "mood": "依預設", "wind_level": -1, "sun": (0.9, 0.05), "export_wallpaper_engine": False}
    for mk in (None, mask):
        out = nodes.T2VNSceneBuildWhole().run(img, cfg, "色彩", character_mask=mk)
        html = Path(out["result"][0]).read_text(encoding="utf-8")
        assets = json.loads(_re.search(r"const ASSETS\s*=\s*(\{.*?\});\n", html, _re.S).group(1))
        dec = lambda k: Image.open(_io.BytesIO(base64.b64decode(assets[k].split(",", 1)[1])))
        assert abs(np.asarray(dec("bg").convert("RGB")).mean() - img.mean() * 255) < 12
        if mk is not None:
            base = np.asarray(dec("base").convert("RGBA")).astype(float)
            inside = base[100:160, 150:250]
            assert abs(inside[..., :3].mean() - img.mean() * 255) < 12 and inside[..., 3].min() > 250
            assert len(np.unique(base[..., 3])) > 2                    # 邊緣有羽化，不是只有 0／255


def test_whole_layers_accepts_large_mask_below_cover_limit():
    w, h = 400, 225
    im = Image.fromarray((np.random.RandomState(5).rand(h, w, 3) * 255).astype(np.uint8))
    m = np.zeros((h, w), np.uint8)
    m[20:h, :] = 255                                           # 約 91%：躺滿畫面的人物
    _plate, char = scene_core.whole_layers(im, Image.fromarray(m))
    assert char is not None
    _plate, char = scene_core.whole_layers(im, Image.fromarray(m), max_cover=0.8)
    assert char is None


def test_whole_node_motion_mask_embeds_and_flags(tmp_path, monkeypatch):
    """擺動遮罩：有人物層才嵌入；樣板有 uMotion；沒接遮罩時 character.motion 為假。"""
    import base64, io as _io, re as _re
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(from_numpy=lambda a: a))
    from t2vn_scene import nodes
    monkeypatch.setattr(nodes, "_out_dir", lambda: tmp_path)
    img = np.random.RandomState(4).rand(1, 270, 480, 3).astype(np.float32)
    person = np.zeros((1, 270, 480), np.float32); person[0, 40:230, 80:400] = 1
    motion = np.zeros((1, 270, 480), np.float32); motion[0, :, :200] = 1
    cfg = {"preset": "晴·光塵 | clear", "mood": "依預設", "wind_level": -1, "sun": (0.9, 0.05), "export_wallpaper_engine": False}
    res = {}
    for key, mm in (("with", motion), ("without", None)):
        out = nodes.T2VNSceneBuildWhole().run(img, cfg, "擺動" + key, character_mask=person, motion_mask=mm, motion_blur=0)
        html = Path(out["result"][0]).read_text(encoding="utf-8")
        res[key] = (json.loads(_re.search(r"const CFG\s*=\s*(\{.*?\});\n", html, _re.S).group(1)),
                    json.loads(_re.search(r"const ASSETS\s*=\s*(\{.*?\});\n", html, _re.S).group(1)), html)
    cfg_w, assets_w, html = res["with"]
    assert cfg_w["character"]["motion"] is True and assets_w["motion"]
    mo = np.asarray(Image.open(_io.BytesIO(base64.b64decode(assets_w["motion"].split(",", 1)[1]))).convert("L")).astype(int)
    assert mo[:, :40].mean() > 200 and mo[:, -40:].mean() < 55
    cfg_n, assets_n, _ = res["without"]
    assert not cfg_n["character"].get("motion") and not assets_n.get("motion")
    assert "uMotion" in html
    # 沒有人物層（遮罩被忽略）時，擺動遮罩不嵌入
    out = nodes.T2VNSceneBuildWhole().run(img, cfg, "擺動無人物", motion_mask=motion)
    a = json.loads(_re.search(r"const ASSETS\s*=\s*(\{.*?\});\n", Path(out["result"][0]).read_text(encoding="utf-8"), _re.S).group(1))
    assert not a.get("motion")


def test_face_crop_uprights_lying_face_and_paste_roundtrips():
    import cv2
    from t2vn_scene import face_nodes as fn
    H, W = 400, 600
    yy, xx = np.mgrid[0:H, 0:W]
    img = np.dstack([xx / W, yy / H, (xx + yy) / (W + H)]).astype(np.float32)
    eyes = np.zeros((H, W), np.float32); cv2.ellipse(eyes, (200, 200), (30, 12), 90, 0, 360, 1, -1)
    for mouth_x in (320, 80):                       # 臉朝右躺、朝左躺：眼→嘴都要被轉成朝下
        mouth = np.zeros((H, W), np.float32); cv2.ellipse(mouth, (mouth_x, 200), (10, 25), 90, 0, 360, 1, -1)
        crop, cmask, info = fn.face_crop(img[None], eyes[None], mouth[None], "眼睛＋嘴", 0.5, 256)
        M = np.array(info["M"])
        ey = fn._centroid(cv2.warpAffine(eyes, M, (256, 256)))
        my = fn._centroid(cv2.warpAffine(mouth, M, (256, 256)))
        assert my[1] - ey[1] > 60 and abs(my[0] - ey[0]) < 3
        res, alpha = fn.face_paste(img[None], crop[None], info, cmask[None], feather=0, grow=0)
        assert np.abs(res - img)[(eyes + mouth) > 0.5].mean() < 1e-3
        _res, alpha = fn.face_paste(img[None], crop[None], info, cmask[None], feather=0, grow=3)
        assert alpha.shape == (H, W) and alpha[(eyes + mouth) > 0.5].min() > 0.9
    with pytest.raises(ValueError):
        fn.face_crop(img[None], np.zeros((H, W), np.float32)[None], None, "眼睛")


def test_motion_mask_intersects_paint_and_drops_skin_and_islands():
    from t2vn_scene import face_nodes as fn
    H, W = 200, 300
    auto = np.zeros((H, W), np.float32); auto[20:180, 20:280] = 1       # 太大
    paint = np.zeros((H, W), np.float32); paint[20:100, 20:150] = 1     # 只允許左上
    skin = np.zeros((H, W), np.float32); skin[40:60, 40:60] = 1
    out = fn.motion_mask(auto, paint, skin, None, fn.MODES[0], 0.1, 0, 0)
    assert out[30, 30] == 1 and out[150, 200] == 0 and out[50, 50] == 0
    isl = np.zeros((H, W), np.float32); isl[5:7, 5:7] = 1; isl[100:150, 100:200] = 1
    out = fn.motion_mask(isl, None, None, None, "只用自動", 0.1, 0, 0)
    assert out[5, 5] == 0 and out[120, 150] == 1
    assert fn.motion_mask(None, paint, None, None, "只用手塗", 0, 0, 0).sum() == paint.sum()


def test_whole_node_accepts_eye_and_mouth_layers(tmp_path, monkeypatch):
    import re as _re
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(from_numpy=lambda a: a))
    from t2vn_scene import nodes
    monkeypatch.setattr(nodes, "_out_dir", lambda: tmp_path)
    img = np.random.RandomState(6).rand(1, 270, 480, 3).astype(np.float32)
    person = np.zeros((1, 270, 480), np.float32); person[0, 40:230, 80:400] = 1
    eyes = np.zeros((1, 270, 480), np.float32); eyes[0, 100:120, 200:260] = 1
    cfg = {"preset": "晴·光塵 | clear", "mood": "依預設", "wind_level": -1, "sun": (0.9, 0.05), "export_wallpaper_engine": False}
    closed = np.clip(img * 0.5, 0, 1)
    out = nodes.T2VNSceneBuildWhole().run(img, cfg, "眼口", character_mask=person, eyes_image=closed, eye_mask=eyes, mouth_image=closed, mouth_mask=eyes)
    html = Path(out["result"][0]).read_text(encoding="utf-8")
    c = json.loads(_re.search(r"const CFG\s*=\s*(\{.*?\});\n", html, _re.S).group(1))
    assert c["character"]["eyes"] is True and c["character"]["mouth"] is True
    out = nodes.T2VNSceneBuildWhole().run(img, cfg, "眼口無人物", eyes_image=closed, eye_mask=eyes)       # 沒有人物層＝忽略
    c = json.loads(_re.search(r"const CFG\s*=\s*(\{.*?\});\n", Path(out["result"][0]).read_text(encoding="utf-8"), _re.S).group(1))
    assert c["character"] is None


def test_public_pack_and_workflows_have_only_public_dependencies(tmp_path):
    """公開版：兩張 public_ workflow 只用內建、Manga-Screentone、本節點包的節點，不含私人路徑；節點包只註冊公開節點。"""
    import importlib.util
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("make_public", root / "tools" / "make_public.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.make_pack(tmp_path) is True
    pack = tmp_path / "ComfyUI-wallpaper-engine"
    flows = sorted(p.name for p in (pack / "example_workflows").glob("*.json"))
    assert flows == sorted(mod.build_all())                          # 每個 builder × 每種語言的實際產物
    core = {"UNETLoader", "CLIPLoader", "VAELoader", "LoraLoaderModelOnly", "ModelSamplingAuraFlow", "CLIPTextEncode", "EmptySD3LatentImage", "KSampler",
            "VAEDecode", "VAEEncode", "SetLatentNoiseMask", "GrowMask", "SaveImage", "PreviewImage", "PreviewAny", "LoadImage", "ImageScale",
            "MaskToImage", "MaskComposite", "MaskPreview", "Note", "InvertMask", "JoinImageWithAlpha"}
    public = set(mod.PUBLIC_NAMES)
    for name in flows:
        raw = (pack / "example_workflows" / name).read_text(encoding="utf-8")
        d = json.loads(raw)
        types_ = {n["type"] for n in d["nodes"]}
        unknown = {t for t in types_ if t not in core and t not in public and not t.startswith("Manga")}
        assert not unknown, unknown
        assert not d.get("definitions")                                   # 沒有子圖＝沒有藏私人節點
        for bad in ("mayasoo", "I:" + "\\" * 2, "E:" + "\\" * 2, "sd-webui", "wildcard", "CombinedWildcardPrompt"):
            assert bad not in raw, bad
    init = (pack / "__init__.py").read_text(encoding="utf-8")
    assert "T2VN_SceneBuildSimple" not in init and "T2VN_SceneBuildWhole" in init
    for f in ("README.md", "requirements.txt", "pyproject.toml", "nodes.py", "face_nodes.py", "scene_core.py", "template.html"):
        assert (pack / f).is_file()


def test_motion_mask_edge_band_keeps_interior_still():
    from t2vn_scene import face_nodes as fn
    H, W = 270, 480
    person = np.zeros((H, W), np.float32); person[30:250, 100:380] = 1
    auto = person.copy()
    flat = fn.motion_mask(auto, None, None, None, "只用自動", 0, 0, 0)
    band = fn.motion_mask(auto, None, None, None, "只用自動", 0, 0, 0, person, 5.0)
    assert flat[140, 240] == 1 and band[140, 240] == 0           # 身體中心不動
    assert band[140, 102] > 0.8 and band[140, 20] == 0            # 輪廓邊緣會動、人物以外不動
    narrow = fn.motion_mask(auto, None, None, None, "只用自動", 0, 0, 0, person, 1.5)
    assert narrow.sum() < band.sum() < flat.sum()


def test_face_crop_empty_mask_error_is_explanatory():
    import pytest
    from t2vn_scene import face_nodes as fn
    img = np.zeros((1, 270, 480, 3), np.float32)
    with pytest.raises(ValueError, match="64"):
        fn.face_crop(img, np.zeros((1, 64, 64), np.float32), None, "眼睛")


def test_public_whole_manual_has_four_hand_masks_and_clothes_muted(tmp_path):
    """手動版：頭髮／眼／口／衣服各一個 LoadImage；只有衣服預設靜音；擺動遮罩只吃手塗（頭髮＋衣服），不用自動猜測；自動版不含眼口與擺動遮罩。"""
    import importlib.util
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("make_public2", root / "tools" / "make_public.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    man, auto = mod.make_whole_manual(), mod.make_whole_auto()
    loads = [n for n in man["nodes"] if n["type"] == "LoadImage"]
    masks = {n["title"][:4]: n["mode"] for n in loads if n["title"].startswith("【")}       # 只取四個手塗遮罩，不含完成圖
    assert sorted(masks.items()) == sorted([("【頭髮】", 0), ("【眼睛】", 0), ("【嘴】遮", 0), ("【衣服】", 2)])
    assert not any(n["type"] == "MangaBodyParts" for n in man["nodes"])
    mm = next(n for n in man["nodes"] if n["type"] == "T2VN_MotionMask")
    by = {n["id"]: n for n in man["nodes"]}
    def origin(link):                                   # 擺動遮罩 ← 色彩精修 ← 手塗 LoadImage
        up = by[next(l[1] for l in man["links"] if l[0] == link)]
        assert up["type"] == "T2VN_MaskRefine"
        return by[next(l[1] for l in man["links"] if l[0] == next(i["link"] for i in up["inputs"] if i["name"] == "mask"))]["title"][:4]
    src = {i["name"]: origin(i["link"]) for i in mm["inputs"] if i["link"]}
    assert src == {"auto_mask": "【頭髮】", "extra_mask": "【衣服】"}
    assert mm["widgets_values"][0] == "只用自動"
    types_ = {n["type"] for n in auto["nodes"]}
    assert "T2VN_FaceCrop" not in types_ and "T2VN_MotionMask" not in types_ and "MangaBodyParts" not in types_
    # 後端：extra_mask 聯集，靜音（沒接）等於沒有
    from t2vn_scene import face_nodes as fn
    hair = np.zeros((100, 100), np.float32); hair[10:30, 10:30] = 1
    cloth = np.zeros((100, 100), np.float32); cloth[60:90, 60:90] = 1
    both = fn.motion_mask(hair, None, None, None, "只用自動", 0, 0, 0, None, 0.0, cloth)
    only = fn.motion_mask(hair, None, None, None, "只用自動", 0, 0, 0)
    assert both[70, 70] == 1 and only[70, 70] == 0 and both[20, 20] == only[20, 20] == 1


def test_mask_refine_color_select_and_empty_motion_error():
    from t2vn_scene import face_nodes as fn
    img = np.zeros((200, 300, 3), np.float32); img[...] = (0.2, 0.4, 0.8)            # 藍背景
    img[60:140, 100:200] = (0.35, 0.2, 0.1)                                         # 棕色「頭髮」
    rough = np.zeros((200, 300), np.float32); rough[80:120, 120:180] = 1            # 只塗中間一小塊
    out = fn.mask_refine(img[None], rough[None], fn.REFINE_MODES[0], 20.0, 60, 0)
    assert out[100, 105] > 0.9 and out[65, 195] > 0.9 and out[20, 20] < 0.1         # 擴張到整塊棕色，不漏到藍背景
    tight = fn.mask_refine(img[None], np.ones((1, 200, 300), np.float32), fn.REFINE_MODES[1], 20.0, 0, 0)
    assert tight[100, 150] < 0.5 or tight[100, 150] > 0.5                          # 可執行（k-means 取多色）
    only_rough = fn.mask_refine(img[None], rough[None], fn.REFINE_MODES[1], 20.0, 0, 0)
    assert only_rough[65, 195] < 0.1                                                # 只收緊：不超出塗的範圍
    import pytest
    with pytest.raises(ValueError, match="擺動遮罩是空的"):
        fn.motion_mask(np.zeros((50, 50), np.float32), None, None, None, "只用自動", 0, 0, 0)
    faint = np.full((50, 50), 0.3, np.float32)                                      # 筆刷不透明度偏低也算有塗
    assert fn.motion_mask(faint, None, None, None, "只用自動", 0, 0, 0).max() == 1


def test_motion_strength_reaches_cfg_and_shader_ignores_pose_damping():
    from PIL import Image
    from t2vn_scene import scene_core
    bg = Image.new("RGB", (320, 180), (40, 60, 90)); ch = Image.new("RGBA", (320, 180), (200, 50, 50, 255)); mo = Image.new("L", (320, 180), 255)
    html = scene_core.build_html(bg, character=ch, whole=True, motion=mo, motion_amp=2.5, pose="whole")
    assert '"motionAmp": 2.5' in html
    assert "uAmp" in html and "(tex.motion ? 1 : POSEK)" in html


def test_root_weight_keeps_hair_near_body_still():
    from t2vn_scene import face_nodes as fn
    person = np.zeros((100, 400), np.float32); person[:, 50:250] = 1                 # 人物
    motion = np.zeros_like(person); motion[:, 150:250] = 1                           # 右半是頭髮（靠身體的在 x=150）
    w = fn.root_weight(motion, person, 40)
    assert w[50, 151] < 0.05 and w[50, 249] > 0.99 and w[50, 100] == 0               # 髮根（接身體）不動、髮尾全動、身體不動
    assert np.allclose(fn.root_weight(motion, person, 0), motion)                    # 0＝關閉
    assert np.allclose(fn.root_weight(motion, np.zeros_like(person), 40), motion)    # 沒有人物遮罩＝不處理


def test_public_workflows_layout_no_overlap_inside_groups_and_aligned():
    """排版原則：節點不重疊；每個節點都在某個區段方框內；同一欄的節點左邊對齊；各節點間的間距不小於設定值。"""
    import importlib.util
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("make_public3", root / "tools" / "make_public.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for d in mod.build_all().values():
        boxes = [(n["pos"][0], n["pos"][1] - 30, n["pos"][0] + n["size"][0], n["pos"][1] + n["size"][1]) for n in d["nodes"]]
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                gap_x = max(b[0] - a[2], a[0] - b[2]); gap_y = max(b[1] - a[3], a[1] - b[3])
                assert max(gap_x, gap_y) >= mod.GAP - 1, (a, b)                      # 不重疊，且至少隔一個間距
            assert any(g["bounding"][0] <= a[0] and g["bounding"][1] <= a[1] and a[2] <= g["bounding"][0] + g["bounding"][2]
                       and a[3] <= g["bounding"][1] + g["bounding"][3] for g in d["groups"])
        for g in d["groups"]:                                                        # 同一區段內 x 只落在少數幾條欄線上（左對齊）
            xs = {n["pos"][0] for n in d["nodes"] if g["bounding"][0] <= n["pos"][0] <= g["bounding"][0] + g["bounding"][2]
                  and g["bounding"][1] <= n["pos"][1] <= g["bounding"][1] + g["bounding"][3]}
            assert len(xs) <= 8


def test_public_workflows_extra_outputs_muted_by_default():
    """MP4／GIF／PNG／Wallpaper Engine 輸出都有，而且預設全部靜音；只有 HTML 是啟用的。"""
    import importlib.util
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("make_public4", root / "tools" / "make_public.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    from t2vn_scene import nodes
    # widget 的順序＝節點 required 的宣告順序；用名稱查位置，不在測試裡寫死索引
    cfg_export = list(nodes.T2VNSceneConfig.INPUT_TYPES()["required"]).index("export_wallpaper_engine")
    for d in mod.build_all().values():
        rend = [n for n in d["nodes"] if n["type"] == "T2VN_SceneRender"]
        we = [n for n in d["nodes"] if n["type"] == "T2VN_SceneExportWE"]
        if not any(n["type"] == "T2VN_SceneBuildWhole" or n["type"] == "T2VN_SceneBuild" for n in d["nodes"]):
            continue                                                                  # 差分圖／主體切出的 workflow 沒有場景組裝與輸出
        assert sorted(n["widgets_values"][0] for n in rend) == ["gif", "mp4", "still"] and len(we) == 1
        assert all(n["mode"] == 2 for n in rend + we)
        assert all(n["widgets_values"][cfg_export] is False for n in d["nodes"] if n["type"] == "T2VN_SceneConfig")     # 設定節點不自動匯出 WE
        assert any(n["type"] == "PreviewAny" and n["mode"] == 0 for n in d["nodes"])                          # HTML 路徑預覽啟用
        assert all(n["mode"] == 0 for n in d["nodes"] if n["type"] in ("T2VN_SceneBuild", "T2VN_SceneBuildWhole"))
    sp = mod.make_sprite_scene()
    bd = next(n for n in sp["nodes"] if n["type"] == "T2VN_SceneBuild")
    assert bd["widgets_values"][9] is False                                          # export_wallpaper_engine 關
    assert {i["name"] for i in bd["inputs"] if i["link"]} >= {"background", "maps", "character"}


def test_public_workflows_are_translated_en_zh_ja():
    """英／繁中／日三語：標題與說明都有翻譯；英文版不含中日文字，日文版有假名，繁中版沒有假名；節點的 COMBO 值（眼睛／嘴）不被翻譯。"""
    import importlib.util, re
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("make_public5", root / "tools" / "make_public.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    flows = mod.build_all()
    assert sorted(flows) == sorted(base + sfx + ".json" for base, _ in mod.BUILDERS
                                    for sfx in (mod.SUFFIX[lang] for lang in mod.LANGS))
    cjk, kana = re.compile("[\u4e00-\u9fff]"), re.compile("[\u3041-\u3096\u30a1-\u30fa]")      # 平假名／片假名（不含「・」「ー」）

    def texts(d):
        out = [n["title"] for n in d["nodes"] if n.get("title")] + [g["title"] for g in d["groups"]]
        out += [n["widgets_values"][0] for n in d["nodes"] if n["type"] == "Note"]
        return "\n".join(out)

    for name, d in flows.items():
        t = texts(d)
        if name.endswith("_ja.json"):
            assert kana.search(t)
        elif name.endswith("_zh-TW.json"):
            assert cjk.search(t) and not kana.search(t)
        else:
            assert not cjk.search(t) and not kana.search(t), (name, cjk.search(t))
    man = flows["public_whole_image_manual.json"]
    assert {n["widgets_values"][0] for n in man["nodes"] if n["type"] == "T2VN_FaceCrop"} == {"眼睛", "嘴"}
    for f in ("README.md", "README.en.md", "README.ja.md"):
        assert (root / "tools" / "pack_readme" / f).is_file()


def test_region_crop_paste_roundtrip_irregular_region():
    import cv2
    from t2vn_scene import face_nodes as fn
    H, W = 360, 640
    yy, xx = np.mgrid[0:H, 0:W]
    img = np.dstack([xx / W, yy / H, (xx + yy) / (W + H)]).astype(np.float32)[None]
    region = np.zeros((H, W), np.float32)
    cv2.fillPoly(region, [np.array([[300, 120], [360, 100], [380, 150], [310, 160]])], 1)      # 斜的不規則區域
    crop, cmask, info = fn.region_crop(img, region[None], 2.6, 512)
    assert crop.shape == (512, 512, 3) and cmask.shape == (512, 512) and cmask.max() > 0.9
    painted = crop.copy()
    painted[..., 0] = 1.0                                                     # 假裝重繪：整塊變紅
    res, alpha = fn.region_paste(img, painted[None], info)
    assert res.shape == (H, W, 3) and alpha.shape == (H, W)
    assert res[130, 340, 0] > 0.95 and abs(res[130, 340, 1] - img[0, 130, 340, 1]) < 0.05       # 區域內被換掉
    assert np.abs(res - img[0]).max(axis=2)[:, :200].max() < 1e-6 and np.abs(res - img[0]).max(axis=2)[300:].max() < 1e-6   # 區域外逐像素不變
    unchanged, a2 = fn.region_paste(img, crop[None], info, only_changes=True)           # 沒改就不交出空遮罩
    assert a2.max() > 0.05
    big = painted.copy()
    big[200:260, 200:260] = 0.0                                               # 只有小塊真的改了
    _r, a3 = fn.region_paste(img, big[None], info, only_changes=True, threshold=0.2)
    assert a3.sum() < alpha.sum()
    with pytest.raises(ValueError):
        fn.region_crop(img, np.zeros((1, H, W), np.float32))
    edge = np.zeros((H, W), np.float32); edge[0:10, 0:10] = 1                    # 在畫面角落：裁切超出畫面也能做
    c2, m2, i2 = fn.region_crop(img, edge[None], 2.6, 256, min_side=128)
    r2, _ = fn.region_paste(img, c2[None], i2)
    assert np.abs(r2 - img[0]).max() < 0.15 and np.abs(r2 - img[0])[40:].max() < 1e-6          # 重新取樣有點模糊；區域外不變


def test_subject_cutout_weapon_pivot_and_plate():
    from t2vn_scene import face_nodes as fn
    H, W = 360, 640
    img = np.zeros((1, H, W, 3), np.float32); img[..., 2] = 0.4
    img[:, 80:360, 250:390] = (0.9, 0.2, 0.2)
    main = np.zeros((1, H, W), np.float32); main[:, 80:360, 250:390] = 1
    weapon = np.zeros((1, H, W), np.float32); weapon[:, 20:120, 370:400] = 1
    foe = np.zeros((1, H, W), np.float32); foe[:, 150:340, 500:600] = 1
    plate, m, w, f, pivot = fn.subject_cutout(img, main, weapon, foe)
    assert m.shape == (H, W, 4) and m[200, 300, 3] > 0.99 and m[50, 385, 3] == 0        # 武器從主體扣掉；主體本身不透明
    assert w[50, 385, 3] > 0.9 and f[200, 550, 3] > 0.9
    assert plate[200, 300, 0] < 0.5                                                     # 主體原位置補成背景（不再是紅色）
    px, py = (float(v) for v in pivot.split(","))
    assert 0.55 < px < 0.65                                                              # 轉軸在武器和主體相接處
    only, m2, w2, f2, p2 = fn.subject_cutout(img, main)
    assert w2.max() == 0 and f2.max() == 0 and p2 == "0.5,0.5"
    with pytest.raises(ValueError):
        fn.subject_cutout(img, np.zeros((1, H, W), np.float32))
