"""單張圖出動圖：一張圖（人物＋場景）→ 視差、粒子、光線，單檔 HTML，可另存 Wallpaper Engine 專案。

不依附任何作品，存在 ``works/_lab/single/<id>/``：``source.png``、選用的 ``mask.png``（白＝人物）、``motion.png``（白＝頭髮、衣服）。
遮罩有三種來源：不用（只做視差與粒子）、自動（ComfyUI 的 Manga Person Mask 節點）、手動（上傳或在畫面上塗）。
"""

from __future__ import annotations

import io
import json
import random
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Protocol

from PIL import Image, ImageChops, ImageFilter

from . import art_gen, minimax_workflow, scene_lab, video_stitch, visual_lab
from .errors import JobStopped, T2vnError

SINGLE_DIR = "single"
META_NAME = "single.json"
MASK_NAME = "mask.png"
MOTION_NAME = "motion.png"
JIGGLE_NAME = "jiggle.png"
HTML_NAME = "scene.html"
WE_DIR = "wallpaper_engine"
RENDER_DIR = "renders"
RENDER_FORMATS = ("mp4", "webm", "gif", "webp")
VIDEO_CHAIN_FORMATS = ("mp4", "webm")
ANIM_PACK_DIR = "anim_pack"
CHAIN_HISTORY_NAME = "chain_history.json"
PERSON_MODEL = "anime_seg/isnetis.onnx"
FACE_PARTS = ("eyes", "mouth")                  # 眨眼、說話：用筆刷塗區域（斜的也行），ComfyUI 局部重繪成閉眼、張嘴
FACE_PROMPT = {"eyes": "closed eyes", "mouth": "open mouth, talking"}
FACE_BASE_PROMPT = "anime, 1girl, face, close-up"
FACE_MAX_COVER = 0.05                           # 區域最多佔整張圖 5%
WORK_SIZE = 1024


class SingleError(T2vnError):
    """單圖動態場景的錯誤。"""


def root(work: Path) -> Path:
    return work / SINGLE_DIR


def folder(work: Path, item_id: str) -> Path:
    cg = scene_lab.core()  # noqa: F841  (確保 scene_core 找得到，錯誤早點出)
    if not item_id or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789_" for ch in item_id):
        raise SingleError("不合法的 id：%r" % item_id)
    return root(work) / item_id


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _mask_path(d: Path, kind: str) -> Path:
    return d / {"mask": MASK_NAME, "motion": MOTION_NAME, "jiggle": JIGGLE_NAME}.get(kind, f"face_{kind}_mask.png")


def load(work: Path, item_id: str) -> dict[str, Any]:
    path = folder(work, item_id) / META_NAME
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SingleError("找不到這個項目：%s" % item_id) from exc
    d = folder(work, item_id)
    meta["has_mask"], meta["has_motion"], meta["has_jiggle"], meta["has_scene"] = (
        (d / MASK_NAME).is_file(), (d / MOTION_NAME).is_file(), (d / JIGGLE_NAME).is_file(), (d / HTML_NAME).is_file()
    )
    meta["face_masks"] = [k for k in FACE_PARTS if _mask_path(d, k).is_file()]
    meta["face_layers"] = [k for k in FACE_PARTS if (d / f"face_{k}.png").is_file()]
    meta["has_we"] = (d / WE_DIR / "project.json").is_file()
    meta["renders"] = list_renders(work, item_id)
    meta["has_anim_pack"] = (d / ANIM_PACK_DIR / "anim_manifest.json").is_file()
    return meta


def _save(config: Any, work: Path, meta: dict[str, Any]) -> None:
    clean = {k: v for k, v in meta.items() if not k.startswith("has_")}
    art_gen._write_json(config, folder(work, meta["id"]) / META_NAME, clean)


def overview(work: Path) -> dict[str, Any]:
    items = []
    for d in sorted(root(work).iterdir()) if root(work).is_dir() else []:
        if (d / META_NAME).is_file():
            try:
                items.append(load(work, d.name))
            except SingleError:
                continue
    return {"items": items}


def file_path(work: Path, rel: str) -> Path:
    parts = Path(rel).parts
    if len(parts) != 2 or parts[1] not in ("source.png", MASK_NAME, MOTION_NAME, JIGGLE_NAME, HTML_NAME, *[f"face_{k}{x}.png" for k in FACE_PARTS for x in ("", "_mask")]):
        raise SingleError("不能讀這個檔案")
    path = folder(work, parts[0]) / parts[1]
    if not path.is_file():
        raise SingleError("檔案不存在")
    return path


def _extract_png_prompt(opened: Image.Image) -> str:
    """從 PNG metadata（A1111/Forge parameters、NovelAI Description、ComfyUI prompt JSON）自動抽出原始生圖 Prompt。"""
    info = getattr(opened, "info", None) or {}
    for key in ("parameters", "Description", "comment", "Comment"):
        val = info.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip().split("Negative prompt:", 1)[0].strip()[:2000]
    raw_prompt = info.get("prompt")
    if isinstance(raw_prompt, str) and raw_prompt.strip():
        try:
            obj = json.loads(raw_prompt)
            if isinstance(obj, dict):
                texts = []
                for node in obj.values():
                    if not isinstance(node, dict):
                        continue
                    ct = str(node.get("class_type") or "")
                    inp = node.get("inputs") or {}
                    if "CLIPTextEncode" in ct and isinstance(inp.get("text"), str) and inp["text"].strip():
                        texts.append(inp["text"].strip())
                if texts:
                    return max(texts, key=len)[:2000]
        except Exception:
            return raw_prompt.strip()[:2000]
    return ""


def _rule_loop_preset(prompt_text: str) -> str:
    low = (prompt_text or "").lower()
    if any(k in low for k in ("cowgirl", "riding", "straddling", "on top", "騎乘")):
        return "cowgirl"
    if any(k in low for k in ("doggystyle", "from behind", "bent over", "all fours", "後入", "背後")):
        return "doggystyle"
    if any(k in low for k in ("missionary", "pinned", "on back", "legs up", "壓倒", "正常位")):
        return "missionary"
    if any(k in low for k in ("fellatio", "blowjob", "oral", "paizuri", "licking", "deepthroat", "口交", "侍奉")):
        return "oral_service"
    if any(k in low for k in ("after sex", "afterglow", "exhausted", "sleeping", "事後", "餘韻")):
        return "afterglow_rest"
    if any(k in low for k in ("ahegao", "orgasm", "climax", "ejaculation", "creampie", "高潮", "射精")):
        return "climax_loop"
    if any(k in low for k in ("teasing", "shy", "undressing", "foreplay", "blush", "挑逗", "前戲")):
        return "foreplay_tease"
    return "auto_escalate"


