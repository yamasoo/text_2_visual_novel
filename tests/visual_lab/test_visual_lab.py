"""視覺實驗室：送入、只改框內像素、workflow 改成局部重繪、Ren'Py 片段、API。"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageChops, ImageDraw

from t2vn import art_gen, visual_lab
from t2vn.config import Config
from t2vn.llm import ReplayLLM
from t2vn.server import create_app
from tests.studio.test_studio import imported

ASSET = "sprite_ellie_neutral"


def sprite() -> Image.Image:
    image = Image.new("RGBA", (800, 1600), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((300, 80, 500, 320), fill=(230, 200, 190, 255))
    draw.rectangle((280, 300, 520, 1599), fill=(60, 70, 140, 255))
    return image


def make_work(config, work: Path) -> None:
    path = work / "assets" / "sprite" / "ellie_neutral.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    sprite().save(path)
    asset = {"asset_id": ASSET, "kind": "sprite", "status": "processed", "file": "assets/sprite/ellie_neutral.png",
             "names": {"zh-TW": "艾莉"}, "prompt_en": "1girl, silver hair, closed mouth, full body, transparent background",
             "negative_prompt": "lowres"}
    art_gen._write_json(config, work / "manifest.json", {"assets": [asset]})


class FakeBackend:
    def __init__(self, base_url: str = "", color=(255, 0, 0)):
        self.color = color
        self.uploads: list[str] = []
        self.graphs: list[dict] = []
        self.inner = art_gen.VendorBackend("http://127.0.0.1:1")

    def models(self):
        return {"unet": ["anima.safetensors"], "clip": ["qwen_3_06b_base.safetensors"], "vae": ["qwen_image_vae.safetensors"], "lora": []}

    def upload(self, data, filename):
        self.uploads.append(filename)
        return "t2vn_lab/" + filename

    def prepare(self, *args):
        return self.inner.prepare(*args)

    def run(self, job, should_stop):
        self.graphs.append(job[0])
        buffer = io.BytesIO()
        Image.new("RGB", (1024, 1024), self.color).save(buffer, "PNG")
        return [buffer.getvalue()]


@pytest.fixture()
def env(tmp_path):
    config, studio = imported(tmp_path)
    book_id = "demo"
    app = create_app(config, llm_factory=lambda: ReplayLLM([]), comfy_factory=FakeBackend)
    work = studio.work(book_id)
    make_work(config, work)
    return config, book_id, work, app


def test_send_and_generate_only_touch_boxes(env):
    config, _, work, _ = env
    state = visual_lab.send(config, work, ASSET)
    assert state["parts"] == {} and state["boxes"]["eyes"][1] < state["boxes"]["mouth"][1]
    backend = FakeBackend()
    result = visual_lab.generate(config, work, backend, ASSET, ["eyes", "mouth"], seed=7)
    assert result["generated"] == ["eyes", "mouth"] and not result["failed"]
    layer = Image.open(work / "lab" / ASSET / "eyes.png").convert("RGBA")
    assert layer.size == (800, 1600)
    box = state["boxes"]["eyes"]
    cx, cy = int((box[0] + box[2]) / 2 * 800), int((box[1] + box[3]) / 2 * 1600)
    assert layer.getpixel((cx, cy)) == (255, 0, 0, 255)
    left, top, right, bottom = layer.getchannel("A").getbbox()
    assert left > box[0] * 800 - 30 and right < box[2] * 800 + 30 and bottom < box[3] * 1600 + 30
    # 立繪本身沒被改
    assert ImageChops.difference(Image.open(work / "lab" / ASSET / "base.png").convert("RGBA"), sprite()).getbbox() is None
    graph = backend.graphs[0]
    sampler = next(n for n in graph.values() if n["class_type"] == "KSampler")
    assert sampler["inputs"]["latent_image"] == ["lab_latent", 0] and sampler["inputs"]["denoise"] == 0.7
    assert not any(n["class_type"] == "EmptySD3LatentImage" for n in graph.values())
    text = json.dumps(graph)
    assert "closed eyes" in text and "full body" not in text and "transparent background" not in text
    snippet = (work / "lab" / ASSET / f"lab_{ASSET}.rpy").read_text(encoding="utf-8")
    assert f"image lab_{ASSET}_blink:" in snippet and f"image lab_{ASSET}_talk" in snippet


def test_resend_keeps_layers_until_sprite_changes(env):
    config, _, work, _ = env
    visual_lab.send(config, work, ASSET)
    visual_lab.generate(config, work, FakeBackend(), ASSET, ["eyes"], seed=1)
    assert "eyes" in visual_lab.send(config, work, ASSET)["parts"]
    changed = sprite()
    changed.putpixel((400, 500), (1, 2, 3, 255))
    changed.save(work / "assets" / "sprite" / "ellie_neutral.png")
    assert visual_lab.overview(work)["sprites"][0]["stale"]
    assert visual_lab.send(config, work, ASSET)["parts"] == {}
    assert not (work / "lab" / ASSET / "eyes.png").exists()


def test_api_flow_and_bad_input(env):
    _, book_id, _, app = env
    http = TestClient(app, base_url="http://127.0.0.1:7866")
    base = f"/api/books/{book_id}/lab"
    assert http.get(base).json()["sprites"][0]["state"] is None
    assert http.post(base + "/send", json={"asset_id": ASSET}).status_code == 200
    assert http.put(f"{base}/{ASSET}", json={"boxes": {"eyes": [0.4, 0.1, 0.6, 0.13]}}).json()["boxes"]["eyes"] == [0.4, 0.1, 0.6, 0.13]
    assert http.put(f"{base}/{ASSET}", json={"boxes": {"eyes": [0.6, 0.1, 0.4, 0.13]}}).status_code == 400
    assert http.get(f"{base}/file", params={"path": f"{ASSET}/base.png"}).status_code == 200
    assert http.get(f"{base}/file", params={"path": "../manifest.json"}).status_code == 400
    assert http.post(base + "/send", json={"asset_id": "../x"}).status_code == 400


def test_eye_layer_drops_faint_repaint():
    base = Image.new("RGBA", (800, 1600), (230, 200, 190, 255))
    crop = (300, 100, 500, 300)
    mask = visual_lab.part_mask([0.4, 0.09, 0.6, 0.15], base.size, crop)
    painted = Image.new("RGB", (200, 200), (230, 200, 190))
    draw = ImageDraw.Draw(painted)
    draw.rectangle((50, 80, 90, 90), fill=(20, 10, 10))          # 眼線：明顯的變化
    draw.rectangle((120, 60, 180, 130), fill=(215, 180, 165))    # 淡淡的陰影
    layer = visual_lab.part_layer(base, painted, mask, crop, only_changes=True)
    assert layer.getpixel((370, 185))[3] > 200 and layer.getpixel((450, 195))[3] == 0
    assert visual_lab.part_layer(base, painted, mask, crop).getpixel((450, 195))[3] > 200


def test_headshot_goes_through_the_lab_without_breathing(env):
    config, _, work, _ = env
    face = Image.new("RGB", (864, 1152), (240, 240, 240))
    ImageDraw.Draw(face).ellipse((100, 100, 760, 1000), fill=(230, 200, 190))
    path = work / "assets" / "headshot" / "ellie_neutral.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    face.save(path)
    asset = {"asset_id": "headshot_ellie_neutral", "kind": "headshot", "status": "processed",
             "file": "assets/headshot/ellie_neutral.png", "names": {"zh-TW": "艾莉"},
             "prompt_en": "safe, solo, 1girl, portrait, face, closed mouth", "negative_prompt": "lowres"}
    manifest = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
    manifest["assets"].append(asset)
    art_gen._write_json(config, work / "manifest.json", manifest)
    rows = {row["asset_id"]: row for row in visual_lab.overview(work)["sprites"]}
    assert rows["headshot_ellie_neutral"]["kind"] == "headshot" and rows[ASSET]["kind"] == "sprite"
    state = visual_lab.send(config, work, "headshot_ellie_neutral")
    assert state["kind"] == "headshot" and state["head"] == [0.0, 0.0, 1.0, 1.0]
    result = visual_lab.generate(config, work, FakeBackend(), "headshot_ellie_neutral", ["eyes", "mouth"], seed=3)
    assert result["generated"] == ["eyes", "mouth"] and not result["failed"]
    layer = Image.open(work / "lab" / "headshot_ellie_neutral" / "mouth.png").convert("RGBA")
    assert layer.size == (864, 1152) and layer.getpixel((432, int(0.6 * 1152)))[3] == 255
    snippet = (work / "lab" / "headshot_ellie_neutral" / "lab_headshot_ellie_neutral.rpy").read_text(encoding="utf-8")
    assert "lab_breathe" not in snippet and "image lab_headshot_ellie_neutral_talk" in snippet
    assert "lab_breathe" in visual_lab.renpy_snippet({**state, "kind": "sprite", "asset_id": ASSET})
