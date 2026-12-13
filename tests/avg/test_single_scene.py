"""單張圖出動圖：建立、手動遮罩、自動遮罩（假 ComfyUI）、封裝、路由（不屬於任何作品）。"""
from __future__ import annotations

import base64
import io

import pytest
from PIL import Image, ImageDraw
from fastapi.testclient import TestClient

from t2vn import single_scene
from tests.avg.test_avg_lab import FakeBackend, env  # noqa: F401


def picture() -> bytes:
    image = Image.new("RGB", (640, 360), (60, 90, 140))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 250, 640, 360), fill=(40, 60, 40))
    draw.ellipse((260, 60, 380, 340), fill=(220, 200, 190))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def mask_png(box=(250, 50, 390, 350)) -> bytes:
    image = Image.new("L", (640, 360), 0)
    ImageDraw.Draw(image).rectangle(box, fill=255)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class MaskBackend(FakeBackend):
    def run(self, job, should_stop):
        wf, out_id = job
        self.graphs.append(wf)
        return [mask_png()]


def test_manual_mask_builds_whole_html(env, tmp_path):
    config, _, work, _ = env
    root = work.parent / "_lab"
    root.mkdir(exist_ok=True)
    item = single_scene.create(config, root, "My Pic", picture())
    assert item["id"] == "my_pic" and item["size"] == [640, 360] and not item["has_mask"]
    plain = single_scene.build(config, root, "my_pic", {"preset": "clear"})
    assert plain["has_mask"] is False
    with_mask = single_scene.save_mask(config, root, "my_pic", "mask", mask_png())
    assert with_mask["has_mask"] and with_mask["mask_source"] == "manual"
    built = single_scene.build(config, root, "my_pic", {"preset": "clear", "wallpaper_engine": True})
    assert built["has_mask"] is True and (root / "single" / "my_pic" / "scene.html").is_file()
    assert (root / "single" / "my_pic" / "wallpaper_engine" / "project.json").is_file()
    blank_io = io.BytesIO()
    Image.new("L", (640, 360), 0).save(blank_io, "PNG")
    blank = blank_io.getvalue()
    with pytest.raises(single_scene.SingleError):
        single_scene.save_mask(config, root, "my_pic", "mask", blank)
    cleared = single_scene.clear_mask(config, root, "my_pic", "mask")
    assert not cleared["has_mask"]


def test_auto_mask_graph_and_result(env):
    config, _, work, _ = env
    root = work.parent / "_lab"
    root.mkdir(exist_ok=True)
    single_scene.create(config, root, "a", picture())
    backend = MaskBackend()
    out = single_scene.auto_mask(config, root, backend, "a")
    assert out["has_mask"] and out["mask_source"] == "auto"
    graph = backend.graphs[0]
    assert graph["seg"]["class_type"] == "MangaPersonMask" and "single_a" in graph["img"]["inputs"]["image"]


def test_routes_work_without_any_book(env):
    config, _, _, app = env
    client = TestClient(app, base_url="http://127.0.0.1:7866")
    made = client.post("/api/lab/single", json={"name": "x", "image_b64": base64.b64encode(picture()).decode()}).json()
    assert made["id"] == "x"
    assert client.put("/api/lab/single/x/mask/mask", json={"image_b64": base64.b64encode(mask_png()).decode()}).json()["has_mask"]
    assert client.post("/api/lab/single/x/build", json={"preset": "clear"}).json()["has_mask"] is True
    assert client.get("/api/lab/single/x/scene").headers["content-type"].startswith("text/html")
    assert client.get("/api/lab/single/file", params={"path": "x/mask.png"}).status_code == 200
    assert client.get("/api/lab/single/file", params={"path": "x/single.json"}).status_code >= 400
    assert client.get("/api/lab/single").json()["items"][0]["id"] == "x"
    # AVG 也能用 _lab
    assert client.get("/api/books/_lab/avg").json()["items"] == []


def _face_png(box) -> bytes:
    image = Image.new("L", (640, 360), 0)
    ImageDraw.Draw(image).polygon([(box[0], box[1] + 8), (box[0] + 30, box[1]), (box[2], box[3] - 8), (box[0] + 6, box[3])], fill=255)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_face_layers_from_brush_regions(env):
    config, _, work, _ = env
    root = work.parent / "_lab"
    root.mkdir(exist_ok=True)
    single_scene.create(config, root, "f", picture())
    single_scene.save_mask(config, root, "f", "mask", mask_png())
    meta = single_scene.save_mask(config, root, "f", "eyes", _face_png((290, 100, 350, 130)))
    meta = single_scene.save_mask(config, root, "f", "mouth", _face_png((300, 150, 340, 170)))
    assert meta["face_masks"] == ["eyes", "mouth"]
    with pytest.raises(single_scene.SingleError):
        single_scene.save_mask(config, root, "f", "eyes", mask_png((0, 0, 600, 300)))      # 太大
    backend = FakeBackend()
    out = single_scene.generate_faces(config, root, backend, "f", ["eyes", "mouth"], prompt="1girl", seed=5)
    assert out["generated"] == ["eyes", "mouth"] and not out["failed"]
    layer = Image.open(root / "single" / "f" / "face_eyes.png")
    assert layer.size == (640, 360) and layer.mode == "RGBA" and layer.getchannel("A").getbbox() is not None
    left, top, right, bottom = layer.getchannel("A").getbbox()
    assert 250 < left and right < 400 and 80 < top and bottom < 150            # 只在畫的區域附近
    built = single_scene.build(config, root, "f", {"preset": "clear"})
    html = (root / "single" / "f" / "scene.html").read_text(encoding="utf-8")
    assert built["has_mask"] and '"eyes": true' in html.replace('"eyes":true', '"eyes": true')
    # 區域改了 → 舊圖層作廢
    single_scene.save_mask(config, root, "f", "eyes", _face_png((290, 102, 350, 132)))
    assert "eyes" not in single_scene.load(root, "f")["face_layers"]
