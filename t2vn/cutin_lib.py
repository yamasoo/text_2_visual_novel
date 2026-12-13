"""視覺實驗室共用「插入小分鏡（Cut-in）」素材庫（works/_lab/cutins/）。

支援：
- 內建常用表情／局部特寫／成人向斷面小分鏡範本（一般向與成人向嚴格分軌）
- 透過 ComfyUI（Anima 或 MOSS-Image）一鍵生成並存進共用庫，跨所有短篇與圖文差分 AVG 重複利用
- 支援使用者直接上傳既有小分鏡 PNG 納入共用庫
"""
from __future__ import annotations

import base64
import io
import json
import random
import re
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from . import art_gen, lab_styles
from .errors import JobStopped, T2vnError

CUTIN_DIR = "cutins"
LIB_FILE = "library.json"

# 內建常用插入小分鏡範本（key 一律小寫英文；adult=True 僅在 adult_mode 開啟時顯示與使用）
BUILTIN_TEMPLATES: list[dict[str, Any]] = [
    # ── 一、角色專屬型（use_char=True，自動帶入本篇主角外貌） ──
    {
        "id": "blush_closeup",
        "label": "臉紅羞赧特寫",
        "adult": False,
        "use_char": True,
        "pos": "tr",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, extreme close-up, face focus, eyes and cheeks, heavy blush, shy expression, glossy eyes, warm lighting, full frame",
        "moss_prompt": "Extreme close-up anime visual novel cut-in focusing tightly on blushing cheeks and shy glossy eyes, full frame with no black borders, warm romantic lighting.",
        "negative_extra": "black bars, letterbox, border, frame, full body, text",
    },
    {
        "id": "shock_eyes",
        "label": "震驚瞳孔特寫",
        "adult": False,
        "use_char": True,
        "pos": "tr",
        "shape": "wide",
        "anima_prompt": "newest, masterpiece, best quality, extreme close-up, eyes only, wide eyes, dilated pupils, shocked expression, dramatic lighting, full frame",
        "moss_prompt": "Extreme close-up anime cut-in filling the entire frame with wide shocked eyes and dilated pupils, sharp contrast, no black bars or borders.",
        "negative_extra": "black bars, letterbox, border, frame, full body, text",
    },
    {
        "id": "kiss_closeup",
        "label": "雙唇親吻特寫",
        "adult": False,
        "use_char": True,
        "pos": "br",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, extreme close-up, lips focus, 1girl, 1boy, kissing, lips touching, cropped face, soft blush, warm rim lighting, shallow depth of field",
        "moss_prompt": "Extreme close-up anime cut-in tightly cropped on two pairs of lips kissing tenderly, soft blush and golden rim lighting, full frame.",
        "negative_extra": "full body, upper body, black bars, border, text",
    },
    {
        "id": "french_kiss",
        "label": "濕潤舌吻拉絲特寫",
        "adult": True,
        "use_char": True,
        "pos": "br",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, lips focus, french kiss, saliva trail, tongues intertwined, heavy blush, glistening lips, warm intimate lighting, full frame",
        "moss_prompt": "Extreme close-up anime adult cut-in tightly cropped on a deep wet french kiss with glistening saliva trail and flushed cheeks, warm dim lighting, full frame.",
        "negative_extra": "full body, black bars, border, text",
    },
    {
        "id": "shy_avert_eyes",
        "label": "害羞移開視線",
        "adult": False,
        "use_char": True,
        "pos": "tr",
        "shape": "wide",
        "anima_prompt": "newest, masterpiece, best quality, extreme close-up, face focus, looking away, embarrassed, heavy blush, furrowed brows, biting lip, soft lighting, full frame",
        "moss_prompt": "Extreme close-up anime cut-in of an embarrassed character averting her gaze with heavy blush and trembling lips, full frame with no black bars.",
        "negative_extra": "black bars, letterbox, border, full body, text",
    },
    {
        "id": "seductive_wink",
        "label": "魅惑挑逗眼神",
        "adult": True,
        "use_char": True,
        "pos": "tr",
        "shape": "wide",
        "anima_prompt": "newest, masterpiece, best quality, extreme close-up, face focus, bedroom eyes, half-closed eyes, seductive smile, slight blush, glossy lips, warm candlelight, full frame",
        "moss_prompt": "Extreme close-up anime cut-in of seductive half-lidded bedroom eyes and a teasing smile in warm dim light, full frame with no black bars.",
        "negative_extra": "black bars, letterbox, border, full body, text",
    },
    {
        "id": "endure_bite_lip",
        "label": "忍耐咬唇特寫",
        "adult": True,
        "use_char": True,
        "pos": "tr",
        "shape": "wide",
        "anima_prompt": "newest, masterpiece, best quality, extreme close-up, face focus, biting lower lip, enduring pleasure, trembling eyes, tears in eyes, heavy blush, sweat drops, full frame",
        "moss_prompt": "Extreme close-up anime cut-in of a flushed face biting her lower lip to hold back moans, teary eyes and sweat drops, full frame with no black bars.",
        "negative_extra": "black bars, letterbox, border, full body, text",
    },
    {
        "id": "dazed_heart_eyes",
        "label": "迷離失神／愛心眼",
        "adult": True,
        "use_char": True,
        "pos": "tr",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, face focus, heart-shaped pupils, dazed expression, heavy blush, parted lips, panting, sweat, dreamy lighting, full frame",
        "moss_prompt": "Extreme close-up anime adult cut-in of a dazed flushed face with glossy heart-shaped pupils and parted panting lips, warm dreamy lighting, full frame.",
        "negative_extra": "black bars, letterbox, border, full body, text",
    },
    {
        "id": "climax_face",
        "label": "高潮失神／翻白眼特寫",
        "adult": True,
        "use_char": True,
        "pos": "tr",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, face focus, 1girl, ahegao, rolling eyes, heavy blush, sweat drops, tears of pleasure, open mouth, tongue out, full frame",
        "moss_prompt": "Extreme close-up anime adult cut-in tightly framing a flushed woman's face in ecstatic climax with rolling eyes, heavy blush, sweat, and parted lips, full frame with no black bars.",
        "negative_extra": "full body, black bars, letterbox, border, text",
    },
    {
        "id": "afterglow_face",
        "label": "事後餘韻喘息臉",
        "adult": True,
        "use_char": True,
        "pos": "tr",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, extreme close-up, face focus, afterglow, exhausted, sweaty messy hair sticking to cheeks, soft blush, half-open unfocused eyes, parted lips, warm soft light, full frame",
        "moss_prompt": "Extreme close-up anime cut-in of an exhausted flushed face in soft afterglow, damp hair strands clinging to sweaty cheeks, half-closed dreamy eyes, full frame.",
        "negative_extra": "black bars, letterbox, border, full body, text",
    },
    {
        "id": "facial_aftermath",
        "label": "顏射事後特寫",
        "adult": True,
        "use_char": True,
        "pos": "tr",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, face focus, cum on face, facial, heavy blush, messy hair, dazed eyes, parted lips, sweat, warm lighting, full frame",
        "moss_prompt": "Extreme close-up anime adult cut-in of a flushed dazed face glistening with white droplets on cheeks and lips in warm dim light, full frame.",
        "negative_extra": "black bars, letterbox, border, full body, text",
    },
    # ── 二、全站共用型（use_char=False，極近距無臉微距／斷面，跨作品重複利用） ──
    {
        "id": "hand_grip_sheets",
        "label": "緊抓床單／手指蜷縮",
        "adult": False,
        "use_char": False,
        "pos": "bl",
        "shape": "wide",
        "anima_prompt": "newest, masterpiece, best quality, extreme close-up, macro focus, hands only, slender fingers tightly gripping crumpled white bedsheets, knuckles tense, soft dramatic lighting, full frame",
        "moss_prompt": "Extreme close-up anime cut-in focusing only on slender trembling fingers tightly clutching wrinkled white bedsheets, dramatic soft lighting, strictly no face or body.",
        "negative_extra": "face, head, eyes, hair, portrait, upper body, full body, text, black bars",
    },
    {
        "id": "nipple_tease",
        "label": "胸部／敏感點挑逗微距",
        "adult": True,
        "use_char": False,
        "pos": "br",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, macro focus, headless, out of frame, breast focus, fingertips teasing nipple, flushed soft skin, glistening sweat, warm dim lighting",
        "moss_prompt": "Extreme macro close-up anime adult cut-in tightly cropped on soft flushed breast skin being gently teased by fingertips, glistening sweat, strictly headless with no face visible.",
        "negative_extra": "face, head, eyes, mouth, hair, portrait, full body, text, black bars",
    },
    {
        "id": "panties_aside",
        "label": "褪衣／撥開貼身衣物",
        "adult": True,
        "use_char": False,
        "pos": "bl",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, macro focus, headless, out of frame, panties aside, fingers pulling lace lingerie aside, smooth thighs, glistening skin, warm lighting",
        "moss_prompt": "Extreme macro close-up anime adult cut-in tightly cropped on delicate fingers pulling lace panties aside at the hips, smooth glistening skin, strictly headless with no face or upper body.",
        "negative_extra": "face, head, eyes, mouth, hair, portrait, breasts, upper body, full body, text, black bars",
    },
    {
        "id": "arousal",
        "label": "勃起／興奮局部特寫",
        "adult": True,
        "use_char": False,
        "pos": "br",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, macro focus, headless, out of frame, penis focus, erection, veins, glistening sweat, steam, warm dramatic lighting, cropped lower body only",
        "moss_prompt": "Extreme macro close-up anime adult cut-in tightly cropped on male groin erection only, glistening with sweat and warm moody steam, strictly headless with no face or upper body visible.",
        "negative_extra": "face, head, eyes, mouth, hair, portrait, upper body, full body, hand holding, two people, text, sound effects, black bars",
    },
    {
        "id": "wet_arousal",
        "label": "濕潤敏感局部微距",
        "adult": True,
        "use_char": False,
        "pos": "bl",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, macro focus, headless, out of frame, female lower body focus, glistening wet skin, inner thighs, steam, warm intimate lighting, cropped crotch only",
        "moss_prompt": "Extreme macro close-up anime adult cut-in tightly cropped on glistening wet inner thighs and flushed skin with soft steam, strictly headless with no face or upper body visible.",
        "negative_extra": "face, head, eyes, mouth, hair, portrait, breasts, upper body, full body, text, black bars",
    },
    {
        "id": "insertion_closeup",
        "label": "結合瞬間局部微距",
        "adult": True,
        "use_char": False,
        "pos": "br",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, macro focus, headless, out of frame, penetration closeup, vaginal insertion, glistening fluids, warm flushed skin, cropped lower hips only",
        "moss_prompt": "Extreme macro close-up anime adult cut-in tightly cropped on the intimate point of penetration between lower hips, glistening moisture and warm lighting, strictly headless with no faces or upper bodies.",
        "negative_extra": "face, head, eyes, mouth, hair, portrait, breasts, upper body, full body, text, sound effects, black bars",
    },
    {
        "id": "xray_penetration",
        "label": "體內深入斷面透視（X-ray）",
        "adult": True,
        "use_char": False,
        "pos": "br",
        "shape": "circle",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, isolated cross-section diagram only, x-ray penetration, internal view, glowing pink anime anatomical illustration, clean pink gradient background, no outer body",
        "moss_prompt": "Isolated anime adult cross-section x-ray diagram filling the frame, showing deep internal penetration inside a stylized glowing pink anatomical view against a clean soft pink background, strictly diagram only with no outer character.",
        "negative_extra": "face, head, eyes, hair, portrait, full body, lying down, bed, clothes, girl, person, text, label, black bars",
    },
    {
        "id": "piston_motion",
        "label": "激烈抽插動態局部",
        "adult": True,
        "use_char": False,
        "pos": "br",
        "shape": "wide",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, macro focus, headless, out of frame, intense thrusting motion, hips pressed together, flying sweat droplets, motion blur, dramatic speed lines, cropped hips only",
        "moss_prompt": "Extreme macro close-up anime adult cut-in tightly cropped on intense thrusting hips with flying sweat droplets and dynamic motion lines, strictly headless with no faces or upper bodies.",
        "negative_extra": "face, head, eyes, mouth, hair, portrait, upper body, full body, text, katakana, sound effects, black bars",
    },
    {
        "id": "belly_bulge",
        "label": "小腹微隆起局部特寫",
        "adult": True,
        "use_char": False,
        "pos": "bl",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, macro focus, headless, out of frame, stomach bulge, lower abdomen focus, smooth flushed belly skin, sweat drops, warm rim lighting, cropped abdomen only",
        "moss_prompt": "Extreme macro close-up anime adult cut-in tightly cropped on a smooth flushed lower abdomen with subtle stomach bulge and glistening sweat drops, strictly headless with no face or breasts.",
        "negative_extra": "face, head, eyes, mouth, hair, portrait, breasts, full body, text, black bars",
    },
    {
        "id": "ejaculation",
        "label": "射精噴射特寫",
        "adult": True,
        "use_char": False,
        "pos": "tr",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, macro focus, headless, out of frame, ejaculation, cum burst, white liquid splash, glistening droplets, dynamic motion lines, bright climax flash, cropped anatomical focus only",
        "moss_prompt": "Extreme macro close-up anime adult cut-in tightly cropped on dynamic white liquid ejaculation splash and glistening droplets against warm skin, bright climax flash, strictly no face, no head, no full body, no text.",
        "negative_extra": "face, head, eyes, mouth, hair, portrait, upper body, full body, girl face, text, sound effects, katakana, black bars",
    },
    {
        "id": "xray_creampie",
        "label": "子宮內射斷面透視（X-ray）",
        "adult": True,
        "use_char": False,
        "pos": "br",
        "shape": "circle",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, isolated cross-section diagram only, internal cumshot, x-ray, uterus, cervix, creampie, glowing pink anime anatomical illustration, clean pink gradient background, no outer body",
        "moss_prompt": "Isolated anime adult cross-section x-ray diagram filling the entire square frame, showing internal creampie inside a stylized glowing pink uterus against a clean soft pink background, strictly diagram only with no outer body or character visible.",
        "negative_extra": "face, head, eyes, hair, portrait, full body, lying down, bed, clothes, girl, person, text, label, black bars",
    },
    {
        "id": "toes_curl",
        "label": "高潮腳趾蜷縮特寫",
        "adult": False,
        "use_char": False,
        "pos": "bl",
        "shape": "wide",
        "anima_prompt": "newest, masterpiece, best quality, extreme close-up, macro focus, bare feet only, curled toes pressing into rumpled white bedsheets, warm rim lighting, intimate atmosphere, full frame",
        "moss_prompt": "Extreme close-up anime cut-in focusing only on bare feet with curled tense toes pressing into wrinkled white bedsheets in warm evening light, strictly no face or upper body.",
        "negative_extra": "face, head, eyes, hair, portrait, upper body, full body, text, black bars",
    },
    {
        "id": "fluid_drip",
        "label": "結合處／液體溢出特寫",
        "adult": True,
        "use_char": False,
        "pos": "bl",
        "shape": "square",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, extreme close-up, macro focus, headless, out of frame, crotch focus, thighs, overflowing cum, dripping white fluid, glistening skin, soft steam, cropped lower body only",
        "moss_prompt": "Extreme macro close-up anime adult cut-in tightly cropped on inner thighs and lower hips only, glistening skin with overflowing white fluids dripping slowly in warm steam, strictly headless with no face, breasts, or upper body visible.",
        "negative_extra": "face, head, eyes, mouth, hair, portrait, breasts, upper body, full body, character face, text, black bars",
    },
    {
        "id": "xray_full",
        "label": "事後注滿斷面透視（X-ray）",
        "adult": True,
        "use_char": False,
        "pos": "br",
        "shape": "circle",
        "anima_prompt": "newest, masterpiece, best quality, nsfw, isolated cross-section diagram only, x-ray, uterus completely filled with white liquid, gentle warm glow, pink anime anatomical illustration, clean pink background, no outer body",
        "moss_prompt": "Isolated anime adult cross-section x-ray diagram filling the frame, showing a stylized glowing pink uterus peacefully filled with white fluid in soft afterglow, strictly diagram only with no outer body.",
        "negative_extra": "face, head, eyes, hair, portrait, full body, lying down, bed, clothes, girl, person, text, label, black bars",
    },
]

