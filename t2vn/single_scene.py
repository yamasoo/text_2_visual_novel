"""單張圖出動圖：一張圖（人物＋場景）→ 視差、粒子、光線，單檔 HTML，可另存 Wallpaper Engine 專案。

不依附任何作品，存在 ``works/_lab/single/<id>/``：``source.png``、選用的 ``mask.png``（白＝人物）、``motion.png``（白＝頭髮、衣服）。
遮罩有三種來源：不用（只做視差與粒子）、自動（ComfyUI 的 Manga Person Mask 節點）、手動（上傳或在畫面上塗）。
"""

from __future__ import annotations

import io
import json
import random
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageChops, ImageFilter

from . import art_gen, scene_lab, visual_lab
from .errors import JobStopped, T2vnError

SINGLE_DIR = "single"
META_NAME = "single.json"
MASK_NAME = "mask.png"
MOTION_NAME = "motion.png"
JIGGLE_NAME = "jiggle.png"
HTML_NAME = "scene.html"
WE_DIR = "wallpaper_engine"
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


def create(config: Any, work: Path, name: str, image: bytes, *, prompt: str = "") -> dict[str, Any]:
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
    meta = {"id": item_id, "title": name or item_id, "size": [rgb.width, rgb.height], "created": int(time.time()),
            "mask_source": "none", "prompt": (prompt or "").strip() or extracted_prompt, "options": {}}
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
