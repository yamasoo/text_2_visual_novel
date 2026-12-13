"""視覺實驗室共用基礎畫風預設（同時適配 Anima 標籤與 MOSS-Image 自然語言）。

讓單圖動態、圖文差分 AVG、短篇小說匯入與設定頁共用同一組基礎畫風選單，
不用每部作品手動寫重複的畫風詞。
"""
from __future__ import annotations

from typing import Any

STYLE_PRESETS: list[dict[str, str]] = [
    {
        "id": "",
        "label": "（不指定：依模型預設）",
        "anima_tags": "",
        "moss_desc": "",
    },
    {
        "id": "galgame_cel",
        "label": "日系 Galgame 賽璐璐（清晰線條・明亮膚色）",
        "anima_tags": "anime coloring, cel shading, clean lineart, visual novel cg, vibrant colors, crisp details",
        "moss_desc": "Japanese visual novel CG illustration with clean cel shading, crisp lineart, and vibrant luminous colors.",
    },
    {
        "id": "modern_anime_cg",
        "label": "商業精緻立繪／CG（細膩光影・高完成度）",
        "anima_tags": "modern anime illustration, detailed shading, soft rim lighting, delicate skin texture, highres, masterpiece",
        "moss_desc": "High-budget modern anime CG illustration with delicate skin shading, soft rim lighting, and rich depth.",
    },
    {
        "id": "cinematic_painterly",
        "label": "厚塗電影光影（戲劇對比・景深氛圍）",
        "anima_tags": "painterly anime style, dramatic lighting, volumetric light, depth of field, cinematic composition, rich shadows",
        "moss_desc": "Painterly anime illustration with dramatic cinematic lighting, volumetric glow, and shallow depth of field.",
    },
    {
        "id": "soft_watercolor",
        "label": "透明水彩柔光（柔和筆觸・文藝浪漫）",
        "anima_tags": "watercolor medium, soft pastel colors, dreamy lighting, gentle brushwork, delicate atmosphere",
        "moss_desc": "Soft anime watercolor illustration with gentle translucent washes, pastel highlights, and dreamy lighting.",
    },
    {
        "id": "retro_90s_anime",
        "label": "復古 90 年代賽璐璐（膠片顆粒・經典動漫）",
        "anima_tags": "1990s anime style, retro artstyle, film grain, classic cel shading, warm vintage palette",
        "moss_desc": "Classic 1990s anime cel illustration with subtle film grain, hand-painted background feel, and warm vintage palette.",
    },
    {
        "id": "monochrome_manga",
        "label": "黑白網點漫畫（鋼筆線條・戲劇網點）",
        "anima_tags": "monochrome, greyscale, manga style, screentone, crisp ink lineart, dramatic hatching",
        "moss_desc": "Japanese monochrome manga illustration with crisp ink linework, screentone shading, and high-contrast composition.",
    },
]

_PRESET_MAP = {p["id"]: p for p in STYLE_PRESETS}
STYLE_IDS = tuple(p["id"] for p in STYLE_PRESETS if p["id"])


def get_preset(style_id: str) -> dict[str, str]:
    return _PRESET_MAP.get(str(style_id or "").strip().lower(), STYLE_PRESETS[0])


def style_prefix(style_id: str, custom_tags: str = "", *, engine: str = "anima") -> str:
    """依目前出圖引擎（anima / moss）回傳要附加的畫風描述或標籤。"""
    p = get_preset(style_id)
    base = p["moss_desc"] if (engine or "anima").lower() == "moss" else p["anima_tags"]
    extra = str(custom_tags or "").strip()
    if base and extra:
        return f"{base}, {extra}" if engine != "moss" else f"{base} {extra}"
    return base or extra


def style_from_config(config: Any) -> tuple[str, str]:
    st = getattr(config, "lab_style", None) or {}
    return str(st.get("preset") or "").strip(), str(st.get("custom_tags") or "").strip()