_TPL_MAP = {t["id"]: t for t in BUILTIN_TEMPLATES}


class CutinError(T2vnError):
    """共用小分鏡素材庫操作失敗。"""


def cutin_dir(work: Path) -> Path:
    return work / CUTIN_DIR


def _safe_id(name: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", (name or "").strip().lower()).strip("_")
    return (s or "cutin")[:36]


def _load_meta(work: Path) -> dict[str, Any]:
    p = cutin_dir(work) / LIB_FILE
    if not p.is_file():
        return {"items": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"items": {}}
    except Exception:
        return {"items": {}}


def _save_meta(config: Any, work: Path, data: dict[str, Any]) -> None:
    d = cutin_dir(work)
    art_gen._write_bytes(config, d / LIB_FILE, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def list_cutins(work: Path, *, adult_mode: bool = False, override_dir: Path | None = None) -> list[dict[str, Any]]:
    """列出所有可用的小分鏡（優先讀取本篇專屬 override_dir，其次共用庫 works/_lab/cutins/）。"""
    d = cutin_dir(work)
    saved = (_load_meta(work).get("items") or {})
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for tpl in BUILTIN_TEMPLATES:
        if tpl["adult"] and not adult_mode:
            continue
        cid = tpl["id"]
        seen.add(cid)
        fp_shared = d / f"{cid}.png"
        fp_local = (override_dir / f"{cid}.png") if override_dir else None
        has_local = bool(fp_local and fp_local.is_file())
        has_shared = fp_shared.is_file()
        extra = saved.get(cid) or {}
        out.append({
            **tpl,
            "has_image": has_local or has_shared,
            "has_local": has_local,
            "has_shared": has_shared,
            "scope": "local" if has_local else ("shared" if has_shared else "none"),
            "custom": False,
            "updated": extra.get("updated", 0),
        })
    for cid, info in saved.items():
        if cid in seen or not isinstance(info, dict):
            continue
        if info.get("adult") and not adult_mode:
            continue
        fp = d / f"{cid}.png"
        if not fp.is_file():
            continue
        out.append({
            "id": cid,
            "label": str(info.get("label") or cid),
            "adult": bool(info.get("adult")),
            "pos": str(info.get("pos") or "tr"),
            "has_image": True,
            "has_local": False,
            "has_shared": True,
            "scope": "shared",
            "custom": True,
            "updated": info.get("updated", 0),
        })
    return out


def cutin_file(work: Path, cutin_id: str, *, override_dir: Path | None = None) -> Path:
    cid = _safe_id(cutin_id)
    if override_dir:
        local = override_dir / f"{cid}.png"
        if local.is_file():
            return local
    p = cutin_dir(work) / f"{cid}.png"
    if not p.is_file():
        raise CutinError(f"找不到小分鏡圖檔：{cid}")
    return p


def cutin_data_urls(
    work: Path,
    wanted_ids: list[str] | set[str],
    *,
    adult_mode: bool = False,
    override_dir: Path | None = None,
) -> dict[str, dict[str, str]]:
    """將指定 ID 清單中「已存在」的小分鏡圖轉成 {src, shape, pos}，封裝進單檔 HTML 後自動依形狀（方／橫條／圓）裁切。"""
    d = cutin_dir(work)
    saved = (_load_meta(work).get("items") or {})
    out: dict[str, dict[str, str]] = {}
    for raw_id in wanted_ids:
        cid = _safe_id(str(raw_id or ""))
        if not cid or cid in out:
            continue
        tpl = _TPL_MAP.get(cid) or saved.get(cid) or {}
        if tpl.get("adult") and not adult_mode:
            continue
        fp = (override_dir / f"{cid}.png") if (override_dir and (override_dir / f"{cid}.png").is_file()) else (d / f"{cid}.png")
        if not fp.is_file():
            continue
        try:
            with Image.open(fp) as im:
                rgb = im.convert("RGB")
                rgb.thumbnail((512, 512), Image.LANCZOS)
                buf = io.BytesIO()
                rgb.save(buf, "WEBP", quality=84)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                out[cid] = {
                    "src": f"data:image/webp;base64,{b64}",
                    "shape": str(tpl.get("shape") or "square"),
                    "pos": str(tpl.get("pos") or "tr"),
                }
        except Exception:
            continue
    return out


def upload_cutin(config: Any, work: Path, *, cutin_id: str, label: str = "", image_bytes: bytes,
                 adult: bool = False, pos: str = "tr") -> dict[str, Any]:
    """上傳自訂小分鏡圖納入共用素材庫。"""
    cid = _safe_id(cutin_id or label)
    try:
        with Image.open(io.BytesIO(image_bytes)) as im:
            rgb = im.convert("RGB")
            buf = io.BytesIO()
            rgb.save(buf, "PNG")
    except Exception as exc:
        raise CutinError(f"圖片無法解析：{exc}") from exc
    art_gen._write_bytes(config, cutin_dir(work) / f"{cid}.png", buf.getvalue())
    meta = _load_meta(work)
    items = meta.setdefault("items", {})
    items[cid] = {
        "label": (label or cid)[:32],
        "adult": bool(adult and getattr(config, "adult_mode", False)),
        "pos": pos if pos in ("tr", "tl", "br", "bl") else "tr",
        "updated": int(time.time()),
    }
    _save_meta(config, work, meta)
    return {"id": cid, "has_image": True, **items[cid]}


def generate_cutin(config: Any, work: Path, backend: Any, cutin_id: str, *,
                   prompt_override: str = "", style_id: str = "", custom_style: str = "",
                   char_tags: str = "", out_dir: Path | None = None,
                   seed: int | None = None, should_stop: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """用目前 ComfyUI profile（Anima 或 MOSS-Image）生成小分鏡（out_dir 為空存共用庫，有傳則存該作品專屬覆寫）。"""
    cid = _safe_id(cutin_id)
    tpl = _TPL_MAP.get(cid)
    if tpl is None:
        raise CutinError(f"未知的小分鏡範本：{cid}")
    if tpl["adult"] and not getattr(config, "adult_mode", False):
        raise CutinError("成人向模式未開啟，無法生成成人向小分鏡")

    art = art_gen.load_art(work)
    profile = art_gen.resolve_profile(backend, art, config)
    kind = str(profile.get("kind") or "anima").lower()
    if kind not in ("anima", "moss"):
        raise CutinError("目前出圖 profile 不支援小分鏡生成")

    cfg_style, cfg_custom = lab_styles.style_from_config(config)
    use_style = style_id or cfg_style
    use_custom = custom_style or cfg_custom
    prefix = lab_styles.style_prefix(use_style, use_custom, engine=kind)

    base_prompt = (prompt_override or "").strip() or (tpl["moss_prompt"] if kind == "moss" else tpl["anima_prompt"])
    ctags = str(char_tags or "").strip()
    # 僅眼／臉類（use_char=True）才帶入角色外貌；局部／斷面類嚴格不帶人物避免多出無關人臉與身體
    if ctags and tpl.get("use_char", True):
        base_prompt = f"{base_prompt}, {ctags}" if kind != "moss" else f"{base_prompt} Character appearance: {ctags}."
    prompt = f"{prefix}, {base_prompt}" if (prefix and kind != "moss") else (f"{prefix} {base_prompt}".strip() if prefix else base_prompt)
    neg_parts = ["lowres", "bad anatomy", "bad hands", "text", "watermark", "error"]
    if tpl.get("negative_extra"):
        neg_parts.append(str(tpl["negative_extra"]))
    negative = ", ".join(neg_parts)
    used_seed = random.randrange(2**31) if seed is None else int(seed)
    wf = backend.prepare(profile, prompt, negative, used_seed, 768, 768)
    try:
        images = backend.run(wf, should_stop)
    except JobStopped:
        raise
    except art_gen.ImageFailure as exc:
        raise CutinError(f"ComfyUI 生成小分鏡失敗：{exc}") from exc
    if not images:
        raise CutinError("ComfyUI 沒有回傳圖片")

    with Image.open(io.BytesIO(images[0])) as im:
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "PNG")
    target_dir = out_dir if out_dir is not None else cutin_dir(work)
    art_gen._write_bytes(config, target_dir / f"{cid}.png", buf.getvalue())
    if out_dir is None:
        meta = _load_meta(work)
        items = meta.setdefault("items", {})
        items[cid] = {"label": tpl["label"], "adult": tpl["adult"], "pos": tpl["pos"], "updated": int(time.time())}
        _save_meta(config, work, meta)
    return {"id": cid, "label": tpl["label"], "has_image": True, "engine": kind, "scope": "local" if out_dir else "shared"}