def plan_loop(config: Any, work: Path, item_id: str, *, prompt_text: str = "", llm: Callable[..., Any] | None = None) -> dict[str, Any]:
    """依單張圖的出圖 Prompt 產生體位匹配的循環預設，或由 AI 編排專屬多段循環時間軸（loop_timeline）。"""
    meta = load(work, item_id)
    use_prompt = (prompt_text or "").strip() or str(meta.get("prompt") or "").strip()
    if prompt_text.strip():
        meta["prompt"] = use_prompt
    matched = _rule_loop_preset(use_prompt)
    timeline: list[dict[str, Any]] = []
    loop_title = ""
    source = "rules"
    llm_error = ""

    if llm is not None and use_prompt:
        sys_msg = (
            "你是成人向／劇情向視覺小說動態 CG 演出導演。請根據這張圖的生圖 Prompt（體位、角度、情緒、服裝），"
            "設計一條 3–5 段的專屬循環演出時間軸（loop_timeline）。只輸出一個合法 JSON 物件，不要任何解釋或 markdown。\n"
            "每個 phase 欄位：dur（秒數 1.8–6.0）、rhythm（0停/1慢/2中/3快/4衝刺）、angle（律動方向角 0–360，騎乘90、後入25–35、壓倒65）、"
            "amp（幅度 0.006–0.026）、jiggle（彈性 0.4–1.0）、breath（喘息頻率 1.0–2.4）、climax（true/false）、"
            "fx（陣列，可選 blush / heartbeat / speed / rblur / mblur / zoompunch / impact / splash / vignette / onomato）。"
        )
        user_msg = json.dumps({
            "image_prompt": use_prompt[:1800],
            "output_format": {
                "title": "專屬循環名稱（6字內）",
                "preset_hint": matched,
                "phases": [
                    {"dur": 3.8, "rhythm": 1, "angle": 90, "amp": 0.012, "jiggle": 0.8, "breath": 1.3, "climax": False, "fx": ["blush", "heartbeat"]},
                    {"dur": 4.0, "rhythm": 3, "angle": 90, "amp": 0.022, "jiggle": 1.0, "breath": 2.0, "climax": False, "fx": ["blush", "speed", "rblur"]},
                    {"dur": 2.4, "rhythm": 4, "angle": 90, "amp": 0.024, "jiggle": 1.0, "breath": 2.3, "climax": True, "fx": ["splash", "blush"]},
                ],
            },
        }, ensure_ascii=False)
        try:
            raw = llm([{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]).text
            a, b = raw.find("{"), raw.rfind("}")
            if a >= 0 and b > a:
                obj = json.loads(raw[a:b + 1])
                raw_ph = obj.get("phases") if isinstance(obj, dict) else None
                if isinstance(raw_ph, list) and raw_ph:
                    valid_fx = {"blush", "heartbeat", "speed", "rblur", "mblur", "zoompunch", "impact", "splash", "vignette", "onomato", "emote", "tilt", "focus"}
                    for ph in raw_ph[:6]:
                        if not isinstance(ph, dict):
                            continue
                        fxs = []
                        for f in (ph.get("fx") or [])[:4]:
                            if isinstance(f, str) and f in valid_fx:
                                fxs.append(f)
                            elif isinstance(f, dict) and f.get("type") in valid_fx:
                                fxs.append(f)
                        timeline.append({
                            "dur": round(max(1.5, min(8.0, float(ph.get("dur") or 3.8))), 2),
                            "rhythm": max(0, min(4, int(ph.get("rhythm") or 0))),
                            "angle": round(float(ph.get("angle") if ph.get("angle") is not None else 90) % 360, 1),
                            "amp": round(max(0.004, min(0.032, float(ph.get("amp") or 0.016))), 4),
                            "jiggle": round(max(0.0, min(1.2, float(ph.get("jiggle") if ph.get("jiggle") is not None else 0.8))), 2),
                            "breath": round(max(0.7, min(2.6, float(ph.get("breath") or 1.4))), 2),
                            "climax": bool(ph.get("climax")),
                            "fx": fxs,
                        })
                    if timeline:
                        loop_title = str(obj.get("title") or "✨ Prompt 專屬編排")[:20]
                        source = "llm"
        except Exception as exc:
            llm_error = str(exc)

    opts = dict(meta.get("options") or {})
    opts["nsfw_loop"] = "custom_prompt" if timeline else matched
    if timeline:
        opts["loop_timeline"] = timeline
        opts["loop_title"] = loop_title
    meta["options"] = opts
    _save(config, work, meta)
    return {
        "nsfw_loop": opts["nsfw_loop"],
        "matched_preset": matched,
        "loop_title": loop_title,
        "loop_timeline": timeline,
        "source": source,
        "llm_error": llm_error,
        "prompt": use_prompt,
    }


def create(
    config: Any,
    work: Path,
    name: str,
    image: bytes,
    *,
    prompt: str = "",
    origin: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from t2vn_cg import cg_core
    if not image:
        raise SingleError("請給一張圖")
    extracted_prompt = ""
    try:
        with Image.open(io.BytesIO(image)) as opened:
            extracted_prompt = _extract_png_prompt(opened)
            opened.load()
            rgba = opened.convert("RGBA")
    except Exception as exc:
        raise SingleError("圖片讀不進來：%s" % exc) from exc
    white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    rgb = Image.alpha_composite(white, rgba).convert("RGB")
    base = cg_core.safe_id(name or "single", "single")
    item_id, n = base, 2
    while (root(work) / item_id).exists():
        item_id, n = f"{base}_{n}", n + 1
    art_gen._write_bytes(config, folder(work, item_id) / "source.png", _png(rgb))
    meta: dict[str, Any] = {
        "id": item_id,
        "title": name or item_id,
        "size": [rgb.width, rgb.height],
        "created": int(time.time()),
        "mask_source": "none",
        "prompt": (prompt or "").strip() or extracted_prompt,
        "options": {},
    }
    if isinstance(origin, dict) and origin:
        clean_origin = {
            str(k): str(v)
            for k, v in origin.items()
            if k in ("short_id", "scene_id", "title", "sent_at") and v not in (None, "")
        }
        if clean_origin:
            meta["origin"] = clean_origin
    _save(config, work, meta)
    return load(work, item_id)


def save_mask(config: Any, work: Path, item_id: str, kind: str, data: bytes) -> dict[str, Any]:
    """手動遮罩：上傳或畫出來的 PNG（白＝要的部分）。kind＝mask（人物）或 motion（頭髮衣服）。"""
    if kind not in ("mask", "motion", "jiggle") + FACE_PARTS:
        raise SingleError("kind 只能是 mask、motion、jiggle、eyes 或 mouth")
    meta = load(work, item_id)
    try:
        with Image.open(io.BytesIO(data)) as opened:
            opened.load()
            gray = opened.convert("RGBA")
            alpha = gray.getchannel("A")
            lum = gray.convert("L")
            # 透明背景＋白筆刷的 PNG：用 alpha；一般黑白圖：用亮度
            use = alpha if alpha.getextrema()[0] < 255 else lum
    except Exception as exc:
        raise SingleError("遮罩讀不進來：%s" % exc) from exc
    if use.getextrema()[1] < 128:
        raise SingleError("遮罩是全黑的（白色才是要的部分）")
    size = tuple(meta["size"])
    use = use.resize(size, Image.LANCZOS)
    if kind in FACE_PARTS:
        cover = float(sum(1 for v in use.point(lambda v: 255 if v > 127 else 0).getdata() if v)) / (size[0] * size[1])
        if cover > FACE_MAX_COVER:
            raise SingleError("%s區域超過整張圖的 %d%%，太大了；請只塗眼睛（或嘴巴）那一小塊" % ("眼睛" if kind == "eyes" else "嘴巴", round(FACE_MAX_COVER * 100)))
        old = folder(work, item_id) / f"face_{kind}.png"           # 區域改了，舊圖層作廢
        if old.is_file():
            config.assert_writable(old)
            old.unlink()
    art_gen._write_bytes(config, _mask_path(folder(work, item_id), kind), _png(use))
    if kind == "mask":
        meta["mask_source"] = "manual"
    meta.pop("built", None)
    _save(config, work, meta)
    return load(work, item_id)


def clear_mask(config: Any, work: Path, item_id: str, kind: str) -> dict[str, Any]:
    meta = load(work, item_id)
    if kind not in ("mask", "motion", "jiggle") + FACE_PARTS:
        raise SingleError("kind 只能是 mask、motion、jiggle、eyes 或 mouth")
    for path in (_mask_path(folder(work, item_id), kind), folder(work, item_id) / f"face_{kind}.png"):
        if path.is_file():
            config.assert_writable(path)
            path.unlink()
    if kind == "mask":
        meta["mask_source"] = "none"
    _save(config, work, meta)
    return load(work, item_id)


def generate_faces(config: Any, work: Path, backend: Any, item_id: str, parts: list[str], *, prompt: str = "", strength: float = 0.5,
                   seed: int | None = None, should_stop: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """依筆刷區域局部重繪：眼睛→閉眼、嘴巴→張嘴。存成 ``face_<part>.png``（整張圖大小的透明圖層，只有區域內有像素）。"""
    meta = load(work, item_id)
    d = folder(work, item_id)
    parts = [p for p in parts if p in FACE_PARTS] or [p for p in FACE_PARTS if _mask_path(d, p).is_file()]
    if not parts:
        raise SingleError("請先在圖上塗出眼睛或嘴巴的區域")
    art = art_gen.load_art(work)
    profile = art_gen.resolve_profile(backend, art, config)
    if profile["kind"] not in ("anima", "moss"):
        raise SingleError("眼口生成目前支援 Anima 與 MOSS-Image 的出圖 profile")
    strength = min(0.8, max(0.2, float(strength)))
    with Image.open(d / "source.png") as opened:
        base = opened.convert("RGB")
    result: dict[str, Any] = {"generated": [], "failed": {}, "stopped": False}
    for part in parts:
        if should_stop():
            result["stopped"] = True
            break
        mask_file = _mask_path(d, part)
        if not mask_file.is_file():
            result["failed"][part] = "還沒塗區域"
            continue
        with Image.open(mask_file) as opened:
            region = opened.convert("L").resize(base.size, Image.LANCZOS).point(lambda v: 255 if v > 127 else 0)
        left, top, right, bottom = region.getbbox() or (0, 0, 1, 1)
        side = max(256, int(round(max(right - left, bottom - top) * 2.6)))
        cx, cy = (left + right) // 2, (top + bottom) // 2
        crop = (cx - side // 2, cy - side // 2, cx - side // 2 + side, cy - side // 2 + side)
        face = Image.new("RGB", (side, side), (127, 127, 127))
        face.paste(base, (-crop[0], -crop[1]))
        mask = Image.new("L", (side, side), 0)
        mask.paste(region, (-crop[0], -crop[1]))
        feather = max(1.0, min(right - left, bottom - top) * 0.06)
        mask = mask.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(feather))
        used = random.randrange(2**31) if seed is None else seed
        image_name = backend.upload(_png(face.resize((WORK_SIZE, WORK_SIZE), Image.LANCZOS)), f"single_{item_id}_{part}.png")
        mask_name = backend.upload(_png(mask.resize((WORK_SIZE, WORK_SIZE), Image.LANCZOS).convert("RGB")), f"single_{item_id}_{part}_mask.png")
        text = ", ".join(x for x in (prompt.strip().strip(","), FACE_BASE_PROMPT, FACE_PROMPT[part]) if x)
        wf, out_id = backend.prepare(profile, text, "", used, WORK_SIZE, WORK_SIZE)
        try:
            images = backend.run((visual_lab.inpaint_graph(wf, image_name, mask_name, strength), out_id), should_stop)
        except JobStopped:
            result["stopped"] = True
            break
        except (art_gen.ImageFailure, visual_lab.LabError) as exc:
            result["failed"][part] = str(exc)
            continue
        if not images:
            result["failed"][part] = "ComfyUI 沒有回傳圖片"
            continue
        with Image.open(io.BytesIO(images[0])) as painted:
            patch = painted.convert("RGB").resize((side, side), Image.LANCZOS)
        alpha = mask
        if part == "eyes":                       # 眼睛只留明顯改過的地方，避免整片膚色在閃
            area = visual_lab.changed_area(face, patch, base.width)
            if area is not None and ImageChops.multiply(mask, area).getbbox():
                alpha = ImageChops.multiply(mask, area)
        layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
        piece = patch.convert("RGBA")
        piece.putalpha(alpha)
        layer.paste(piece, crop[:2])
        art_gen._write_bytes(config, d / f"face_{part}.png", _png(layer))
        result["generated"].append(part)
    meta.pop("built", None)
    _save(config, work, meta)
    return result


def person_mask_graph(image_name: str, model: str = PERSON_MODEL) -> tuple[dict[str, Any], str]:
    wf = {
        "img": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "seg": {"class_type": "MangaPersonMask", "inputs": {"image": ["img", 0], "model": model, "auto_download": True}},
        "to_img": {"class_type": "MaskToImage", "inputs": {"mask": ["seg", 0]}},
        "out": {"class_type": "PreviewImage", "inputs": {"images": ["to_img", 0]}},
    }
    return wf, "out"


def auto_mask(config: Any, work: Path, backend: Any, item_id: str, *, should_stop: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """用 ComfyUI 的 Manga Person Mask 節點算人物遮罩（要裝 ComfyUI-Manga-Screentone 與 onnxruntime）。"""
    meta = load(work, item_id)
    with open(folder(work, item_id) / "source.png", "rb") as handle:
        name = backend.upload(handle.read(), f"single_{item_id}.png")
    wf, out_id = person_mask_graph(name)
    try:
        images = backend.run((wf, out_id), should_stop)
    except JobStopped:
        raise
    except art_gen.ImageFailure as exc:
        raise SingleError("自動遮罩失敗（ComfyUI 要有 Manga Person Mask 節點與 onnxruntime）：%s" % exc) from exc
    if not images:
        raise SingleError("ComfyUI 沒有回傳遮罩")
    result = save_mask(config, work, item_id, "mask", images[0])
    result["mask_source"] = "auto"
    meta = load(work, item_id)
    meta["mask_source"] = "auto"
    _save(config, work, meta)
    return load(work, item_id)


def build(config: Any, work: Path, item_id: str, data: dict[str, Any]) -> dict[str, Any]:
    meta = load(work, item_id)
    d = folder(work, item_id)
    with Image.open(d / "source.png") as opened:
        img = opened.convert("RGB")
    fit_req = str(data.get("fit_mode") or "auto")
    fit_mode = fit_req if fit_req in ("fit", "cover") else ("fit" if img.width < img.height else "cover")

    # 成人向（NSFW）單圖動態模式：走 t2vn_cg，支援直式完整顯示、臉部偵測、律動、局部彈性、臉紅、液體噴射與局部放大框（免 cv2）
    if bool(data.get("adult_fx")) and bool(getattr(config, "adult_mode", False)):
        from t2vn_cg import auto_scene, cg_core

        face_box = auto_scene.detect_face(img)
        cams = auto_scene._cameras(*img.size, face_box=face_box)
        cg_mood = str(data.get("mood") or "neutral")
        if cg_mood not in cg_core.MOOD_IDS:
            cg_mood = "neutral"
        cg_part = str(data.get("particle") or "none")
        if cg_part not in cg_core.PARTICLE_IDS:
            cg_part = "none"
        raw_anchors = data.get("fx_anchors") if isinstance(data.get("fx_anchors"), dict) else {}
        fx_anchors: dict[str, list[float]] = {}
        for ak in ("blush", "splash", "loupe"):
            pt = raw_anchors.get(ak)
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                try:
                    fx_anchors[ak] = [round(max(0.0, min(1.0, float(pt[0]))), 3), round(max(0.0, min(1.0, float(pt[1]))), 3)]
                except (TypeError, ValueError):
                    pass
        manifest: dict[str, Any] = {
            "format_version": 1,
            "id": item_id,
            "title": meta.get("title") or item_id,
            "base": "source.png",
            "track": "adult",
            "adult_mode": True,
            "cameras": cams,
            "defaults": {
                "fit_mode": fit_mode,
                "mood": cg_mood,
                "particle": cg_part,
                "breathe": True,
                "breath_rate": 1.15,
                "blink": (d / "face_eyes.png").is_file(),
                "rhythm": max(0, min(4, int(data.get("rhythm") or 1))),
                "rhythm_angle": 90,
                "rhythm_amp": 0.016,
                "jiggle": 0.75,
                "nsfw_loop": str(data.get("nsfw_loop") or ""),
                "loop_timeline": data.get("loop_timeline") or (meta.get("options") or {}).get("loop_timeline") or [],
                "loop_title": str(data.get("loop_title") or (meta.get("options") or {}).get("loop_title") or ""),
                "fx_anchors": fx_anchors,
                "fx_scale": round(max(0.4, min(2.2, float(data.get("fx_scale") or 1.0))), 2),
                "face_box": [round(float(v), 4) for v in face_box] if face_box else None,
                "mode": "gallery",
            },
            "groups": [],
            "script": [],
        }
        if (d / MOTION_NAME).is_file():
            manifest["motion_mask"] = MOTION_NAME
        if (d / JIGGLE_NAME).is_file():
            manifest["jiggle_mask"] = JIGGLE_NAME
        face_map = {}
        if (d / "face_eyes.png").is_file():
            face_map["eyes"] = "face_eyes.png"
        if (d / "face_mouth.png").is_file():
            face_map["mouth"] = "face_mouth.png"
        if face_map:
            manifest["face"] = face_map
        html = cg_core.build_cg_html(manifest, d)
        art_gen._write_bytes(config, d / HTML_NAME, html.encode("utf-8"))
        meta["options"] = {
            **{k: (meta.get("options") or {}).get(k) for k in ("loop_timeline", "loop_title") if (meta.get("options") or {}).get(k)},
            **{k: data.get(k) for k in ("preset", "mood", "wind", "mask_grow", "wallpaper_engine", "use_mask", "fit_mode", "adult_fx", "rhythm", "particle", "nsfw_loop", "fx_anchors", "fx_scale")},
        }
        _save(config, work, meta)
        return {
            "has_mask": (d / MASK_NAME).is_file(),
            "has_motion": (d / MOTION_NAME).is_file(),
            "has_jiggle": (d / JIGGLE_NAME).is_file(),
            "adult_fx": True,
            "fit_mode": fit_mode,
            "face_detected": bool(face_box),
            "wallpaper_engine": None,
            "note": "",
        }

    try:
        import cv2  # noqa: F401  (scene_core 的人物分離要用)
    except ImportError as exc:
        raise SingleError("缺少 opencv：請在 VN 的環境執行 `pip install opencv-python-headless`（Windows：venv\\Scripts\\pip install opencv-python-headless），再重開 VN") from exc
    c = scene_lab.core()
    preset = scene_lab._pick(data.get("preset"), c.PRESET_IDS, "預設", "clear")
    mood = str(data.get("mood") or "")
    if mood and mood not in c.MOOD_IDS:
        raise SingleError("氣氛不合法：%r" % mood)
    defaults: dict[str, Any] = {"preset": preset, "fit_mode": fit_mode}
    if mood:
        defaults["mood"] = mood
    wind = data.get("wind")
    if wind is not None and str(wind) != "":
        if not 0 <= int(wind) <= 5:
            raise SingleError("風力要在 0–5 之間")
        defaults["wind"] = int(wind)
    use_mask = bool(data.get("use_mask", True))
    mask = scene_lab._gray(d / MASK_NAME, img.size) if use_mask else None
    plate, char = c.whole_layers(img, mask, grow=int(data.get("mask_grow", 8)))
    motion = scene_lab._gray(d / MOTION_NAME, img.size) if char is not None else None
    layers = {k: (d / f"face_{k}.png") if (d / f"face_{k}.png").is_file() else None for k in FACE_PARTS} if char is not None else {}
    html = c.build_html(plate, character=char, name=item_id, title=meta.get("title") or item_id, defaults=defaults, whole=True, motion=motion,
                        eyes=layers.get("eyes"), mouth=layers.get("mouth"))
    art_gen._write_bytes(config, d / HTML_NAME, html.encode("utf-8"))
    note = ""
    if char is None and any((d / f"face_{k}.png").is_file() for k in FACE_PARTS):
        note = "眼、口圖層要搭配人物遮罩才會動（人物才有眨眼、說話）；請先做人物遮罩"
    if mask is not None and char is None:
        note = "遮罩佔畫面太多（超過 95%），多半是分割失敗，已忽略遮罩，只做視差與粒子"
    result = {"has_mask": char is not None, "has_motion": motion is not None, "fit_mode": fit_mode, "adult_fx": False, "wallpaper_engine": None, "note": note}
    if data.get("wallpaper_engine"):
        for name in ("index.html", "project.json", "preview.jpg"):
            config.assert_writable(d / WE_DIR / name)
        c.export_wallpaper_engine(html, d / WE_DIR, title=meta.get("title") or item_id, preview=img, defaults=defaults)
        result["wallpaper_engine"] = str(d / WE_DIR)
    meta["options"] = {k: data.get(k) for k in ("preset", "mood", "wind", "mask_grow", "wallpaper_engine", "use_mask", "fit_mode", "adult_fx")}
    _save(config, work, meta)
    return result


def options() -> dict[str, Any]:
    return scene_lab.options()


_DUR_RE = re.compile(r"_(\d+(?:\.\d+)?)s(?:_|\.)")


def _load_chain_history(d: Path) -> list[dict[str, Any]]:
    path = d / ANIM_PACK_DIR / CHAIN_HISTORY_NAME
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _record_chain_history(config: Any, d: Path, entry: dict[str, Any]) -> None:
    pack_dir = d / ANIM_PACK_DIR
    hist = _load_chain_history(d)
    hist.append(entry)
    art_gen._write_json(config, pack_dir / CHAIN_HISTORY_NAME, hist[-100:])


_ENERGY_ARCS = ("auto", "escalate", "settle", "keep")
_PACE_UP = {"slow": "medium", "medium": "fast", "fast": "fast"}
_PACE_DOWN = {"fast": "medium", "medium": "slow", "slow": "slow"}
_CAM_UP = {"locked": "subtle", "subtle": "handheld", "handheld": "handheld", "intense": "intense"}
_CAM_DOWN = {"intense": "subtle", "handheld": "subtle", "subtle": "locked", "locked": "locked"}
_TEMPO_UP = {"slow": "medium", "medium": "fast", "fast": "fast"}
_TEMPO_DOWN = {"fast": "medium", "medium": "slow", "slow": "slow"}


def _is_climax_script(ms: dict[str, Any]) -> bool:
    """判斷前一段影片是否屬於高潮／強節奏段落。"""
    pace = str(ms.get("pace") or ms.get("motion_pace") or "medium").strip().lower()
    cam = str(ms.get("camera_intensity") or "subtle").strip().lower()
    return pace == "fast" or cam in ("handheld", "intense")


def suggest_next_chain_params(
    prev_script: dict[str, Any],
    *,
    energy_arc: str = "auto",
) -> dict[str, Any]:
    """依前一段的 motion_script 推算下一段續接建議：
    - 氛圍／畫風／音色／BGM 風格與主體／鏡頭脈絡繼承
    - 台詞（voice_note）若有前句則清空，避免重覆念同一句
    - 節奏弧線（auto）：前段高潮 → 朝平緩收束；前段平緩 → 朝高潮推進
    """
    arc = str(energy_arc or "auto").strip().lower()
    if arc not in _ENERGY_ARCS:
        arc = "auto"

    prev_preset = str(prev_script.get("preset") or prev_script.get("motion_preset") or "gentle_idle").strip().lower()
    if prev_preset not in _MOTION_PRESETS:
        prev_preset = "gentle_idle"
    prev_pace = str(prev_script.get("pace") or prev_script.get("motion_pace") or "medium").strip().lower()
    if prev_pace not in _MOTION_PACES:
        prev_pace = "medium"
    prev_cam = str(prev_script.get("camera_intensity") or "subtle").strip().lower()
    if prev_cam not in _CAMERA_INTENSITIES:
        prev_cam = "subtle"
    prev_audio = str(prev_script.get("audio_mode") or "off").strip().lower()
    if prev_audio not in ("off", "ambient", "full"):
        prev_audio = "off"
    prev_bgm_style = str(prev_script.get("bgm_style") or "none").strip().lower()
    if prev_bgm_style not in _BGM_STYLES:
        prev_bgm_style = "none"
    prev_bgm_tempo = str(prev_script.get("bgm_tempo") or "medium").strip().lower()
    if prev_bgm_tempo not in _BGM_TEMPOS:
        prev_bgm_tempo = "medium"
    prev_voice_lang = str(prev_script.get("voice_lang") or "Chinese").strip() or "Chinese"
    prev_voice_note = str(prev_script.get("voice_note") or "").strip()

    was_climax = _is_climax_script({"pace": prev_pace, "camera_intensity": prev_cam})
    if arc == "auto":
        applied_arc = "settle" if was_climax else "escalate"
    else:
        applied_arc = arc

    if applied_arc == "settle":
        next_pace = _PACE_DOWN[prev_pace]
        next_cam = _CAM_DOWN[prev_cam]
        next_bgm_tempo = _TEMPO_DOWN[prev_bgm_tempo] if prev_bgm_style != "none" else prev_bgm_tempo
    elif applied_arc == "escalate":
        next_pace = _PACE_UP[prev_pace]
        next_cam = _CAM_UP[prev_cam]
        next_bgm_tempo = _TEMPO_UP[prev_bgm_tempo] if prev_bgm_style != "none" else prev_bgm_tempo
    else:
        next_pace = prev_pace
        next_cam = prev_cam
        next_bgm_tempo = prev_bgm_tempo

    return {
        "motion_preset": prev_preset,
        "motion_pace": next_pace,
        "camera_intensity": next_cam,
        "subject_action": str(prev_script.get("subject_action") or "").strip(),
        "camera_note": str(prev_script.get("camera_note") or "").strip(),
        "sound_note": str(prev_script.get("sound_note") or "").strip(),
        "audio_mode": prev_audio,
        "voice_lang": prev_voice_lang,
        "voice_style": str(prev_script.get("voice_style") or "").strip(),
        "voice_note": "",
        "bgm_style": prev_bgm_style,
        "bgm_tempo": next_bgm_tempo,
        "was_climax": was_climax,
        "energy_arc_applied": applied_arc,
        "previous_had_dialogue": bool(prev_voice_note),
        "previous_voice_note": prev_voice_note,
    }


def _find_clip_motion_script(d: Path, source_video: str) -> tuple[dict[str, Any] | None, str]:
    """從 chain_history.json（由新到舊）尋找來源影片的 motion_script；若無則退回 anim_manifest.json。"""
    target = str(source_video or "").strip()
    if target:
        for rec in reversed(_load_chain_history(d)):
            if not isinstance(rec, dict):
                continue
            ms = rec.get("motion_script")
            if not isinstance(ms, dict):
                continue
            if rec.get("segment_file") == target or rec.get("merged_file") == target:
                return ms, f"chain_history:{target}"
    manifest_path = d / ANIM_PACK_DIR / "anim_manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            ms = manifest.get("motion_script")
            if isinstance(ms, dict):
                return ms, "anim_manifest.json"
        except (OSError, ValueError):
            pass
    return None, ""


def get_chain_suggestion(
    work: Path,
    item_id: str,
    source_video: str,
    *,
    energy_arc: str = "auto",
) -> dict[str, Any]:
    """取得指定來源影片的下一段續接建議（不啟動算圖）。"""
    d = folder(work, item_id)
    src_mp4 = render_file_path(work, item_id, source_video)
    prev_ms, inherited_from = _find_clip_motion_script(d, src_mp4.name)
    if prev_ms is None:
        return {
            "source_video": src_mp4.name,
            "found": False,
            "inherited_from": "",
            "suggestion": None,
        }
    return {
        "source_video": src_mp4.name,
        "found": True,
        "inherited_from": inherited_from,
        "suggestion": suggest_next_chain_params(prev_ms, energy_arc=energy_arc),
    }


def _infer_duration_from_name(name: str) -> float | None:
    m = _DUR_RE.search(name)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _render_kind(name: str) -> str:
    low = name.lower()
    if low.startswith("minimax_merged_"):
        return "merged"
    if low.startswith("minimax_chain_"):
        return "chain"
    if low.startswith("minimax_"):
        return "minimax"
    return "render"


def list_renders(work: Path, item_id: str) -> list[dict[str, Any]]:
    """列出單圖動態場景已輸出的影片／動圖清單（新到舊）。"""
    d = folder(work, item_id)
    rdir = d / RENDER_DIR
    if not rdir.is_dir():
        return []
    dur_map: dict[str, float] = {}
    for rec in _load_chain_history(d):
        if not isinstance(rec, dict):
            continue
        seg = rec.get("segment_file")
        if isinstance(seg, str) and isinstance(rec.get("duration_sec"), (int, float)):
            dur_map[seg] = round(float(rec["duration_sec"]), 2)
        mrg = rec.get("merged_file")
        if isinstance(mrg, str) and isinstance(rec.get("merged_duration_sec"), (int, float)):
            dur_map[mrg] = round(float(rec["merged_duration_sec"]), 2)
    rows: list[dict[str, Any]] = []
    for p in rdir.iterdir():
        if not p.is_file():
            continue
        ext = p.suffix.lstrip(".").lower()
        if ext not in RENDER_FORMATS:
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        dur = dur_map.get(p.name)
        if dur is None:
            dur = _infer_duration_from_name(p.name)
        rows.append({
            "name": p.name,
            "format": ext,
            "kind": _render_kind(p.name),
            "duration_sec": dur,
            "can_chain": ext in VIDEO_CHAIN_FORMATS,
            "size_kb": max(1, round(st.st_size / 1024)),
            "mtime": round(st.st_mtime, 1),
        })
    rows.sort(key=lambda r: r["mtime"], reverse=True)
    return rows


def render_file_path(work: Path, item_id: str, name: str) -> Path:
    """安全取得 renders/ 下的影片或動圖檔路徑。"""
    clean = str(name or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        raise SingleError("不合法的影片檔名")
    ext = Path(clean).suffix.lstrip(".").lower()
    if ext not in RENDER_FORMATS:
        raise SingleError("不支援的影片格式：%r" % ext)
    p = folder(work, item_id) / RENDER_DIR / clean
    if not p.is_file():
        raise SingleError("找不到影片檔案：%s" % clean)
    return p


def _resolve_render_size(size_spec: str, source_size: tuple[int, int]) -> tuple[int, int]:
    spec = str(size_spec or "source").strip().lower()
    if not spec or spec == "source":
        w, h = source_size
    else:
        parts = spec.split("x")
        if len(parts) != 2:
            raise SingleError("解析度格式需為 WxH 或 source：%r" % size_spec)
        try:
            w, h = int(parts[0]), int(parts[1])
        except ValueError as exc:
            raise SingleError("解析度格式不正確：%r" % size_spec) from exc
    w = max(64, min(3840, w))
    h = max(64, min(2160, h))
    # libx264 / yuv420p 需要偶數寬高
    w = w - (w % 2)
    h = h - (h % 2)
    return w, h


def render_video(
    config: Any,
    work: Path,
    item_id: str,
    *,
    fmt: str = "mp4",
    seconds: float = 6.0,
    fps: int = 24,
    size: str = "source",
    crf: int = 18,
    software_gl: bool = False,
) -> dict[str, Any]:
    """用 Playwright 逐格渲染 scene.html 並經 ffmpeg 輸出 MP4／WebM／GIF／WebP（0 VRAM）。"""
    meta = load(work, item_id)
    d = folder(work, item_id)
    html_path = d / HTML_NAME
    if not html_path.is_file():
        raise SingleError("請先按「做成動態場景」產生 scene.html，再輸出影片或動圖")

    fmt_clean = str(fmt or "mp4").strip().lower()
    if fmt_clean not in RENDER_FORMATS:
        raise SingleError("不支援的格式：%r（支援：%s）" % (fmt, ", ".join(RENDER_FORMATS)))
    try:
        sec_val = float(seconds)
    except (TypeError, ValueError) as exc:
        raise SingleError("秒數必須是數字") from exc
    if not 1.0 <= sec_val <= 60.0:
        raise SingleError("秒數需在 1 到 60 秒之間")
    try:
        fps_val = int(fps)
    except (TypeError, ValueError) as exc:
        raise SingleError("FPS 必須是整數") from exc
    if not 10 <= fps_val <= 60:
        raise SingleError("FPS 需在 10 到 60 之間")
    try:
        crf_val = int(crf)
    except (TypeError, ValueError) as exc:
        raise SingleError("CRF 必須是整數") from exc
    if not 10 <= crf_val <= 35:
        raise SingleError("CRF 需在 10 到 35 之間")

    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as exc:
        raise SingleError(
            "缺少 playwright：請在工作台環境執行 `pip install playwright`（會自動使用本機 Chrome／Edge），再重試輸出"
        ) from exc
    if not shutil.which("ffmpeg"):
        raise SingleError(
            "找不到 ffmpeg：輸出影片／動圖需要安裝 ffmpeg 並加入系統 PATH（https://ffmpeg.org）"
        )

    src_size = tuple(meta.get("size") or (1280, 720))
    w, h = _resolve_render_size(size, (int(src_size[0]), int(src_size[1])))
    out_dir = d / RENDER_DIR
    out_base = out_dir / f"scene_{int(round(sec_val))}s_{fps_val}fps_{w}x{h}"
    target = out_base.with_suffix("." + fmt_clean)
    config.assert_writable(target)
    out_dir.mkdir(parents=True, exist_ok=True)

    from t2vn_scene import render as scene_render

    argv = [
        str(html_path),
        "--out", str(out_base),
        "--format", fmt_clean,
        "--seconds", f"{sec_val:g}",
        "--fps", str(fps_val),
        "--size", f"{w}x{h}",
        "--crf", str(crf_val),
    ]
    if software_gl:
        argv.append("--software-gl")
    try:
        outs = scene_render.main(argv)
    except SystemExit as exc:
        raise SingleError(str(exc) or "逐格渲染失敗") from exc
    except Exception as exc:  # noqa: BLE001
        raise SingleError(f"逐格渲染失敗：{exc}") from exc

    out_path = Path(outs[0]) if outs else target
    if not out_path.is_file():
        raise SingleError("渲染完成但找不到輸出檔：%s" % out_path.name)
    return {
        "file": out_path.name,
        "format": fmt_clean,
        "size_kb": max(1, round(out_path.stat().st_size / 1024)),
        "width": w,
        "height": h,
        "seconds": sec_val,
        "fps": fps_val,
    }


def _minimax_frame_count(duration_sec: float, fps: int = 24) -> int:
    """MiniMax H3 幀數網格（17k + 5），預設 24fps 下約 5.17 秒 = 124 幀。"""
    raw = max(22, round(duration_sec * fps))
    k = max(1, round((raw - 5) / 17))
    return 17 * k + 5


def _minimax_canvas_size(width: int, height: int, *, max_pixels: int = 440_000) -> str:
    """依原圖長寬比推薦 16GB VRAM 安全的 MiniMax H3 畫布（面積 ≤ ``max_pixels``、32 倍數）。"""
    w, h = minimax_workflow.compute_safe_canvas(width, height, max_pixels=max_pixels)
    return f"{w}x{h}"


_MINIMAX_DROP_TAGS = {
    "no_sound", "silent", "sound_effects", "loop", "video", "screencap", "animated",
    "newest", "absurdres", "highres", "score_7_up", "score_8_up", "score_9", "score_6_up",
}


def _clean_minimax_tags(raw_prompt: str) -> str:
    """過濾會與 MiniMax H3 衝突的 Danbooru 標籤（如 no_sound、loop、rating:*、screencap）。"""
    parts: list[str] = []
    for raw in raw_prompt.replace("\n", ",").split(","):
        tag = raw.strip()
        if not tag:
            continue
        low = tag.lower().replace(" ", "_")
        if low in _MINIMAX_DROP_TAGS or low.startswith(("rating:", "score_")):
            continue
        parts.append(tag)
    return ", ".join(parts)[:400]


def _fit_reference_png(data: bytes, target_size: tuple[int, int]) -> bytes:
    """把參考幀／AddGuide 圖等比例裁切並縮放至目標畫布 ``(w, h)``，避免首幀與中途參考幀長寬比不一致造成畫面跳動。"""
    from PIL import ImageOps

    tw, th = target_size
    with Image.open(io.BytesIO(data)) as opened:
        rgb = opened.convert("RGB")
        if rgb.size == (tw, th):
            return data
        fitted = ImageOps.fit(rgb, (tw, th), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        return _png(fitted)


def _fmt_ts(sec: float) -> str:
    sec = max(0.0, float(sec))
    mins = int(sec // 60)
    rem = sec - mins * 60
    return f"{mins:02d}:{rem:06.3f}"


def _composite_face_layer(base_rgb: Image.Image, layer_path: Path) -> Image.Image:
    """把眼／口透明差分圖層疊回原圖，輸出全圖 RGB 參考幀。"""
    with Image.open(layer_path) as ov:
        ov_rgba = ov.convert("RGBA")
        if ov_rgba.size != base_rgb.size:
            ov_rgba = ov_rgba.resize(base_rgb.size, Image.Resampling.LANCZOS)
        composed = Image.alpha_composite(base_rgb.convert("RGBA"), ov_rgba)
        return composed.convert("RGB")


_MOTION_PRESETS: dict[str, str] = {
    "gentle_idle": "gentle slow breathing motion while hair and clothes sway softly in the breeze",
    "forward_back": "rhythmic forward-and-back rocking motion along the depth axis, matching the body posture and weight shift",
    "vertical_bounce": "continuous vertical up-and-down rhythmic motion with natural momentum, soft torso recoil, and hair bounce",
    "side_sway": "smooth rhythmic side-to-side swaying motion shifting weight evenly between left and right",
    "lean_in": "deliberate leaning-in motion toward the viewer with subtle shoulder and head tilt",
    "lean_back": "gradual leaning-back arching motion with relaxed shoulders and subtle chest rise",
    "circular_roll": "fluid circular hip and torso rolling motion with natural fabric drag and breathing rhythm",
    "custom": "natural continuous motion following the scene composition and custom direction note",
}

_MOTION_PACES: dict[str, str] = {
    "slow": "slow, soft, and restrained",
    "medium": "steady and natural",
    "fast": "fast, energetic, and pronounced",
}

_CAMERA_INTENSITIES: dict[str, str] = {
    "locked": "the camera remains locked off on a tripod with zero shake",
    "subtle": "the camera holds mostly steady with very subtle breathing drift",
    "handheld": "the camera uses natural handheld micro-shake and slight responsive push-in following the motion",
    "intense": "the camera moves dynamically with pronounced handheld shake, rhythmic dolly push-and-pull, and energetic framing shifts",
}


_BGM_STYLES: dict[str, str] = {
    "none": "",
    "jazz": "instrumental jazz",
    "blues": "instrumental blues",
    "rock": "instrumental rock",
    "piano": "solo piano",
    "violin": "solo violin",
}

_BGM_TEMPOS: dict[str, str] = {
    "slow": "slow tempo",
    "medium": "moderate tempo",
    "fast": "fast tempo",
}


def _build_motion_script(
    *,
    motion_preset: str = "gentle_idle",
    motion_pace: str = "medium",
    camera_intensity: str = "subtle",
    motion_note: str = "",
    subject_action: str = "",
    camera_note: str = "",
    sound_note: str = "",
    voice_note: str = "",
    voice_lang: str = "Chinese",
    voice_style: str = "",
    bgm_style: str = "none",
    bgm_tempo: str = "medium",
    audio_mode: str = "off",
) -> dict[str, str]:
    preset = str(motion_preset or "gentle_idle").strip().lower()
    if preset not in _MOTION_PRESETS:
        preset = "gentle_idle"
    pace = str(motion_pace or "medium").strip().lower()
    if pace not in _MOTION_PACES:
        pace = "medium"
    cam = str(camera_intensity or "subtle").strip().lower()
    if cam not in _CAMERA_INTENSITIES:
        cam = "subtle"
    aud = str(audio_mode or "off").strip().lower()
    if aud not in ("off", "ambient", "full"):
        aud = "off"
    lang = str(voice_lang or "Chinese").strip()
    if lang not in ("Chinese", "Japanese", "English", "Korean"):
        lang = "Chinese"
    bgm = str(bgm_style or "none").strip().lower()
    if bgm not in _BGM_STYLES:
        bgm = "none"
    tempo = str(bgm_tempo or "medium").strip().lower()
    if tempo not in _BGM_TEMPOS:
        tempo = "medium"
    cam_note = str(camera_note or "").strip()
    legacy_note = str(motion_note or "").strip()
    if not cam_note and legacy_note:
        cam_note = legacy_note
    return {
        "preset": preset,
        "pace": pace,
        "camera_intensity": cam,
        "subject_action": str(subject_action or "").strip(),
        "camera_note": cam_note,
        "sound_note": str(sound_note or "").strip(),
        "voice_note": str(voice_note or "").strip(),
        "voice_lang": lang,
        "voice_style": str(voice_style or "").strip(),
        "bgm_style": bgm,
        "bgm_tempo": tempo,
        "note": cam_note,
        "audio_mode": aud,
    }


def export_anim_pack(
    config: Any,
    work: Path,
    item_id: str,
    *,
    duration_sec: float = 5.0,
    fps: int = 24,
    loop_back: bool = True,
    audio_mode: str = "off",
    motion_preset: str = "gentle_idle",
    motion_pace: str = "medium",
    camera_intensity: str = "subtle",
    motion_note: str = "",
    subject_action: str = "",
    camera_note: str = "",
    sound_note: str = "",
    voice_note: str = "",
    voice_lang: str = "Chinese",
    voice_style: str = "",
    bgm_style: str = "none",
    bgm_tempo: str = "medium",
) -> dict[str, Any]:
    """把單圖動態場景素材打包成 MiniMax H3 Ref2VA + Multiframe 參考幀包與 ZIP。"""
    meta = load(work, item_id)
    d = folder(work, item_id)
    src_path = d / "source.png"
    if not src_path.is_file():
        raise SingleError("找不到原圖 source.png")

    try:
        dur = max(2.0, min(15.0, float(duration_sec)))
    except (TypeError, ValueError) as exc:
        raise SingleError("秒數必須是數字") from exc
    try:
        fps_val = max(16, min(30, int(fps)))
    except (TypeError, ValueError) as exc:
        raise SingleError("FPS 必須是整數") from exc

    pack_dir = d / ANIM_PACK_DIR
    zip_path = d / f"{ANIM_PACK_DIR}.zip"
    config.assert_writable(pack_dir / "anim_manifest.json")
    config.assert_writable(zip_path)
    pack_dir.mkdir(parents=True, exist_ok=True)

    with Image.open(src_path) as opened:
        base_rgb = opened.convert("RGB")
        src_w, src_h = base_rgb.size

    ref_files: list[dict[str, Any]] = []
    p1 = pack_dir / "ref_01_base.png"
    art_gen._write_bytes(config, p1, _png(base_rgb))
    ref_files.append({"picture": "<Picture 1>", "file": p1.name, "role": "base_identity_and_start"})

    idx = 2
    eyes_path = d / "face_eyes.png"
    if eyes_path.is_file():
        p_eyes = pack_dir / f"ref_{idx:02d}_eyes_closed.png"
        art_gen._write_bytes(config, p_eyes, _png(_composite_face_layer(base_rgb, eyes_path)))
        ref_files.append({"picture": f"<Picture {idx}>", "file": p_eyes.name, "role": "eyes_closed"})
        idx += 1

    mouth_path = d / "face_mouth.png"
    if mouth_path.is_file():
        p_mouth = pack_dir / f"ref_{idx:02d}_mouth_open.png"
        art_gen._write_bytes(config, p_mouth, _png(_composite_face_layer(base_rgb, mouth_path)))
        ref_files.append({"picture": f"<Picture {idx}>", "file": p_mouth.name, "role": "mouth_open"})
        idx += 1

    total_frames = _minimax_frame_count(dur, fps_val)
    actual_dur = round((total_frames - 1) / fps_val, 3)

    guides: list[dict[str, Any]] = [{"file": "ref_01_base.png", "picture": "<Picture 1>", "frame_idx": 0, "time_sec": 0.0}]
    mid_refs = [r for r in ref_files if r["file"] != "ref_01_base.png"]
    if mid_refs:
        step_sec = actual_dur / (len(mid_refs) + 1)
        for i, ref in enumerate(mid_refs, 1):
            t_sec = round(step_sec * i, 3)
            guides.append({
                "file": ref["file"],
                "picture": ref["picture"],
                "frame_idx": max(1, min(total_frames - 2, round(t_sec * fps_val))),
                "time_sec": t_sec,
            })
    if loop_back:
        guides.append({"file": "ref_01_base.png", "picture": "<Picture 1>", "frame_idx": -1, "time_sec": actual_dur})

    # 組合符合官方 MiniMax H3 規範的 Prompt 草稿（英文敘事 + 正面音景 + <d> 原文台詞 + BGM）
    raw_prompt = str(meta.get("prompt") or "").strip()
    opts = meta.get("options") if isinstance(meta.get("options"), dict) else {}
    timeline = opts.get("loop_timeline") if isinstance(opts.get("loop_timeline"), list) else []
    motion_script = _build_motion_script(
        motion_preset=motion_preset,
        motion_pace=motion_pace,
        camera_intensity=camera_intensity,
        motion_note=motion_note,
        subject_action=subject_action,
        camera_note=camera_note,
        sound_note=sound_note,
        voice_note=voice_note,
        voice_lang=voice_lang,
        voice_style=voice_style,
        bgm_style=bgm_style,
        bgm_tempo=bgm_tempo,
        audio_mode=audio_mode,
    )
    motion_desc = _MOTION_PRESETS[motion_script["preset"]]
    pace_desc = _MOTION_PACES[motion_script["pace"]]
    cam_desc = _CAMERA_INTENSITIES[motion_script["camera_intensity"]]
    subject_action_clean = _clean_minimax_tags(motion_script["subject_action"]) if motion_script["subject_action"] else ""
    cam_note_clean = _clean_minimax_tags(motion_script["camera_note"]) if motion_script["camera_note"] else ""
    sound_note_clean = motion_script["sound_note"].strip()
    voice_text = motion_script["voice_note"].strip()
    voice_lang_val = motion_script["voice_lang"]
    voice_style_val = motion_script["voice_style"].strip()
    bgm_desc = _BGM_STYLES[motion_script["bgm_style"]]
    bgm_tempo_desc = _BGM_TEMPOS[motion_script["bgm_tempo"]]

    lines: list[str] = []
    shot1 = f"[Shot 1] At {_fmt_ts(0.0)}, starting from <Picture 1>, {cam_desc}."
    if motion_script["preset"] == "custom" and (subject_action_clean or cam_note_clean):
        if subject_action_clean:
            shot1 += f" Subject action ({pace_desc}): {subject_action_clean}."
        if cam_note_clean:
            shot1 += f" Camera and direction: {cam_note_clean}."
    else:
        shot1 += f" The character performs {pace_desc} {motion_desc}."
        if subject_action_clean:
            shot1 += f" Subject action: {subject_action_clean}."
        if cam_note_clean:
            shot1 += f" Camera and direction: {cam_note_clean}."
    if voice_text:
        delivery = voice_style_val or "in a soft natural voice"
        shot1 += f" (S1) says {delivery}: <d>[{voice_lang_val}] {voice_text}</d>"
    lines.append(shot1)
    shot_num = 2
    if mid_refs:
        for g in guides[1 : 1 + len(mid_refs)]:
            role = next((r["role"] for r in ref_files if r["file"] == g["file"]), "")
            desc = "the character blinks naturally with a soft expression" if role == "eyes_closed" else "the character speaks gently with natural lip movement"
            lines.append(f"[Shot {shot_num}] At {_fmt_ts(g['time_sec'])}, transitioning smoothly through {g['picture']}, {desc}.")
            shot_num += 1
    if timeline:
        seg_step = actual_dur / max(1, min(3, len(timeline)))
        for idx_t, seg in enumerate(timeline[:3], 1):
            if not isinstance(seg, dict):
                continue
            label = str(seg.get("label") or seg.get("name") or f"phase {idx_t}").strip()
            t_beat = round(min(actual_dur - 0.1, seg_step * (idx_t - 0.5)), 3)
            lines.append(f"[Shot {shot_num}] At {_fmt_ts(max(0.1, t_beat))}, maintaining <Picture 1> identity, progression beat ({label}).")
            shot_num += 1
    if loop_back:
        lines.append(f"At {_fmt_ts(actual_dur)}, the motion settles cleanly back toward <Picture 1> for a seamless loop.")
    if opts.get("nsfw_loop") or opts.get("rhythm") is not None:
        motion_script["source_loop"] = str(opts.get("nsfw_loop") or "")
        motion_script["source_rhythm"] = str(opts.get("rhythm") if opts.get("rhythm") is not None else "")
        motion_script["source_fx_scale"] = str(opts.get("fx_scale") if opts.get("fx_scale") is not None else "")
    if raw_prompt:
        clean_tags = _clean_minimax_tags(raw_prompt)
        if clean_tags:
            lines.append(f"visual_style_and_subject: {clean_tags}")
    use_audio_mode = motion_script["audio_mode"]
    if use_audio_mode in ("ambient", "full") or sound_note_clean or bgm_desc:
        if sound_note_clean:
            lines.append(f"overall_soundscape: {sound_note_clean}")
        elif use_audio_mode == "ambient":
            lines.append("overall_soundscape: quiet room tone with soft cloth rustle.")
        elif use_audio_mode == "full":
            lines.append("overall_soundscape: natural room tone, soft cloth rustle, subtle breathing.")
        if bgm_desc:
            lines.append(f"non_diegetic_music: {bgm_desc.capitalize()} music at {bgm_tempo_desc}.")
        else:
            lines.append("non_diegetic_music: N/A")
    prompt_text = "\n".join(lines) + "\n"

    prompt_path = pack_dir / "anim_prompt.txt"
    art_gen._write_bytes(config, prompt_path, prompt_text.encode("utf-8"))

    manifest = {
        "format_version": 1,
        "target_workflow": "MINIMAX-H3-REF2VA-MULTIFRAME",
        "item_id": item_id,
        "title": meta.get("title") or item_id,
        "source_size": [src_w, src_h],
        "recommended_size": _minimax_canvas_size(src_w, src_h),
        "fps": fps_val,
        "total_frames": total_frames,
        "duration_sec": actual_dur,
        "cfg": 1,
        "loop_back": bool(loop_back),
        "motion_script": motion_script,
        "ref_images": ref_files,
        "guides": guides,
        "prompt_file": prompt_path.name,
    }
    manifest_path = pack_dir / "anim_manifest.json"
    art_gen._write_json(config, manifest_path, manifest)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(pack_dir.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)

    return {
        "dir": str(pack_dir),
        "zip_size_kb": max(1, round(zip_path.stat().st_size / 1024)),
        "ref_count": len(ref_files),
        "guide_count": len(guides),
        "total_frames": total_frames,
        "recommended_size": manifest["recommended_size"],
        "prompt": prompt_text,
        "manifest": manifest,
    }


def anim_pack_zip_path(work: Path, item_id: str) -> Path:
    p = folder(work, item_id) / f"{ANIM_PACK_DIR}.zip"
    if not p.is_file():
        raise SingleError("尚未匯出參考幀包，請先按「匯出 MiniMax 參考幀包」")
    return p


class MinimaxBackend(Protocol):
    """MiniMax H3 Ref2VA ComfyUI 後端介面（正式走 VendorMinimaxBackend，測試注入假物件）。"""

    def object_info(self) -> dict[str, Any]: ...
    def upload(self, data: bytes, filename: str) -> str: ...
    def run_video(self, workflow: dict[str, Any], should_stop: Callable[[], bool]) -> list[tuple[str, bytes]]: ...


class VendorMinimaxBackend:
    """包裝 ``vendor.novel_studio.comfy``：查詢節點、上傳參考幀、送出 API workflow 並下載 MP4。"""

    def __init__(self, base_url: str, timeout: int = 3600) -> None:
        from vendor.novel_studio import comfy

        self.comfy = comfy
        self.base_url = base_url
        self.timeout = timeout

    def object_info(self) -> dict[str, Any]:
        try:
            return self.comfy.object_info(self.base_url)
        except self.comfy.ComfyError as exc:
            raise SingleError(f"無法連線 ComfyUI（{self.base_url}）：{exc}") from exc

    def upload(self, data: bytes, filename: str) -> str:
        import urllib.request
        import uuid

        boundary = uuid.uuid4().hex
        head = "".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
            for k, v in (("subfolder", "t2vn_minimax"), ("overwrite", "true"))
        )
        head += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{filename}"\r\n'
            "Content-Type: image/png\r\n\r\n"
        )
        body = head.encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
        request = urllib.request.Request(
            self.base_url.rstrip("/") + "/upload/image",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=60) as reply:
                info = json.loads(reply.read().decode("utf-8"))
        except (OSError, ValueError) as exc:
            raise SingleError(f"上傳參考幀到 ComfyUI 失敗：{exc}") from exc
        return f"{info['subfolder']}/{info['name']}" if info.get("subfolder") else info["name"]

    def run_video(self, workflow: dict[str, Any], should_stop: Callable[[], bool]) -> list[tuple[str, bytes]]:
        import urllib.parse
        import uuid

        comfy, base = self.comfy, self.base_url
        try:
            reply = comfy._req(
                base,
                "/prompt",
                {
                    "prompt": workflow,
                    "client_id": uuid.uuid4().hex,
                    "extra_data": {"extra_pnginfo": {"workflow": {"nodes": [], "widget_idx_map": {}}}},
                },
                timeout=30,
            )
            if reply.get("node_errors"):
                raise comfy.ComfyError(comfy._explain_error(400, json.dumps(reply)))
            pid = reply.get("prompt_id")
            if not pid:
                raise comfy.ComfyError("ComfyUI 沒有回傳任務編號：" + json.dumps(reply, ensure_ascii=False)[:300])

            start = time.time()
            while True:
                if should_stop():
                    comfy.interrupt(base, pid)
                    raise JobStopped("stopped")
                entry = comfy.history(base, pid)
                if entry:
                    err = comfy.status_error(entry)
                    if err:
                        raise SingleError(f"ComfyUI 執行失敗：{err}")
                    if (entry.get("status") or {}).get("completed") or entry.get("outputs"):
                        break
                if time.time() - start > self.timeout:
                    comfy.interrupt(base, pid)
                    raise SingleError(f"MiniMax H3 算圖逾時（超過 {self.timeout // 60} 分鐘）")
                time.sleep(1.5)

            files = minimax_workflow.output_videos(entry.get("outputs"))
            if not files:
                raise SingleError("ComfyUI 已完成，但歷史紀錄中找不到輸出的影片檔")
            result: list[tuple[str, bytes]] = []
            for item in files:
                query = urllib.parse.urlencode({k: item[k] for k in ("filename", "subfolder", "type")})
                ext = Path(item["filename"]).suffix.lower() or ".mp4"
                data = comfy._req(base, "/view?" + query, timeout=300, raw=True)
                result.append((ext, data))
            return result
        except comfy.ComfyError as exc:
            raise SingleError(str(exc)) from exc


def _resolve_minimax_size(size_spec: str, recommended: str, source_size: tuple[int, int] | None = None) -> tuple[int, int]:
    text = str(size_spec or "auto").strip().lower()
    if text in ("", "auto", "recommended"):
        text = recommended
    elif text == "auto_hd" and source_size:
        text = _minimax_canvas_size(source_size[0], source_size[1], max_pixels=600_000)
    if "x" not in text:
        raise SingleError("解析度格式應為 auto、auto_hd 或 寬x高（例如 832x480）")
    try:
        w, h = (int(p.strip()) for p in text.split("x", 1))
    except ValueError as exc:
        raise SingleError("解析度格式錯誤：%r" % size_spec) from exc
    if not (256 <= w <= 2048 and 256 <= h <= 2048):
        raise SingleError("MiniMax H3 解析度需在 256 到 2048 之間")
    return minimax_workflow.snap_canvas(w, h)


def generate_minimax_video(
    config: Any,
    work: Path,
    item_id: str,
    *,
    duration_sec: float = 5.0,
    fps: int = 24,
    loop_back: bool = True,
    size: str = "auto",
    prompt: str = "",
    steps: int | None = None,
    turbo: bool = False,
    seed: int | None = None,
    ref_image_size: str = "match",
    tiled_vae: bool = True,
    audio_mode: str = "off",
    motion_preset: str = "gentle_idle",
    motion_pace: str = "medium",
    camera_intensity: str = "subtle",
    motion_note: str = "",
    subject_action: str = "",
    camera_note: str = "",
    sound_note: str = "",
    voice_note: str = "",
    voice_lang: str = "Chinese",
    voice_style: str = "",
    bgm_style: str = "none",
    bgm_tempo: str = "medium",
    models: dict[str, Any] | None = None,
    backend: MinimaxBackend | None = None,
    should_stop: Callable[[], bool] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """一鍵打包 MiniMax H3 參考幀、提交 ComfyUI Ref2VA + Multiframe API 並存回 MP4 到 renders/。"""
    stop_fn = should_stop or (lambda: False)
    use_audio_mode = str(audio_mode or "off").strip().lower()
    if use_audio_mode not in ("off", "ambient", "full"):
        use_audio_mode = "off"
    if on_progress:
        on_progress("打包參考幀與時間軸 Prompt")
    pack = export_anim_pack(
        config, work, item_id,
        duration_sec=duration_sec,
        fps=fps,
        loop_back=loop_back,
        audio_mode=use_audio_mode,
        motion_preset=motion_preset,
        motion_pace=motion_pace,
        camera_intensity=camera_intensity,
        motion_note=motion_note,
        subject_action=subject_action,
        camera_note=camera_note,
        sound_note=sound_note,
        voice_note=voice_note,
        voice_lang=voice_lang,
        voice_style=voice_style,
        bgm_style=bgm_style,
        bgm_tempo=bgm_tempo,
    )
    manifest = pack["manifest"]
    pack_dir = Path(pack["dir"])
    use_prompt = str(prompt or "").strip() or str(pack["prompt"] or "").strip()
    src_sz = manifest.get("source_size")
    src_tuple = (int(src_sz[0]), int(src_sz[1])) if isinstance(src_sz, list) and len(src_sz) >= 2 else None
    w, h = _resolve_minimax_size(size, manifest["recommended_size"], source_size=src_tuple)

    turbo_on = bool(turbo)
    if seed is None or seed == "" or int(seed) < 0:
        seed_val = random.randint(1, 2**31 - 1)
    else:
        try:
            seed_val = int(seed)
        except (TypeError, ValueError) as exc:
            raise SingleError("種子必須是整數") from exc

    runner = backend or VendorMinimaxBackend(config.comfyui_base_url)

    if on_progress:
        on_progress("檢查 ComfyUI MiniMax H3 節點與模型")
    try:
        resolved_models = minimax_workflow.resolve_models(runner.object_info(), models, turbo=turbo_on)
    except ValueError as exc:
        raise SingleError(str(exc)) from exc

    mode = str(resolved_models.get("mode") or "ref2va")
    if steps is None or steps == "":
        steps_val = (8 if mode == "fl2va" else 4) if turbo_on else 20
    else:
        try:
            steps_val = int(steps)
        except (TypeError, ValueError) as exc:
            raise SingleError("步數必須是整數") from exc
    if not 1 <= steps_val <= 100:
        raise SingleError("步數需在 1 到 100 之間")

    if on_progress:
        on_progress(f"對齊 {len(manifest['ref_images'])} 張參考幀至 {w}×{h} 並上傳至 ComfyUI（{mode} 模式）")
    uploaded: dict[str, str] = {}
    ref_names: list[str] = []
    for ref in manifest["ref_images"]:
        fname = ref["file"]
        if fname not in uploaded:
            raw_data = (pack_dir / fname).read_bytes()
            fitted_data = _fit_reference_png(raw_data, (w, h))
            uploaded[fname] = runner.upload(fitted_data, f"{item_id}_{w}x{h}_{fname}")
        ref_names.append(uploaded[fname])

    guides_mapped: list[dict[str, Any]] = []
    for g in manifest["guides"]:
        fname = g["file"]
        if fname not in uploaded:
            raw_data = (pack_dir / fname).read_bytes()
            fitted_data = _fit_reference_png(raw_data, (w, h))
            uploaded[fname] = runner.upload(fitted_data, f"{item_id}_{w}x{h}_{fname}")
        guides_mapped.append({"image": uploaded[fname], "frame_idx": int(g["frame_idx"])})

    try:
        wf = minimax_workflow.build_ref2va_workflow(
            prompt=use_prompt,
            ref_images=ref_names,
            guides=guides_mapped,
            width=w,
            height=h,
            total_frames=int(manifest["total_frames"]),
            fps=int(manifest["fps"]),
            seed=seed_val,
            steps=steps_val,
            ref_image_size=str(ref_image_size or "match"),
            models=resolved_models,
            turbo=turbo_on,
            tiled_vae=bool(tiled_vae),
            audio_mode=use_audio_mode,
            filename_prefix=f"video/t2vn_{item_id}_minimax",
        )
    except ValueError as exc:
        raise SingleError(str(exc)) from exc

    art_gen._write_json(config, pack_dir / "minimax_last_api.json", wf)

    if on_progress:
        on_progress(f"ComfyUI 算圖中（{w}×{h} · {manifest['total_frames']} 幀 · {steps_val} 步）")
    outputs = runner.run_video(wf, stop_fn)
    if not outputs:
        raise SingleError("ComfyUI 沒有回傳影片資料")

    ext, video_bytes = outputs[0]
    if ext not in (".mp4", ".webm", ".gif", ".webp"):
        ext = ".mp4"
    out_dir = folder(work, item_id) / RENDER_DIR
    sec_tag = int(round(float(manifest["duration_sec"])))
    tag = "turbo" if turbo_on else f"{steps_val}st"
    out_name = f"minimax_{sec_tag}s_{w}x{h}_{tag}_{seed_val % 100000:05d}{ext}"
    out_path = out_dir / out_name
    art_gen._write_bytes(config, out_path, video_bytes)

    _record_chain_history(config, folder(work, item_id), {
        "timestamp": int(time.time()),
        "action": "generate",
        "segment_file": out_path.name,
        "merged_file": "",
        "size": f"{w}x{h}",
        "fps": int(manifest["fps"]),
        "duration_sec": float(manifest["duration_sec"]),
        "seed": seed_val,
        "steps": steps_val,
        "turbo": turbo_on,
        "motion_script": dict(manifest.get("motion_script") or {}),
    })

    return {
        "file": out_path.name,
        "format": ext.lstrip("."),
        "size_kb": max(1, round(out_path.stat().st_size / 1024)),
        "width": w,
        "height": h,
        "total_frames": int(manifest["total_frames"]),
        "fps": int(manifest["fps"]),
        "duration_sec": float(manifest["duration_sec"]),
        "seed": seed_val,
        "steps": steps_val,
        "turbo": turbo_on,
        "models": resolved_models,
        "ref_count": len(ref_names),
        "guide_count": len(guides_mapped),
        "prompt": use_prompt,
    }


def _safe_stem(name: str) -> str:
    stem = Path(name).stem.lower()
    cleaned = re.sub(r"[^a-z0-9_]+", "_", stem).strip("_")
    return (cleaned or "clip")[:40]


def _build_chain_prompt(
    meta: dict[str, Any],
    motion_script: dict[str, str],
    actual_dur: float,
    *,
    anchor_original: bool,
    loop_back: bool,
    mode: str,
) -> str:
    motion_desc = _MOTION_PRESETS[motion_script["preset"]]
    pace_desc = _MOTION_PACES[motion_script["pace"]]
    cam_desc = _CAMERA_INTENSITIES[motion_script["camera_intensity"]]
    subject_action_clean = _clean_minimax_tags(motion_script["subject_action"]) if motion_script["subject_action"] else ""
    cam_note_clean = _clean_minimax_tags(motion_script["camera_note"]) if motion_script["camera_note"] else ""
    sound_note_clean = motion_script["sound_note"].strip()
    voice_text = motion_script["voice_note"].strip()
    voice_lang_val = motion_script["voice_lang"]
    voice_style_val = motion_script["voice_style"].strip()
    bgm_desc = _BGM_STYLES[motion_script["bgm_style"]]
    bgm_tempo_desc = _BGM_TEMPOS[motion_script["bgm_tempo"]]

    lines: list[str] = []
    shot1 = f"[Shot 1] At {_fmt_ts(0.0)}, continuing seamlessly from <Picture 1>, {cam_desc}."
    if anchor_original and mode == "ref2va":
        shot1 += " Maintain the exact character identity, face, and outfit of <Picture 2>."
    if motion_script["preset"] == "custom" and (subject_action_clean or cam_note_clean):
        if subject_action_clean:
            shot1 += f" Subject action ({pace_desc}): {subject_action_clean}."
        if cam_note_clean:
            shot1 += f" Camera and direction: {cam_note_clean}."
    else:
        shot1 += f" The character performs {pace_desc} {motion_desc}."
        if subject_action_clean:
            shot1 += f" Subject action: {subject_action_clean}."
        if cam_note_clean:
            shot1 += f" Camera and direction: {cam_note_clean}."
    if voice_text:
        delivery = voice_style_val or "in a soft natural voice"
        shot1 += f" (S1) says {delivery}: <d>[{voice_lang_val}] {voice_text}</d>"
    lines.append(shot1)

    if loop_back:
        target_pic = "<Picture 2>" if (anchor_original and mode == "ref2va") else "<Picture 1>"
        lines.append(f"At {_fmt_ts(actual_dur)}, the motion settles cleanly back toward {target_pic} for a seamless loop.")

    raw_prompt = str(meta.get("prompt") or "").strip()
    if raw_prompt:
        clean_tags = _clean_minimax_tags(raw_prompt)
        if clean_tags:
            lines.append(f"visual_style_and_subject: {clean_tags}")

    use_audio_mode = motion_script["audio_mode"]
    if use_audio_mode in ("ambient", "full") or sound_note_clean or bgm_desc:
        if sound_note_clean:
            lines.append(f"overall_soundscape: {sound_note_clean}")
        elif use_audio_mode == "ambient":
            lines.append("overall_soundscape: quiet room tone with soft cloth rustle.")
        elif use_audio_mode == "full":
            lines.append("overall_soundscape: natural room tone, soft cloth rustle, subtle breathing.")
        if bgm_desc:
            lines.append(f"non_diegetic_music: {bgm_desc.capitalize()} music at {bgm_tempo_desc}.")
        else:
            lines.append("non_diegetic_music: N/A")
    return "\n".join(lines) + "\n"


def chain_minimax_video(
    config: Any,
    work: Path,
    item_id: str,
    source_video: str,
    *,
    duration_sec: float = 5.0,
    fps: int = 24,
    size: str = "auto",
    prompt: str = "",
    steps: int | None = None,
    turbo: bool = True,
    seed: int | None = None,
    ref_image_size: str = "match",
    tiled_vae: bool = True,
    audio_mode: str = "off",
    motion_preset: str = "gentle_idle",
    motion_pace: str = "medium",
    camera_intensity: str = "subtle",
    motion_note: str = "",
    subject_action: str = "",
    camera_note: str = "",
    sound_note: str = "",
    voice_note: str = "",
    voice_lang: str = "Chinese",
    voice_style: str = "",
    bgm_style: str = "none",
    bgm_tempo: str = "medium",
    anchor_original: bool = True,
    loop_back: bool = False,
    auto_concat: bool = True,
    transition: str = "cut",
    crossfade_sec: float = 0.3,
    inherit_previous: bool = False,
    energy_arc: str = "auto",
    models: dict[str, Any] | None = None,
    backend: MinimaxBackend | None = None,
    should_stop: Callable[[], bool] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """從既有影片擷取尾幀作為首幀，續接生成下一段 MiniMax H3 影片，並可自動合併成完整長片。"""
    stop_fn = should_stop or (lambda: False)
    meta = load(work, item_id)
    d = folder(work, item_id)
    src_mp4 = render_file_path(work, item_id, source_video)
    if src_mp4.suffix.lstrip(".").lower() not in VIDEO_CHAIN_FORMATS:
        raise SingleError("尾幀續接僅支援 MP4／WebM 影片檔：%s" % src_mp4.name)

    try:
        dur = max(2.0, min(15.0, float(duration_sec)))
    except (TypeError, ValueError) as exc:
        raise SingleError("秒數必須是數字") from exc
    try:
        fps_val = max(16, min(30, int(fps)))
    except (TypeError, ValueError) as exc:
        raise SingleError("FPS 必須是整數") from exc

    trans = str(transition or "cut").strip().lower()
    if trans not in video_stitch.CONCAT_MODES:
        raise SingleError("轉場模式只支援 cut 或 crossfade：%r" % transition)
    try:
        fade_val = float(crossfade_sec)
    except (TypeError, ValueError) as exc:
        raise SingleError("轉場秒數必須是數字") from exc

    pack_dir = d / ANIM_PACK_DIR
    stem = _safe_stem(src_mp4.name)
    start_png = pack_dir / f"chain_start_{stem}.png"
    config.assert_writable(start_png)
    pack_dir.mkdir(parents=True, exist_ok=True)

    if on_progress:
        on_progress(f"擷取 {src_mp4.name} 尾幀作為續接起點")
    try:
        video_stitch.extract_last_frame(src_mp4, start_png)
    except video_stitch.VideoStitchError as exc:
        raise SingleError(str(exc)) from exc

    try:
        with Image.open(start_png) as opened:
            start_w, start_h = opened.size
    except Exception as exc:
        raise SingleError(f"讀取擷取尾幀失敗：{exc}") from exc

    size_text = str(size or "auto").strip().lower()
    if size_text in ("", "auto", "recommended"):
        w, h = minimax_workflow.snap_canvas(start_w, start_h)
    else:
        w, h = _resolve_minimax_size(size, _minimax_canvas_size(start_w, start_h), source_size=(start_w, start_h))

    total_frames = _minimax_frame_count(dur, fps_val)
    actual_dur = round((total_frames - 1) / fps_val, 3)

    turbo_on = bool(turbo)
    if seed is None or seed == "" or int(seed) < 0:
        seed_val = random.randint(1, 2**31 - 1)
    else:
        try:
            seed_val = int(seed)
        except (TypeError, ValueError) as exc:
            raise SingleError("種子必須是整數") from exc

    runner = backend or VendorMinimaxBackend(config.comfyui_base_url)

    if on_progress:
        on_progress("檢查 ComfyUI MiniMax H3 節點與模型")
    try:
        resolved_models = minimax_workflow.resolve_models(runner.object_info(), models, turbo=turbo_on)
    except ValueError as exc:
        raise SingleError(str(exc)) from exc

    mode = str(resolved_models.get("mode") or "ref2va")
    if steps is None or steps == "":
        steps_val = (8 if mode == "fl2va" else 4) if turbo_on else 20
    else:
        try:
            steps_val = int(steps)
        except (TypeError, ValueError) as exc:
            raise SingleError("步數必須是整數") from exc
    if not 1 <= steps_val <= 100:
        raise SingleError("步數需在 1 到 100 之間")

    inherited_from = ""
    arc_applied = "none"
    if inherit_previous:
        prev_ms, inherited_from = _find_clip_motion_script(d, src_mp4.name)
        if prev_ms is not None:
            sug = suggest_next_chain_params(prev_ms, energy_arc=energy_arc)
            arc_applied = sug["energy_arc_applied"]
            motion_preset = sug["motion_preset"]
            motion_pace = sug["motion_pace"]
            camera_intensity = sug["camera_intensity"]
            subject_action = str(subject_action or "").strip() or sug["subject_action"]
            camera_note = str(camera_note or "").strip() or sug["camera_note"]
            sound_note = str(sound_note or "").strip() or sug["sound_note"]
            audio_mode = sug["audio_mode"]
            voice_lang = str(voice_lang or "").strip() or sug["voice_lang"]
            voice_style = str(voice_style or "").strip() or sug["voice_style"]
            bgm_style = sug["bgm_style"]
            bgm_tempo = sug["bgm_tempo"]
            if on_progress:
                arc_lbl = {"escalate": "推進升溫", "settle": "收束平緩", "keep": "維持前段"}.get(arc_applied, arc_applied)
                on_progress(f"已繼承 {inherited_from} 設定（節奏弧線：{arc_lbl}）")

    motion_script = _build_motion_script(
        motion_preset=motion_preset,
        motion_pace=motion_pace,
        camera_intensity=camera_intensity,
        motion_note=motion_note,
        subject_action=subject_action,
        camera_note=camera_note,
        sound_note=sound_note,
        voice_note=voice_note,
        voice_lang=voice_lang,
        voice_style=voice_style,
        bgm_style=bgm_style,
        bgm_tempo=bgm_tempo,
        audio_mode=audio_mode,
    )
    use_prompt = str(prompt or "").strip() or _build_chain_prompt(
        meta,
        motion_script,
        actual_dur,
        anchor_original=bool(anchor_original),
        loop_back=bool(loop_back),
        mode=mode,
    ).strip()

    if on_progress:
        on_progress(f"上傳續接尾幀（{w}×{h} · {mode} 模式）")
    start_fitted = _fit_reference_png(start_png.read_bytes(), (w, h))
    start_uploaded = runner.upload(start_fitted, f"{item_id}_{w}x{h}_{start_png.name}")

    orig_uploaded = ""
    src_img_path = d / "source.png"
    if (anchor_original or loop_back) and src_img_path.is_file():
        orig_fitted = _fit_reference_png(src_img_path.read_bytes(), (w, h))
        orig_uploaded = runner.upload(orig_fitted, f"{item_id}_{w}x{h}_source_anchor.png")

    ref_names = [start_uploaded]
    if anchor_original and orig_uploaded:
        ref_names.append(orig_uploaded)

    guides_mapped: list[dict[str, Any]] = [{"image": start_uploaded, "frame_idx": 0}]
    if loop_back:
        guides_mapped.append({"image": orig_uploaded or start_uploaded, "frame_idx": -1})

    try:
        wf = minimax_workflow.build_ref2va_workflow(
            prompt=use_prompt,
            ref_images=ref_names,
            guides=guides_mapped,
            width=w,
            height=h,
            total_frames=total_frames,
            fps=fps_val,
            seed=seed_val,
            steps=steps_val,
            ref_image_size=str(ref_image_size or "match"),
            models=resolved_models,
            turbo=turbo_on,
            tiled_vae=bool(tiled_vae),
            audio_mode=motion_script["audio_mode"],
            filename_prefix=f"video/t2vn_{item_id}_chain",
        )
    except ValueError as exc:
        raise SingleError(str(exc)) from exc

    art_gen._write_json(config, pack_dir / "minimax_chain_last_api.json", wf)

    if on_progress:
        on_progress(f"ComfyUI 續接算圖中（{w}×{h} · {total_frames} 幀 · {steps_val} 步）")
    outputs = runner.run_video(wf, stop_fn)
    if not outputs:
        raise SingleError("ComfyUI 沒有回傳續接影片資料")

    ext, video_bytes = outputs[0]
    if ext not in (".mp4", ".webm"):
        ext = ".mp4"
    out_dir = d / RENDER_DIR
    sec_tag = int(round(actual_dur))
    seg_name = f"minimax_chain_{sec_tag}s_{w}x{h}_{seed_val % 100000:05d}{ext}"
    seg_path = out_dir / seg_name
    art_gen._write_bytes(config, seg_path, video_bytes)

    merged_name = ""
    merged_dur: float | None = None
    concat_info: dict[str, Any] | None = None
    if auto_concat:
        if on_progress:
            on_progress(f"自動合併影片（{trans}）")
        src_dur_est = _infer_duration_from_name(src_mp4.name) or 5.0
        est_total = max(1, int(round(src_dur_est + actual_dur - (fade_val if trans == "crossfade" else 0.0))))
        ts = int(time.time())
        merged_name = f"minimax_merged_{est_total}s_{w}x{h}_{ts}.mp4"
        merged_path = out_dir / merged_name
        config.assert_writable(merged_path)
        try:
            concat_info = video_stitch.concat_videos(
                [src_mp4, seg_path],
                merged_path,
                mode=trans,
                crossfade_sec=fade_val,
                target_size=(w, h),
                fps=fps_val,
            )
        except video_stitch.VideoStitchError as exc:
            raise SingleError(f"續接片段已產出（{seg_name}），但自動合併失敗：{exc}") from exc
        merged_dur = concat_info.get("duration_sec") or round(src_dur_est + actual_dur, 2)

    history_entry = {
        "timestamp": int(time.time()),
        "action": "chain",
        "source_video": src_mp4.name,
        "start_frame": start_png.name,
        "segment_file": seg_name,
        "merged_file": merged_name,
        "anchor_original": bool(anchor_original),
        "loop_back": bool(loop_back),
        "auto_concat": bool(auto_concat),
        "transition": trans,
        "crossfade_sec": fade_val if trans == "crossfade" else 0.0,
        "size": f"{w}x{h}",
        "fps": fps_val,
        "duration_sec": actual_dur,
        "merged_duration_sec": merged_dur,
        "seed": seed_val,
        "steps": steps_val,
        "turbo": turbo_on,
        "inherited_from": inherited_from,
        "energy_arc_applied": arc_applied,
        "motion_script": dict(motion_script),
    }
    _record_chain_history(config, d, history_entry)

    final_path = (out_dir / merged_name) if merged_name else seg_path
    return {
        "file": final_path.name,
        "segment_file": seg_name,
        "merged_file": merged_name,
        "source_video": src_mp4.name,
        "start_frame": start_png.name,
        "format": final_path.suffix.lstrip("."),
        "size_kb": max(1, round(final_path.stat().st_size / 1024)),
        "width": w,
        "height": h,
        "total_frames": total_frames,
        "fps": fps_val,
        "duration_sec": actual_dur,
        "merged_duration_sec": merged_dur,
        "seed": seed_val,
        "steps": steps_val,
        "turbo": turbo_on,
        "anchor_original": bool(anchor_original),
        "loop_back": bool(loop_back),
        "inherited_from": inherited_from,
        "energy_arc_applied": arc_applied,
        "motion_script": dict(motion_script),
        "auto_concat": bool(auto_concat),
        "transition": trans,
        "models": resolved_models,
        "ref_count": len(ref_names),
        "guide_count": len(guides_mapped),
        "prompt": use_prompt,
        "concat_info": concat_info,
    }


def concat_renders(
    config: Any,
    work: Path,
    item_id: str,
    files: list[str],
    *,
    transition: str = "cut",
    crossfade_sec: float = 0.3,
    fps: int = 24,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """手動選擇 renders/ 內多段 MP4／WebM 合併為單一完整 MP4。"""
    load(work, item_id)
    d = folder(work, item_id)
    if not isinstance(files, list) or len(files) < 2:
        raise SingleError("請至少勾選 2 段影片才能合併")

    clip_paths: list[Path] = []
    for name in files:
        p = render_file_path(work, item_id, str(name))
        if p.suffix.lstrip(".").lower() not in VIDEO_CHAIN_FORMATS:
            raise SingleError("僅支援合併 MP4／WebM 影片：%s" % p.name)
        clip_paths.append(p)

    trans = str(transition or "cut").strip().lower()
    if trans not in video_stitch.CONCAT_MODES:
        raise SingleError("轉場模式只支援 cut 或 crossfade：%r" % transition)
    try:
        fade_val = float(crossfade_sec)
    except (TypeError, ValueError) as exc:
        raise SingleError("轉場秒數必須是數字") from exc
    try:
        fps_val = max(16, min(60, int(fps)))
    except (TypeError, ValueError) as exc:
        raise SingleError("FPS 必須是整數") from exc

    est_total = sum((_infer_duration_from_name(p.name) or 5.0) for p in clip_paths)
    if trans == "crossfade":
        est_total = max(1.0, est_total - fade_val * (len(clip_paths) - 1))
    ts = int(time.time())
    out_dir = d / RENDER_DIR
    out_name = f"minimax_merged_{int(round(est_total))}s_{len(clip_paths)}clips_{ts}.mp4"
    out_path = out_dir / out_name
    config.assert_writable(out_path)

    if on_progress:
        on_progress(f"合併 {len(clip_paths)} 段影片（{trans}）")
    try:
        info = video_stitch.concat_videos(
            clip_paths,
            out_path,
            mode=trans,
            crossfade_sec=fade_val,
            target_size=None,
            fps=fps_val,
        )
    except video_stitch.VideoStitchError as exc:
        raise SingleError(str(exc)) from exc

    _record_chain_history(config, d, {
        "timestamp": ts,
        "action": "concat",
        "sources": [p.name for p in clip_paths],
        "merged_file": out_path.name,
        "transition": trans,
        "crossfade_sec": fade_val if trans == "crossfade" else 0.0,
        "size": f"{info.get('width', 0)}x{info.get('height', 0)}",
        "fps": fps_val,
        "merged_duration_sec": info.get("duration_sec") or round(est_total, 2),
    })

    return {
        "file": out_path.name,
        "format": "mp4",
        "sources": [p.name for p in clip_paths],
        "clip_count": len(clip_paths),
        "transition": trans,
        "crossfade_sec": info.get("crossfade_sec", 0.0),
        "width": info.get("width", 0),
        "height": info.get("height", 0),
        "fps": fps_val,
        "duration_sec": info.get("duration_sec") or round(est_total, 2),
        "size_kb": info.get("size_kb", 1),
    }
