"""t2vn_cg 動作類示範：刀劍客對上巨型機甲（合成圖，用來驗證動作特效與差分切換）。

    python -m t2vn_cg.action_demo --out action_demo.html
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .cg_core import DEFAULT_MANIFEST_NAME, pack_folder

W, H = 1280, 720


def _background() -> Image.Image:
    img = Image.new("RGB", (W, H))
    px = np.zeros((H, W, 3), dtype=np.float32)
    ys = np.linspace(0, 1, H)[:, None]
    top, mid, bot = np.array([46, 28, 74]), np.array([226, 112, 74]), np.array([70, 40, 50])
    sky = np.where(ys < 0.62, top + (mid - top) * (ys / 0.62) ** 1.4, mid + (bot - mid) * ((ys - 0.62) / 0.38))
    px[:] = sky[:, None, :] if sky.ndim == 2 else sky
    img = Image.fromarray(px.astype(np.uint8))
    d = ImageDraw.Draw(img)
    d.ellipse([W * 0.38, H * 0.30, W * 0.50, H * 0.30 + W * 0.12], fill=(255, 214, 150))
    img = img.filter(ImageFilter.GaussianBlur(6))
    d = ImageDraw.Draw(img)
    rng = np.random.default_rng(3)
    x = 0
    while x < W:  # 廢墟天際線
        bw, bh = int(rng.integers(50, 130)), int(rng.integers(90, 300))
        d.rectangle([x, H * 0.72 - bh, x + bw, H * 0.72], fill=(40, 26, 44))
        for _ in range(int(bh // 40)):
            wx, wy = x + int(rng.integers(6, max(7, bw - 14))), H * 0.72 - int(rng.integers(20, bh))
            d.rectangle([wx, wy, wx + 6, wy + 9], fill=(255, 170, 90) if rng.random() < 0.3 else (58, 40, 60))
        x += bw + int(rng.integers(0, 18))
    d.rectangle([0, H * 0.72, W, H], fill=(52, 34, 46))
    for i in range(14):  # 地面裂痕
        y = H * 0.74 + i * 18
        d.line([(0, y), (W, y + 12)], fill=(66, 44, 58), width=2)
    return img


def _mecha(d: ImageDraw.ImageDraw, eye: tuple[int, int, int]) -> None:
    c1, c2, c3 = (88, 96, 120), (60, 66, 88), (34, 38, 54)
    d.rectangle([840, 190, 1100, 520], fill=c2)  # 軀幹
    d.polygon([(800, 200), (840, 170), (1100, 170), (1140, 200), (1140, 260), (800, 260)], fill=c1)  # 肩
    d.rectangle([760, 250, 840, 560], fill=c2)  # 左臂
    d.rectangle([1100, 250, 1180, 560], fill=c2)  # 右臂
    d.rectangle([870, 520, 1070, 700], fill=c3)  # 腰腿
    d.rectangle([860, 640, 930, 720], fill=c1)
    d.rectangle([1010, 640, 1080, 720], fill=c1)
    d.polygon([(930, 90), (1010, 90), (1040, 170), (900, 170)], fill=c1)  # 頭
    d.rectangle([925, 118, 1015, 138], fill=eye)  # 單眼
    d.rectangle([925, 118, 1015, 138], outline=(20, 20, 30), width=2)
    d.ellipse([940, 300, 1000, 360], fill=(40, 200, 255))  # 核心


def _hero(d: ImageDraw.ImageDraw, stance: str, face: str) -> None:
    d.polygon([(190, 250), (330, 250), (390, 650), (110, 650)], fill=(32, 36, 64))  # 披風
    d.polygon([(205, 262), (320, 262), (345, 520), (180, 520)], fill=(58, 70, 120))  # 軀幹
    d.rectangle([205, 520, 255, 700], fill=(40, 44, 70))
    d.rectangle([275, 520, 325, 700], fill=(40, 44, 70))
    d.ellipse([215, 150, 310, 262], fill=(244, 214, 190))  # 頭
    d.pieslice([205, 135, 320, 250], 180, 360, fill=(30, 24, 36))  # 頭髮
    d.rectangle([213, 190, 312, 203], fill=(210, 50, 70))  # 頭巾
    d.polygon([(312, 190), (372, 215), (355, 232), (312, 205)], fill=(210, 50, 70))
    if face == "fierce":
        d.line([(228, 222), (254, 230)], fill=(30, 20, 30), width=4)
        d.line([(276, 230), (302, 222)], fill=(30, 20, 30), width=4)
        d.rectangle([252, 248, 278, 252], fill=(120, 40, 50))
    else:
        d.line([(230, 228), (254, 228)], fill=(30, 20, 30), width=3)
        d.line([(276, 228), (300, 228)], fill=(30, 20, 30), width=3)
        d.line([(254, 250), (276, 250)], fill=(150, 90, 90), width=3)
    if stance == "ready":
        d.polygon([(320, 300), (350, 320), (420, 470), (395, 480)], fill=(58, 70, 120))  # 手臂
        d.polygon([(405, 470), (420, 466), (690, 560), (684, 578)], fill=(210, 220, 235))  # 刀（低持）
        d.rectangle([392, 462, 412, 486], fill=(140, 110, 60))
    else:
        d.polygon([(320, 280), (355, 270), (470, 190), (450, 165)], fill=(58, 70, 120))  # 手臂上舉
        d.polygon([(455, 178), (470, 172), (800, 70), (808, 90)], fill=(236, 244, 255))  # 刀（斜上斬）
        d.rectangle([440, 160, 466, 190], fill=(140, 110, 60))


def _compose(stance: str = "ready", face: str = "calm", eye=(255, 200, 70)) -> Image.Image:
    img = _background()
    d = ImageDraw.Draw(img)
    _mecha(d, eye)
    _hero(d, stance, face)
    return img


def _overlay_blade(path: Path) -> None:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.polygon([(405, 470), (420, 466), (690, 560), (684, 578)], fill=(120, 230, 255, 220))
    img = Image.alpha_composite(img, img.filter(ImageFilter.GaussianBlur(10)))
    img.save(path)


def _overlay_damage(path: Path) -> None:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for pts in ([(900, 220), (940, 280), (920, 330), (980, 400)], [(1040, 260), (1010, 330), (1050, 380)]):
        d.line(pts, fill=(255, 150, 60, 255), width=5)
        d.line(pts, fill=(255, 240, 200, 255), width=2)
    d.ellipse([930, 290, 1010, 370], fill=(255, 120, 40, 90))
    img.save(path)


def draw_demo_scene(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    _compose("ready", "calm").save(out_dir / "base.png")
    _compose("strike", "calm").save(out_dir / "stage_strike.png")
    _compose("ready", "fierce").save(out_dir / "expr_fierce.png")
    _compose("ready", "calm", eye=(255, 50, 60)).save(out_dir / "fx_mecha_red.png")
    _overlay_blade(out_dir / "fx_blade_glow.png")
    _overlay_damage(out_dir / "fx_damage.png")
    S = lambda **kw: dict(kw)  # noqa: E731
    script = [
        S(speaker="旁白", text="黃昏的廢墟。巨型機甲擋在街口，單眼亮著琥珀色的光。", set={"stage": "default", "expression": "default", "overlays": []},
          camera="full", mood="battle_dusk", particle="embers", fx="lockon"),
        S(speaker="劍客", text="這次，不會再讓你往前一步。", set={"expression": "fierce", "overlays": ["blade_glow"]},
          camera="hero", mood="battle_dusk", particle="embers", talk=True),
        S(speaker="機甲", text="警告：偵測到近戰目標。啟動排除程序。", set={"expression": "fierce", "overlays": ["mecha_red"]},
          camera="mecha", mood="hangar", particle="sparks", fx="lockon", talk=True),
        S(speaker="旁白", text="機槍火線掃過街面，碎石四濺。劍客側身滑步，貼地而行。", set={"expression": "fierce", "overlays": ["blade_glow", "mecha_red"]},
          camera="full", mood="battle_dusk", particle="debris",
          fx=[{"type": "muzzle", "x": 0.80, "y": 0.50, "angle": 3.14}, {"type": "speedlines"}]),
        S(speaker="劍客", text="就是現在——！", set={"stage": "strike", "expression": "fierce", "overlays": ["blade_glow"]},
          camera="hero", mood="battle_day", particle="sparks", fx={"type": "slash", "x": 0.55, "y": 0.42, "angle": -0.5}, talk=True),
        S(speaker="旁白", text="刀光斬在裝甲上，裂縫沿著核心蔓延。", set={"stage": "strike", "expression": "fierce", "overlays": ["damage"]},
          camera="mecha", mood="explosion", particle="sparks", fx=["impact", {"type": "explosion", "x": 0.74, "y": 0.45}]),
        S(speaker="劍客", text="結束了。", set={"stage": "default", "expression": "default", "overlays": ["damage"]},
          camera="full", mood="rain_night", particle="rain", talk=True),
    ]
    manifest = {
        "format_version": 1, "id": "action_demo", "title": "動作演出範例：劍客 vs 機甲", "base": "base.png",
        "groups": [
            {"id": "stage", "label": "姿勢", "mode": "single", "z_index": 10, "default": "default",
             "items": [{"id": "default", "label": "備戰", "file": None}, {"id": "strike", "label": "斬擊", "file": "stage_strike.png", "diff_threshold": 10}]},
            {"id": "expression", "label": "表情", "mode": "single", "z_index": 20, "default": "default",
             "items": [{"id": "default", "label": "冷靜", "file": None}, {"id": "fierce", "label": "戰意", "file": "expr_fierce.png", "diff_threshold": 10}]},
            {"id": "overlays", "label": "疊層特效", "mode": "multi", "z_index": 30,
             "items": [{"id": "blade_glow", "label": "刀刃發光", "file": "fx_blade_glow.png", "default": False},
                       {"id": "mecha_red", "label": "機甲紅眼", "file": "fx_mecha_red.png", "default": False, "diff_threshold": 10},
                       {"id": "damage", "label": "裝甲裂痕", "file": "fx_damage.png", "default": False}]},
        ],
        "cameras": [
            {"id": "full", "label": "全景", "x": 0.5, "y": 0.5, "zoom": 1.0},
            {"id": "hero", "label": "劍客", "x": 0.28, "y": 0.45, "zoom": 1.9},
            {"id": "mecha", "label": "機甲", "x": 0.76, "y": 0.38, "zoom": 1.8},
        ],
        "defaults": {"mood": "battle_dusk", "particle": "embers", "breathe": True, "breath_rate": 0.9, "blink": False,
                     "rhythm": 0, "jiggle": 0.0, "mode": "avg"},
        "script": script,
    }
    mpath = out_dir / DEFAULT_MANIFEST_NAME
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return mpath


def build_action_demo(out_html: str | Path, *, work_dir: str | Path | None = None) -> Path:
    if work_dir is not None:
        return pack_folder(draw_demo_scene(Path(work_dir)), out_html)
    with tempfile.TemporaryDirectory(prefix="t2vn_cg_action_") as td:
        return pack_folder(draw_demo_scene(Path(td)), out_html)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="產生動作類示範 HTML")
    ap.add_argument("--out", default="action_demo.html")
    ap.add_argument("--work-dir", default=None)
    a = ap.parse_args(argv)
    print(build_action_demo(a.out, work_dir=a.work_dir))


if __name__ == "__main__":
    main()
