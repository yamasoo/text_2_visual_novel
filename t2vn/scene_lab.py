"""視覺實驗室的「做成動態場景」：把實驗室裡的立繪（含眨眼、開口圖層）放進背景，輸出單檔 HTML（可另輸出 Wallpaper Engine 專案）。

渲染本體在 ``t2vn_scene/scene_core.py``（和 ComfyUI 節點共用，不複製）。產出在
``works/<book_id>/lab/<asset_id>/scene/``，不影響正式匯出。姿勢：站、坐、臥、躺。
"""
from __future__ import annotations

import importlib.util
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image

from . import art_gen, visual_lab
from .visual_lab import LabError

SCENE_DIR = "scene"
HTML_NAME = "scene.html"
WE_DIR = "wallpaper_engine"
_CORE = Path(__file__).resolve().parents[1] / "t2vn_scene" / "scene_core.py"


@lru_cache(maxsize=1)
def core() -> Any:
    """以檔案路徑載入 scene_core（t2vn_scene 的 __init__ 是給 ComfyUI 用的，這裡不經過它）。"""
    if not _CORE.is_file():
        raise LabError("找不到 t2vn_scene/scene_core.py")
    spec = importlib.util.spec_from_file_location("t2vn_scene_core", _CORE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def scene_dir(work: Path, asset_id: str) -> Path:
    return visual_lab.lab_dir(work, asset_id) / SCENE_DIR


def html_file(work: Path, asset_id: str) -> Path:
    path = scene_dir(work, asset_id) / HTML_NAME
    if not path.is_file():
        raise LabError("還沒有做成動態場景")
    return path


def backgrounds(work: Path) -> list[dict[str, Any]]:
    """可以當場景背景的素材（已有處理好的背景圖）。"""
    rows = []
    for asset in (art_gen.load_manifest(work) or {}).get("assets", []):
        if asset.get("kind") == "bg" and asset.get("status") in ("processed", "final") and (work / asset["file"]).is_file():
            rows.append({"asset_id": asset["asset_id"], "names": asset.get("names") or {}, "file": asset["file"]})
    return rows


def options() -> dict[str, Any]:
    """給介面的選項（id 與顯示名稱都來自 scene_core，改了那邊這裡自動跟著）。"""
    c = core()
    return {"poses": [{"id": k, "label": c.POSE_LABELS[k]} for k in c.POSES],
            "positions": [{"id": k, "label": c.POSITION_LABELS[k]} for k in c.POSITIONS],
            "presets": [{"id": k, "label": c.PRESET_LABELS[k]} for k in c.PRESET_IDS],
            "moods": [{"id": k, "label": c.MOOD_LABELS[k]} for k in c.MOOD_IDS]}


def _pick(value: Any, allowed, what: str, default: str) -> str:
    value = str(value or default)
    if value not in allowed:
        raise LabError("%s 不合法：%r" % (what, value))
    return value


MASK_NAME = "mask.png"        # 選用：scene/mask.png＝人物遮罩（白＝人物），例如 ComfyUI 的人物遮罩節點輸出
MOTION_NAME = "motion.png"    # 選用：scene/motion.png＝擺動遮罩（白＝頭髮、衣服）


def _gray(path: Path, size) -> Image.Image | None:
    if not path.is_file():
        return None
    with Image.open(path) as opened:
        return opened.convert("L").resize(size, Image.LANCZOS)


def _build_whole(config: Any, work: Path, asset_id: str, data: dict[str, Any], folder: Path) -> dict[str, Any]:
    """整張圖模式：實驗室這張圖本身就是「人物＋場景」，整張做視差、粒子、光線；有遮罩時人物再單獨呼吸、擺動。"""
    c = core()
    preset = _pick(data.get("preset"), c.PRESET_IDS, "預設", "clear")
    mood = str(data.get("mood") or "")
    if mood and mood not in c.MOOD_IDS:
        raise LabError("氣氛不合法：%r" % mood)
    defaults: dict[str, Any] = {"preset": preset}
    if mood:
        defaults["mood"] = mood
    wind = data.get("wind")
    if wind is not None and str(wind) != "":
        wind = int(wind)
        if not 0 <= wind <= 5:
            raise LabError("風力要在 0–5 之間")
        defaults["wind"] = wind
    path = folder / "base.png"
    if not path.is_file():
        raise LabError("實驗室裡找不到這張圖")
    with Image.open(path) as opened:
        rgba = opened.convert("RGBA")
    white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    img = Image.alpha_composite(white, rgba).convert("RGB")      # 透明處墊白，整張圖當背景
    out = scene_dir(work, asset_id)
    mask = _gray(out / MASK_NAME, img.size)
    plate, char = c.whole_layers(img, mask, grow=int(data.get("mask_grow", 8)))
    motion = _gray(out / MOTION_NAME, img.size) if char is not None else None
    html = c.build_html(plate, character=char, name=asset_id, title=asset_id, defaults=defaults, whole=True, motion=motion)
    art_gen._write_bytes(config, out / HTML_NAME, html.encode("utf-8"))
    result = {"html": f"lab/{asset_id}/{SCENE_DIR}/{HTML_NAME}", "bytes": len(html.encode("utf-8")), "wallpaper_engine": None,
              "mode": "whole", "has_mask": char is not None, "has_motion": motion is not None}
    if data.get("wallpaper_engine"):
        config.assert_writable(out / WE_DIR / "index.html")
        config.assert_writable(out / WE_DIR / "project.json")
        config.assert_writable(out / WE_DIR / "preview.jpg")
        c.export_wallpaper_engine(html, out / WE_DIR, title=asset_id, preview=img, defaults=defaults)
        result["wallpaper_engine"] = str(out / WE_DIR)
    return result


def build(config: Any, work: Path, asset_id: str, data: dict[str, Any]) -> dict[str, Any]:
    c = core()
    state = visual_lab.load_state(work, asset_id)
    if state is None:
        raise LabError("這張立繪還沒送進實驗室")
    if state.get("kind", "sprite") != "sprite":      # 舊版 lab.json 沒有 kind，一律當立繪
        raise LabError("頭像不能做成場景，請用立繪")
    folder = visual_lab.lab_dir(work, asset_id)
    if str(data.get("mode") or "layers") == "whole":
        return _build_whole(config, work, asset_id, data, folder)
    bgs = {row["asset_id"]: row for row in backgrounds(work)}
    bg_id = str(data.get("bg_asset_id") or "")
    if bg_id not in bgs:
        raise LabError("請先選一張背景（素材清單裡要有處理好的背景圖）")
    pose = _pick(data.get("pose"), c.POSES, "姿勢", "stand")
    preset = _pick(data.get("preset"), c.PRESET_IDS, "預設", "clear")
    mood = str(data.get("mood") or "")
    if mood and mood not in c.MOOD_IDS:
        raise LabError("氣氛不合法：%r" % mood)
    position = data.get("position", "center")
    if position in c.POSITIONS:
        feet_x = c.POSITIONS[position]
    else:
        try:
            feet_x = float(position)
        except (TypeError, ValueError):
            raise LabError("位置不合法：%r" % position)
        if not 0.0 <= feet_x <= 1.0:
            raise LabError("位置要在 0–1 之間")
    wind = data.get("wind")
    defaults: dict[str, Any] = {"preset": preset}
    if mood:
        defaults["mood"] = mood
    if wind is not None and str(wind) != "":
        wind = int(wind)
        if not 0 <= wind <= 5:
            raise LabError("風力要在 0–5 之間")
        defaults["wind"] = wind

    with Image.open(work / bgs[bg_id]["file"]) as opened:
        bg = opened.convert("RGB")
    layers = {}
    for name in ("base", "eyes", "mouth"):
        path = folder / f"{name}.png"
        if path.is_file():
            with Image.open(path) as opened:
                layers[name] = opened.convert("RGBA")
    if "base" not in layers:
        raise LabError("實驗室裡找不到這張立繪的圖")
    html = c.build_html(bg, character=layers["base"], eyes=layers.get("eyes"), mouth=layers.get("mouth"),
                        stage={"feetX": feet_x}, name=asset_id, title=asset_id, defaults=defaults, pose=pose,
                        clean=bool(data.get("clean", True)))
    out = scene_dir(work, asset_id)
    art_gen._write_bytes(config, out / HTML_NAME, html.encode("utf-8"))
    result = {"html": f"lab/{asset_id}/{SCENE_DIR}/{HTML_NAME}", "bytes": len(html.encode("utf-8")), "wallpaper_engine": None,
              "has_eyes": "eyes" in layers, "has_mouth": "mouth" in layers}
    if data.get("wallpaper_engine"):
        config.assert_writable(out / WE_DIR / "index.html")
        config.assert_writable(out / WE_DIR / "project.json")
        config.assert_writable(out / WE_DIR / "preview.jpg")
        c.export_wallpaper_engine(html, out / WE_DIR, title=asset_id, preview=bg, defaults=defaults)
        result["wallpaper_engine"] = str(out / WE_DIR)
    return result


def status(work: Path, asset_id: str) -> dict[str, Any]:
    path = scene_dir(work, asset_id)
    return {"has_scene": (path / HTML_NAME).is_file(), "has_wallpaper_engine": (path / WE_DIR / "project.json").is_file(),
            "wallpaper_engine": str(path / WE_DIR) if (path / WE_DIR / "project.json").is_file() else None}
