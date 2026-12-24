"""視覺實驗室「短篇小說匯入」（路線 B → 一鍵匯入路線 A）：

支援匯入 Chat Studio 匯出的 ``.json``、``.md`` 或純文字短篇小說：
1. 純程式清洗正文（自動分離對話標頭、角色初始設定、分支選項與 PIXIV/Danbooru 參考標籤）。
2. 建立「簡易人物卡」（固定核心外觀 ``core_tags`` 與可替換服裝 ``default_outfit`` 分離）＋多幕分鏡劇本（多人場自動用 ``faceless male`` / ``background people`` 凸顯主角）。
3. 批次呼叫 ComfyUI 產出每幕底圖，任一幕皆可一鍵送進「圖文差分 AVG」精修遮罩與表情特寫。
4. 封裝成「多幕連播互動電子小說單檔 HTML」（一般向／成人向嚴格分檔）。
5. 一鍵匯入路線 A：於 ``works/<book_id>/`` 建立獨立 VN 作品資料（不觸碰唯讀的 ``book_library``）。
"""
from __future__ import annotations

import io
import json
import random
import re
import time
import wave
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw

from . import art_gen, avg_lab, cutin_lib, lab_styles, minimax_workflow, part_detect, sherpa_tts, single_scene, video_stitch, voice_gen, voice_workflow
from .errors import JobStopped, T2vnError

SHORT_DIR = "short"
META_NAME = "short.json"
PROSE_NAME = "prose.md"
HTML_NAME = "story.html"
HTML_R18_NAME = "story_r18.html"
VIDEOS_DIR = "videos"
VIDEO_FORMATS = ("mp4", "webm")
MAX_SCENES = 8
MAX_CAST = 6
_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_FILE_RE = re.compile(r"^[a-z][a-z0-9_]*/scene_[a-z][a-z0-9_]*\.png$")
_JSON_FENCE = re.compile(r"^```(?:json)?|```$", re.M)
_CHOICE_CUT = re.compile(
    r"(?:\n-{3,}\s*\n)?\*\*下一步的走向[：:]\*\*.*$|"
    r"(?:\n-{3,}\s*\n)?###\s*第二步[：:]選擇.*$|"
    r"\*\*請告訴我你的選擇.*$",
    re.S,
)
_MD_TURN = re.compile(r"^##\s+(你|模型)\b[^\n]*$", re.M)


class ShortError(T2vnError):
    """短篇小說匯入的錯誤（直接顯示給使用者）。"""


def _cg() -> tuple[Any, Any]:
    try:
        from t2vn_cg import auto_scene, cg_core
    except ImportError as exc:  # pragma: no cover
        raise ShortError("找不到 t2vn_cg 套件") from exc
    return auto_scene, cg_core


def short_dir(work: Path, short_id: str) -> Path:
    if not _ID_RE.match(short_id or ""):
        raise ShortError("短篇 ID 不合法：%r" % short_id)
    return work / SHORT_DIR / short_id


def short_file(work: Path, rel: str) -> Path:
    if not _FILE_RE.match(rel or "") or not (work / SHORT_DIR / rel).is_file():
        raise ShortError("image not found")
    return work / SHORT_DIR / rel


def load(work: Path, short_id: str) -> dict[str, Any]:
    p = short_dir(work, short_id) / META_NAME
    if not p.is_file():
        raise ShortError("找不到這個短篇：%s" % short_id)
    return json.loads(p.read_text(encoding="utf-8"))


def _save(config: Any, work: Path, meta: dict[str, Any]) -> None:
    art_gen._write_json(config, short_dir(work, meta["id"]) / META_NAME, meta)


def _unique_id(work: Path, title: str) -> str:
    _, cg = _cg()
    base = cg.safe_id(title, "short")[:32]
    root = work / SHORT_DIR
    cand, i = base, 2
    while (root / cand).exists():
        cand = f"{base}_{i}"
        i += 1
    return cand


# ───────────────────────── 1. CS JSON / MD / 純文字清洗 ─────────────────────────

def _extract_tags_from_turn(text: str) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for pat in (
        r"\*\*Tags\s*\(Danbooru Style\)[：:]\*\*\s*\n?([^\n]+(?:\n[^\n#*]+)*)",
        r"\*\*Cover Image Tag Prediction[^*]*\*\*\s*\n?([^\n]+(?:\n[^\n#*]+)*)",
    ):
        for m in re.finditer(pat, text, re.I):
            block = m.group(1).replace("\n", ",")
            for raw in block.split(","):
                t = re.sub(r"^\d+\.\s*", "", raw).strip().strip("`*")
                if t and len(t) <= 60 and t.lower() not in seen:
                    seen.add(t.lower())
                    tags.append(t)
    return tags[:80]


def _classify_assistant_turns(turns: list[str]) -> dict[str, Any]:
    setup_parts: list[str] = []
    prose_segments: list[str] = []
    ref_tags: list[str] = []
    for raw in turns:
        t = (raw or "").replace("\r\n", "\n").strip()
        if not t:
            continue
        if "【PIXIV" in t or "Danbooru Style" in t or "Cover Image Tag Prediction" in t:
            ref_tags.extend(_extract_tags_from_turn(t))
            continue
        cleaned = _CHOICE_CUT.sub("", t).strip()
        cleaned = re.sub(r"\n-{3,}\s*$", "", cleaned).strip()
        if not cleaned:
            continue
        if "第一步：人物與背景設定" in cleaned or "人物與背景設定" in cleaned[:160]:
            setup_parts.append(cleaned)
        else:
            prose_segments.append(cleaned)
    # 去重參考標籤
    dedup_tags: list[str] = []
    seen: set[str] = set()
    for tg in ref_tags:
        kl = tg.lower()
        if kl not in seen:
            seen.add(kl)
            dedup_tags.append(tg)
    return {
        "setup_text": "\n\n".join(setup_parts).strip(),
        "prose_segments": prose_segments,
        "prose": "\n\n---\n\n".join(prose_segments).strip(),
        "reference_tags": dedup_tags[:80],
    }


def parse_source(raw_text: str, filename: str = "") -> dict[str, Any]:
    """自動識別 Chat Studio JSON、Chat Studio Markdown 或純文字正文，抽出乾淨正文、角色設定與參考標籤。"""
    text = (raw_text or "").replace("\r\n", "\n").strip()
    if not text:
        raise ShortError("請貼上或上傳短篇小說內容")

    # 1) Chat Studio JSON
    if text.startswith("{") and '"messages"' in text:
        try:
            obj = json.loads(text)
            if isinstance(obj, dict) and isinstance(obj.get("messages"), list):
                title = str(obj.get("title") or Path(filename).stem or "short_story").strip()
                turns = [str(m.get("content") or "") for m in obj["messages"] if isinstance(m, dict) and m.get("role") == "assistant"]
                parsed = _classify_assistant_turns(turns)
                if not parsed["prose_segments"] and parsed["setup_text"]:
                    parsed["prose_segments"] = [parsed["setup_text"]]
                    parsed["prose"] = parsed["setup_text"]
                return {"source_format": "cs_json", "title": title, **parsed}
        except ValueError:
            pass

    # 2) Chat Studio Markdown（## 你 / ## 模型）
    if _MD_TURN.search(text):
        title_m = re.match(r"^#\s+(.+)$", text, re.M)
        title = title_m.group(1).strip() if title_m else (Path(filename).stem or "short_story")
        matches = list(_MD_TURN.finditer(text))
        turns: list[str] = []
        for idx, m in enumerate(matches):
            role = m.group(1)
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            if role == "模型":
                turns.append(text[start:end].strip())
        parsed = _classify_assistant_turns(turns)
        return {"source_format": "cs_md", "title": title, **parsed}

    # 3) 純文字正文
    title_m = re.match(r"^#\s+([^\n]+)", text)
    title = title_m.group(1).strip() if title_m else (Path(filename).stem or "short_story")
    body = text[title_m.end():].strip() if title_m else text
    raw_segs = [s.strip() for s in re.split(r"\n\s*-{3,}\s*\n", body) if s.strip()]
    if len(raw_segs) == 1:
        paras = [p.strip() for p in re.split(r"\n{2,}", body) if p.strip()]
        # 合併成約 400–600 字一段，方便規則分幕
        segs: list[str] = []
        buf: list[str] = []
        acc = 0
        for p in paras:
            buf.append(p)
            acc += len(p)
            if acc >= 450:
                segs.append("\n\n".join(buf))
                buf, acc = [], 0
        if buf:
            segs.append("\n\n".join(buf))
        raw_segs = segs or [body]
    return {
        "source_format": "plain",
        "title": title,
        "setup_text": "",
        "prose_segments": raw_segs,
        "prose": "\n\n---\n\n".join(raw_segs),
        "reference_tags": [],
    }


def overview(work: Path, *, adult_mode: bool = False) -> dict[str, Any]:
    root = work / SHORT_DIR
    items = []
    for folder in sorted(root.iterdir()) if root.is_dir() else []:
        p = folder / META_NAME
        if not p.is_file():
            continue
        try:
            meta = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if not adult_mode and meta.get("track") == "adult":
            continue
        plan = meta.get("plan") or {}
        scenes = plan.get("scenes") or []
        ready = sum(1 for sc in scenes if (folder / f"scene_{sc['id']}.png").is_file())
        items.append({
            "id": meta["id"],
            "title": meta.get("title") or meta["id"],
            "source_format": meta.get("source_format"),
            "track": meta.get("track") or "drama",
            "chars": len(meta.get("prose") or ""),
            "segments": len(meta.get("prose_segments") or []),
            "planned": bool(plan),
            "scenes": len(scenes),
            "images_ready": ready,
            "html": bool((meta.get("built") or {}).get("html")),
            "r18": bool((meta.get("built") or {}).get("r18")),
            "promoted_book": meta.get("promoted_book") or "",
        })
    return {"items": items, "adult_mode": adult_mode}


def create(config: Any, work: Path, *, title: str = "", raw_text: str = "", filename: str = "") -> dict[str, Any]:
    parsed = parse_source(raw_text, filename)
    use_title = (title or "").strip() or parsed["title"] or "short_story"
    short_id = _unique_id(work, use_title)
    auto, _ = _cg()
    tag_blob = ", ".join(parsed["reference_tags"])
    info = auto.classify(tag_blob, parsed["prose"][:800], allow_adult=bool(getattr(config, "adult_mode", False)))
    folder = short_dir(work, short_id)
    folder.mkdir(parents=True, exist_ok=True)
    art_gen._write_bytes(config, folder / PROSE_NAME, (parsed["prose"] + "\n").encode("utf-8"))
    meta: dict[str, Any] = {
        "id": short_id,
        "title": use_title,
        "created": int(time.time()),
        "source_format": parsed["source_format"],
        "track": info.get("track") or "drama",
        "genre": info.get("genre") or "drama",
        "setup_text": parsed["setup_text"],
        "prose_segments": parsed["prose_segments"],
        "prose": parsed["prose"],
        "reference_tags": parsed["reference_tags"],
        "plan": None,
        "built": None,
        "promoted_book": "",
    }
    _save(config, work, meta)
    return meta


# ───────────────────────── 2. 簡易人物卡＋多幕分鏡計畫 ─────────────────────────

_EXPLICIT_NUDE_RE = re.compile(r"\b(nude|naked|completely nude|penetration|vaginal|anal|sex|gangbang|group sex|creampie|fellatio|paizuri)\b", re.I)
_PARTIAL_UNDRESS_RE = re.compile(r"\b(disheveled|pulled down|undressing|torn clothes|breasts out|skirt lift|panties aside|shirtless|pants down)\b", re.I)
_VIEWER_GAZE_RE = re.compile(r"\blooking[ _]at[ _]viewer\b", re.I)
_OTHER_GAZE_RE = re.compile(r"\b(looking at another|eye contact|facing each other|looking back|looking up|looking down|eyes closed|pov)\b", re.I)
_COUNT_TAG_RE = re.compile(r"\b(\d+\+?girls?|\d+\+?boys?|multiple[ _]girls|multiple[ _]boys|solo|couple)\b", re.I)
_FEMALE_HINT_RE = re.compile(r"\b(1girl|girl|woman|female|breasts|mature female|milf|lady|wife|she|her)\b", re.I)
_MALE_HINT_RE = re.compile(r"\b(1boy|boy|man|male|muscular male|beard|handsome man|guy|husband|he|him)\b", re.I)


def detect_prompt_engine(config: Any) -> str:
    """依 config.yaml 的 comfyui.default_profile 與 profiles 自動判斷出圖引擎格式（anima 或 moss）。"""
    profiles = getattr(config, "comfy_profiles", None) or {}
    default_name = getattr(config, "comfy_default_profile", "") or ""
    entry = profiles.get(default_name) if default_name else (next(iter(profiles.values()), None) if profiles else None)
    if isinstance(entry, dict):
        pf = str(entry.get("prompt_format") or "").strip().lower()
        if pf in ("anima", "moss"):
            return pf
        kind = str(entry.get("kind") or "").strip().lower()
        if kind in ("anima", "moss"):
            return kind
    return "anima"


def _strip_viewer_gaze(tags: list[str]) -> list[str]:
    return [t for t in tags if not _VIEWER_GAZE_RE.search(t)]


def _strip_count_tags(text: str) -> str:
    """移除容易造成性別人數衝突的重複計數標籤（1girl/2girls/1boy/solo），由外層統一精算。"""
    toks = [t.strip() for t in str(text or "").split(",") if t.strip()]
    kept = [t for t in toks if not _COUNT_TAG_RE.fullmatch(t)]
    return ", ".join(kept)


def _infer_gender(char: dict[str, Any]) -> str:
    g = str(char.get("gender") or "").strip().lower()
    if g in ("female", "f", "girl", "woman", "女"):
        return "female"
    if g in ("male", "m", "boy", "man", "男"):
        return "male"
    blob = f"{char.get('core_tags', '')} {char.get('default_outfit', '')} {char.get('role', '')}"
    has_f = bool(_FEMALE_HINT_RE.search(blob))
    has_m = bool(_MALE_HINT_RE.search(blob))
    if has_f and not has_m:
        return "female"
    if has_m and not has_f:
        return "male"
    return "other"


def _char_clothing_desc(c: dict[str, Any], cid: str, cstate: str, overrides: dict[str, str]) -> str:
    if cid in overrides and str(overrides[cid]).strip():
        return str(overrides[cid]).strip()
    if cstate == "nude":
        return "nude, completely nude"
    if cstate == "half_nude":
        return "undressing, half-nude, disheveled clothes, bare skin"
    if cstate == "disheveled":
        outfit = str(c.get("default_outfit") or "").strip()
        return f"{outfit}, disheveled clothes" if outfit else "disheveled clothes"
    return str(c.get("default_outfit") or "").strip()


def _count_tags_for(chars: list[str], cast_map: dict[str, dict[str, Any]], crowd_tags: str) -> str:
    """依出場角色性別精算唯一人數標籤，避免 1男1女 被模型畫成 2女 或 2男。"""
    girls = sum(1 for cid in chars if cid in cast_map and _infer_gender(cast_map[cid]) == "female")
    boys = sum(1 for cid in chars if cid in cast_map and _infer_gender(cast_map[cid]) == "male")
    out: list[str] = []
    if girls == 1:
        out.append("1girl")
    elif girls > 1:
        out.append(f"{girls}girls")
    crowd_low = (crowd_tags or "").lower()
    if "multiple boys" in crowd_low or "multiple_boys" in crowd_low:
        out.append("multiple boys")
    elif boys == 1:
        out.append("1boy")
    elif boys > 1:
        out.append(f"{boys}boys")
    if girls >= 1 and boys >= 1:
        out.append("heterosexual")
    return ", ".join(out)


def compose_scene_prompt(
    scene: dict[str, Any],
    cast_map: dict[str, dict[str, Any]],
    ref_tags: list[str] | None = None,
    *,
    engine: str = "anima",
    locations_map: dict[str, dict[str, Any]] | None = None,
    style_id: str = "",
    custom_style: str = "",
) -> str:
    """強制由程式拼裝每幕出圖提示詞，依出圖引擎（anima / moss）輸出最適格式：
    1. 精算男女出場人數標籤，剝離重複衝突的 1girl/1boy，杜絕性別錯亂。
    2. 嚴格遵守服裝階段（clothed / disheveled / half_nude / nude），男女同步脫卸不塞回 default_outfit。
    3. 多人互動場（>=2 人且非 POV）移除 looking_at_viewer 並補上互視標籤。
    4. engine == 'moss' 時輸出 MOSS-Image 原生 Layout JSON，把每個角色獨立綁定到左右站位框；
       engine == 'anima' 時輸出 Danbooru 標籤＋自然語言構圖句。
    """
    scene_tags = str(scene.get("scene_tags") or "").strip()
    nat_lang = str(scene.get("natural_language") or "").strip()
    cstate = str(scene.get("clothing_state") or "").strip().lower()
    if not cstate:
        if _EXPLICIT_NUDE_RE.search(scene_tags) or _EXPLICIT_NUDE_RE.search(nat_lang):
            cstate = "nude"
        elif _PARTIAL_UNDRESS_RE.search(scene_tags) or _PARTIAL_UNDRESS_RE.search(nat_lang):
            cstate = "half_nude"
        else:
            cstate = "clothed"

    chars = list((scene.get("characters") or [])[:3])
    crowd_tags = str(scene.get("crowd_tags") or "").strip()
    is_multi = len(chars) >= 2 or bool(crowd_tags)
    wants_pov = bool(re.search(r"\b(pov|first[- ]person)\b", scene_tags, re.I))
    overrides = scene.get("outfit_overrides") or {}
    loc = (locations_map or {}).get(str(scene.get("location_id") or "")) or {}

    if (engine or "anima").lower() == "moss":
        # MOSS-Image 原生 Layout JSON：把男女角色拆成獨立 items 綁定站位與外觀，大幅避免性別混淆
        pos_slots = ["center"] if len(chars) <= 1 else (["left", "right"] if len(chars) == 2 else ["left", "center", "right"])
        items: list[dict[str, Any]] = []
        for idx_c, cid in enumerate(chars):
            c = cast_map.get(cid)
            if not c:
                continue
            gender = _infer_gender(c)
            g_word = "woman" if gender == "female" else ("man" if gender == "male" else "character")
            core = _strip_count_tags(str(c.get("core_tags") or ""))
            cloth = _char_clothing_desc(c, cid, cstate, overrides)
            gaze_note = "looking at the other character, facing partner, not looking at camera" if (is_multi and not wants_pov) else ""
            desc = ", ".join(p for p in (g_word, core, cloth, gaze_note) if p)
            items.append({
                "label": f"{c.get('name') or cid} ({g_word})",
                "position": pos_slots[min(idx_c, len(pos_slots) - 1)],
                "description": desc,
            })
        if crowd_tags:
            items.append({"label": "background crowd", "position": "background", "description": crowd_tags})
        loc_desc = str(loc.get("description") or loc.get("tags") or "").strip()
        st_pref = lab_styles.style_prefix(style_id, custom_style, engine="moss")
        summary_parts = [
            st_pref or "Anime visual novel CG illustration, cinematic lighting, high detail.",
            nat_lang or _strip_count_tags(scene_tags),
            f"Setting: {loc_desc}." if loc_desc else "",
        ]
        layout = {
            "summary": " ".join(p for p in summary_parts if p).strip(),
            "items": items,
        }
        return json.dumps(layout, ensure_ascii=False)

    # Anima 格式：品質前綴 + 畫風預設 + 精算人數 + 場景地點 + 動作構圖標籤 + 各角色外貌與當下服裝 + 群眾 + 自然語言構圖句
    parts: list[str] = ["newest, masterpiece, best quality"]
    st_pref = lab_styles.style_prefix(style_id, custom_style, engine="anima")
    if st_pref:
        parts.append(st_pref)
    count_str = _count_tags_for(chars, cast_map, crowd_tags)
    if count_str:
        parts.append(count_str)
    if loc.get("tags"):
        parts.append(str(loc["tags"]).strip())
    clean_scene_tags = _strip_count_tags(scene_tags) if count_str else scene_tags
    if is_multi and not wants_pov:
        clean_scene_tags = ", ".join(_strip_viewer_gaze([t.strip() for t in clean_scene_tags.split(",") if t.strip()]))
    if clean_scene_tags:
        parts.append(clean_scene_tags)
    if is_multi and not wants_pov and not _OTHER_GAZE_RE.search(clean_scene_tags):
        parts.append("looking at another, eye contact, facing each other")

    for cid in chars:
        c = cast_map.get(cid)
        if not c:
            continue
        core = _strip_count_tags(str(c.get("core_tags") or "")) if count_str else str(c.get("core_tags") or "").strip()
        if core:
            parts.append(core)
        cloth = _char_clothing_desc(c, cid, cstate, overrides)
        if cloth:
            parts.append(cloth)

    if crowd_tags:
        parts.append(crowd_tags)
    if nat_lang:
        parts.append(nat_lang)
    if not clean_scene_tags and not nat_lang and ref_tags:
        clean_ref = _strip_viewer_gaze(ref_tags) if (is_multi and not wants_pov) else ref_tags
        parts.append(", ".join(clean_ref[:16]))
    return ", ".join(p.strip(", ") for p in parts if p and p.strip(", "))


def compose_scene_negative(scene: dict[str, Any]) -> str:
    """依服裝階段與互動視線動態補強負向提示詞（全裸場壓掉殘留衣物、互視場壓掉盯鏡頭）。"""
    neg = ["lowres", "bad anatomy", "bad hands", "text", "watermark", "error"]
    scene_tags = str(scene.get("scene_tags") or "")
    cstate = str(scene.get("clothing_state") or "").strip().lower()
    if cstate == "nude" or (not cstate and _EXPLICIT_NUDE_RE.search(scene_tags)):
        neg.append("clothed, fully clothed, dressed, suit, uniform, dress, shirt, pants, skirt, jacket")
    chars = list((scene.get("characters") or [])[:3])
    is_multi = len(chars) >= 2 or bool(scene.get("crowd_tags"))
    wants_pov = bool(re.search(r"\b(pov|first[- ]person)\b", scene_tags, re.I))
    if is_multi and not wants_pov:
        neg.append("looking at viewer, staring at viewer")
    return ", ".join(neg)


def _build_outline_messages(meta: dict[str, Any], *, rating: str = "all", scene_count: int = 5) -> list[dict[str, str]]:
    """第一階段：只抽人物總表（強制性別與外貌／服裝分離）、場景地點總表（去重）與各幕骨架，避免長文吃滿輸出預算。"""
    sys_msg = (
        "你是資深視覺小說（AVG）主企劃與美術導演。這是【第一階段：資產總表與幕次規劃】，只需輸出人物、場景地點與每幕骨架，完整台詞將在第二階段逐幕展開。\n"
        "只輸出一個合法 JSON 物件，不要任何解釋或 markdown 圍欄。文字使用繁體中文，生圖標籤使用英文。\n"
        "嚴格規則：\n"
        "1. cast（人物表）：每位角色必須明確標註 gender（'female' 或 'male'）。core_tags 只放「固定外貌與性別特徵」（如 long black hair, mature woman, large breasts 或 short brown hair, muscular man），"
        "嚴禁在 core_tags 裡放 1girl/1boy/2girls 或服裝；預設服裝請放在 default_outfit。\n"
        "2. locations（不重複場景表）：將全篇出現的地點去重（bg_01, bg_02...），寫出無人空景的英文環境描述（description）與 Danbooru 環境標籤（tags，不含人物）。同地點重複出現時直接共用同一個 location_id。\n"
        "3. scenes（幕次骨架）：依劇情轉折切出指定幕數，每幕必須標明 location_id、出場角色 characters（最多 2-3 名主角）、"
        "clothing_state（clothed / disheveled / half_nude / nude）與 outfit_overrides（男女進入親密／脫衣階段必須同步脫卸！）。"
        "多人圍觀時把群眾寫在 crowd_tags（如 'faceless male, multiple boys, background people'）。\n"
        "4. 氣氛濾鏡（mood）與粒子（particle）預設一律填 'neutral'（原圖無濾鏡）與 'none'（無粒子）以保持原圖通透清晰；"
        "除非該幕劇情明確提到溫泉／浴室熱氣（steam）、燭火／熄燈暗室（candle／indoor_night）、雨雪櫻花（rain／snow／sakura）或高潮愛心（hearts），才選用對應濾鏡或粒子。"
    )
    prose = meta.get("prose") or ""
    # 長文取頭中尾代表或全文（第一階段不需輸出逐句台詞，最多給 6500 字摘要即可精準切幕）
    prose_view = prose if len(prose) <= 6500 else (prose[:3200] + "\n\n...（中段續接）...\n\n" + prose[-3000:])
    user_payload = {
        "title": meta["title"],
        "scene_count": max(2, min(MAX_SCENES, int(scene_count))),
        "allow_adult_r18": rating == "r18",
        "characters_and_setting": (meta.get("setup_text") or "")[:1500],
        "reference_tags": _strip_viewer_gaze(meta.get("reference_tags") or [])[:32],
        "novel_text": prose_view,
        "output_format": {
            "aspect": "landscape",
            "cast": [{"id": "english_id", "name": "中文名", "role": "主角/配角", "gender": "female 或 male", "core_tags": "mature woman, long black hair, dark eyes, large breasts", "default_outfit": "office lady, tight silk dress"}],
            "locations": [{"id": "bg_01", "name": "地點與時段", "description": "Dimly lit late-night cocktail bar interior with neon reflections on glass counter", "tags": "bar counter, dimly lit bar, neon lights, bottles, night"}],
            "scenes": [{
                "id": "sc01",
                "title": "第一幕標題",
                "summary": "一句話劇情重點",
                "location_id": "bg_01",
                "clothing_state": "clothed / disheveled / half_nude / nude",
                "characters": ["english_id"],
                "outfit_overrides": {"english_id": "若服裝變化或脫衣才填（男女皆可填）"},
                "crowd_tags": "",
                "mood": "neutral",
                "particle": "none",
                "rating": "all 或 r18",
            }],
        },
    }
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)}]


def _build_scene_beat_messages(
    scene_stub: dict[str, Any],
    prose_chunk: str,
    cast_list: list[dict[str, Any]],
    location: dict[str, Any],
    *,
    rating: str = "all",
    prompt_engine: str = "anima",
    scene_idx: int = 1,
    total_scenes: int = 5,
) -> list[dict[str, str]]:
    """第二階段（逐幕分段呼叫）：把單幕原作正文展開成 8–16 個完整 AVG Beat 節拍＋雙軌生圖描述。"""
    sys_msg = (
        "你是資深視覺小說（AVG）分鏡導演與腳本改編。這是【第二階段：單幕精細分鏡】。\n"
        "請針對這「單獨一幕」的原作正文，忠實保留原作台詞與情節張力，拆成 8–14 個 AVG 對話框節拍（Beat），並寫出精準的單張主畫面描述。\n"
        "只輸出一個合法 JSON 物件，不要任何解釋或 markdown 圍欄。\n"
        "嚴格規則：\n"
        "1. script（對話與旁白節拍，8–14 句）：\n"
        "   - 完整保留原作中該段的所有關鍵台詞（type='dialogue'，標明說話者 speaker）。\n"
        "   - 將環境、動作、肢體與心理描寫改寫為適配對話框的精煉旁白（type='narration'，speaker='旁白'，每句 35–85 中文字），不要生硬縮水成 2-3 句摘要！\n"
        "   - 每個 Beat 依情節配置 camera（full / face / left / right）、rhythm（0-4，僅 r18 親密動作開）、"
        "fx（null 或 blush / emote / heartbeat / shake / flash / splash / zoompunch / speed / impact / impactframe / mblur / rblur / onomato / vignette / letterbox / focus / tilt）、"
        "cutin（可選小分鏡插入，非關鍵句填 null；一般向可用 blush_closeup / shock_eyes / kiss_closeup / shy_avert_eyes / hand_grip_sheets / toes_curl；"
        "成人向關鍵處可用 french_kiss / seductive_wink / endure_bite_lip / dazed_heart_eyes / climax_face / afterglow_face / facial_aftermath / nipple_tease / panties_aside / arousal / wet_arousal / insertion_closeup / xray_penetration / piston_motion / belly_bulge / ejaculation / xray_creampie / fluid_drip / xray_full）。\n"
        "2. natural_language（英文自然語言構圖句，極重要）：\n"
        "   - 用 2–3 句流暢英文清楚描述畫面景別（wide shot / medium shot / close-up）、左右站位與性別區分（例如 'On the left, the black-haired woman ... while on the right, the muscular man ...'）、具體動作、表情與光影。\n"
        "   - 若出場為一男一女，務必明確區分 woman 與 man 的位置與外貌，絕不混淆性別！\n"
        "3. scene_tags（英文 Danbooru 動作／視角／光影標籤）：\n"
        "   - 不要寫 1girl/1boy/2girls（系統會依人物表自動精算）；多人互動場務必寫 looking at another, eye contact, facing each other，嚴禁寫 looking at viewer。"
    )
    chars_info = [
        {"id": c["id"], "name": c["name"], "gender": _infer_gender(c), "core_tags": c.get("core_tags", ""), "default_outfit": c.get("default_outfit", "")}
        for c in cast_list if c["id"] in (scene_stub.get("characters") or [])
    ]
    user_payload = {
        "scene_progress": f"第 {scene_idx} / {total_scenes} 幕（{scene_stub.get('id')}：{scene_stub.get('title')}）",
        "prompt_engine": prompt_engine,
        "allow_adult_r18": rating == "r18",
        "location": location,
        "characters": chars_info,
        "clothing_state": scene_stub.get("clothing_state") or "clothed",
        "outfit_overrides": scene_stub.get("outfit_overrides") or {},
        "novel_excerpt": prose_chunk[:3200],
        "output_format": {
            "natural_language": "Medium two-shot in a dimly lit bar. On the left, the black-haired woman leans closer with a teasing smile, facing right toward the muscular man on the right who gazes back intently.",
            "scene_tags": "medium shot, leaning forward, teasing smile, looking at another, eye contact, facing each other, warm rim lighting",
            "script": [
                {"type": "narration", "speaker": "旁白", "text": "適配對話框的環境與情緒旁白（35-85字）。", "camera": "full", "rhythm": 0, "fx": None},
                {"type": "dialogue", "speaker": "角色名", "text": "「完整保留原作台詞。」", "camera": "face", "rhythm": 0, "fx": "blush"},
            ],
        },
    }
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)}]


# 保留舊函式名稱別名以相容既有呼叫
_build_plan_messages = _build_outline_messages


_SAFE_SETTING_TAG = re.compile(r"\b(bar|counter|pub|room|bedroom|indoor|outdoor|night|dim_lighting|cinematic_lighting|warm_lighting|sunset|street|office|school|cafe|window)\b", re.I)


def _rule_scene_cues(chunk: str, idx: int, total: int, is_r18: bool, ref_tags: list[str]) -> tuple[str, str, str]:
    """規則版依各幕正文關鍵字與進度組出差異化 (scene_tags, crowd_tags, clothing_state)，絕不把結尾 PIXIV 高潮標籤照抄到每一幕。"""
    env_tags = [t for t in _strip_viewer_gaze(ref_tags) if _SAFE_SETTING_TAG.search(t)][:4]
    tags: list[str] = list(env_tags) or (["indoor", "dim lighting", "cinematic lighting"] if is_r18 else ["indoor", "warm lighting"])
    crowd = ""
    ratio = idx / max(1, total)

    # 場景地點與氛圍線索
    if any(k in chunk for k in ("酒吧", "吧檯", "威士忌", "酒杯")):
        tags.append("bar counter, drinks, neon reflections")
    elif any(k in chunk for k in ("房間", "床", "公寓", "臥室")):
        tags.append("bedroom, bed")
    elif any(k in chunk for k in ("海邊", "碼頭", "清晨", "街頭")):
        tags.append("seaside, morning light")

    # 動作、視線與服裝進度（依當幕正文與幕次進度區分）
    if not is_r18:
        cstate = "clothed"
        stage_cues = [
            "wide shot, 2girls, 1boy, talking, looking at another, eye contact",
            "medium shot, leaning closer, blushing, looking at another, eye contact",
            "close-up, emotional expression, looking at another, soft focus",
            "wide shot, quiet atmosphere, warm sunlight",
        ]
        tags.append(stage_cues[(idx - 1) % len(stage_cues)])
        return ", ".join(dict.fromkeys(tags)), crowd, cstate

    # 成人向：明確區分開場試探 → 挑逗接觸 → 脫衣前戲 → 親密互動 → 多人高潮
    if any(k in chunk for k in ("同事", "三人", "四個男人", "三男", "集體", "包圍")):
        crowd = "faceless male, multiple boys, background people"
    if idx == 1 and not any(k in chunk for k in ("撕", "全裸", "貫穿", "抽插")):
        cstate = "clothed"
        tags.append("wide shot, 2girls, 1boy, bar conversation, flirting, looking at another, eye contact, clothed")
    elif any(k in chunk for k in ("翻白眼", "全方位開發", "後庭", "噴發", "崩潰", "高潮")) or ratio >= 0.8:
        cstate = "nude"
        tags.append("nude, completely nude, sweat, heavy blush, ecstatic expression, intense intimacy, dramatic lighting")
    elif any(k in chunk for k in ("貫穿", "抽插", "交換", "互吻", "舔舐", "小穴")) or ratio >= 0.55:
        cstate = "nude"
        tags.append("nude, embracing, kissing, sweat, heavy blush, looking at another, intimate")
    elif any(k in chunk for k in ("撕", "內褲", "揉捏", "腿上", "拉近", "啃咬")) or ratio >= 0.35:
        cstate = "half_nude"
        tags.append("half-nude, disheveled clothes, pulled down dress, blush, embracing, looking at another, eye contact")
    else:
        cstate = "disheveled"
        tags.append("medium shot, leaning forward, cleavage, flirting, blush, looking at another, eye contact")
    return ", ".join(dict.fromkeys(tags)), crowd, cstate


def _fallback_plan(meta: dict[str, Any], *, rating: str = "all", scene_count: int = 5) -> dict[str, Any]:
    """無 LLM 或失敗時的規則版分幕：依各幕正文差異化產生提示詞與服裝階段，確保每幕畫面不同。"""
    segs = meta.get("prose_segments") or [meta.get("prose") or ""]
    target_n = max(1, min(MAX_SCENES, int(scene_count), len(segs)))
    buckets: list[str] = []
    for i in range(target_n):
        lo = round(i * len(segs) / target_n)
        hi = round((i + 1) * len(segs) / target_n)
        buckets.append("\n\n".join(segs[lo:max(lo + 1, hi)]))

    is_r18 = rating == "r18"
    ref_tags = meta.get("reference_tags") or []
    scenes: list[dict[str, Any]] = []
    for idx, chunk in enumerate(buckets, 1):
        sid = f"sc{idx:02d}"
        paras = [p.strip() for p in re.split(r"\n+", chunk) if p.strip()]
        script: list[dict[str, Any]] = []
        for pi, para in enumerate(paras[:5]):
            m_dlg = re.match(r"^[「『]([^」』]+)[」』](.*)$", para)
            speaker = "角色" if m_dlg else "旁白"
            line = para[:110] + ("…" if len(para) > 110 else "")
            step: dict[str, Any] = {
                "speaker": speaker,
                "text": line,
                "camera": "face" if pi == 1 else "full",
                "mood": "neutral",
                "particle": "none",
                "rhythm": min(3, idx) if (is_r18 and idx >= 2 and pi >= 1) else 0,
            }
            if pi == 1 and is_r18:
                step["fx"] = {"type": "blush", "level": min(3, idx)}
            elif pi == len(paras[:5]) - 1 and is_r18 and idx == target_n:
                step["fx"] = ["climax", {"type": "splash", "angle": -1.2}]
            script.append(step)
        if not script:
            script = [{"speaker": "旁白", "text": f"第 {idx} 幕", "camera": "full"}]
        scene_tags, crowd_tags, cstate = _rule_scene_cues(chunk, idx, target_n, is_r18, ref_tags)
        sc: dict[str, Any] = {
            "id": sid,
            "title": f"第 {idx} 幕",
            "summary": (paras[0][:40] if paras else f"第 {idx} 幕"),
            "clothing_state": cstate,
            "characters": [],
            "outfit_overrides": {},
            "crowd_tags": crowd_tags,
            "scene_tags": scene_tags,
            "mood": "indoor_night" if is_r18 else "indoor_day",
            "particle": "bokeh" if is_r18 else "dust",
            "rating": "r18" if (is_r18 and idx >= 2) else "all",
            "script": script,
        }
        sc["prompt"] = compose_scene_prompt(sc, {}, None)
        scenes.append(sc)
    return {"source": "rules", "llm_error": "", "rating": rating, "aspect": "landscape", "cast": [], "scenes": scenes}


def validate_plan(raw: dict[str, Any], meta: dict[str, Any], *, rating: str = "all") -> dict[str, Any]:
    _, cg = _cg()
    valid_moods = set(cg.MOOD_IDS)
    valid_parts = set(cg.PARTICLE_IDS)
    cast_out: list[dict[str, Any]] = []
    cast_seen: set[str] = set()
    for c in (raw.get("cast") or [])[:MAX_CAST]:
        if not isinstance(c, dict):
            continue
        cid = cg.safe_id(str(c.get("id") or c.get("name") or "char"), "char")
        if cid in cast_seen:
            continue
        cast_seen.add(cid)
        cast_out.append({
            "id": cid,
            "name": str(c.get("name") or cid)[:24],
            "role": str(c.get("role") or "角色")[:16],
            "gender": _infer_gender(c),
            "core_tags": str(c.get("core_tags") or "").strip()[:300],
            "default_outfit": str(c.get("default_outfit") or "").strip()[:200],
        })
    cast_map = {c["id"]: c for c in cast_out}

    locs_out: list[dict[str, Any]] = []
    loc_seen: set[str] = set()
    for lidx, loc in enumerate((raw.get("locations") or [])[:12], 1):
        if not isinstance(loc, dict):
            continue
        lid = cg.safe_id(str(loc.get("id") or f"bg_{lidx:02d}"), "bg")
        if lid in loc_seen:
            continue
        loc_seen.add(lid)
        locs_out.append({
            "id": lid,
            "name": str(loc.get("name") or lid)[:36],
            "description": str(loc.get("description") or "").strip()[:300],
            "tags": str(loc.get("tags") or "").strip()[:240],
        })
    locs_map = {x["id"]: x for x in locs_out}
    prompt_engine = str(raw.get("prompt_engine") or "anima").strip().lower()
    if prompt_engine not in ("anima", "moss"):
        prompt_engine = "anima"

    scenes_out: list[dict[str, Any]] = []
    sc_seen: set[str] = set()
    for idx, sc in enumerate((raw.get("scenes") or [])[:MAX_SCENES], 1):
        if not isinstance(sc, dict):
            continue
        sid = cg.safe_id(str(sc.get("id") or f"sc{idx:02d}"), "sc")
        if sid in sc_seen:
            sid = f"sc{idx:02d}"
        sc_seen.add(sid)
        chars = [cg.safe_id(str(x), "char") for x in (sc.get("characters") or []) if cg.safe_id(str(x), "char") in cast_map][:3]
        overrides = {
            cg.safe_id(str(k), "char"): str(v).strip()[:200]
            for k, v in (sc.get("outfit_overrides") or {}).items()
            if cg.safe_id(str(k), "char") in cast_map and str(v or "").strip()
        } if isinstance(sc.get("outfit_overrides"), dict) else {}
        sc_rating = "r18" if (rating == "r18" and sc.get("rating") == "r18") else "all"
        mood = sc.get("mood") if sc.get("mood") in valid_moods else "neutral"
        particle = sc.get("particle") if sc.get("particle") in valid_parts else "none"
        script_out: list[dict[str, Any]] = []
        for st in (sc.get("script") or [])[:20]:
            if not isinstance(st, dict):
                continue
            txt = str(st.get("text") or "").strip()[:220]
            if not txt:
                continue
            step: dict[str, Any] = {
                "type": "dialogue" if str(st.get("type") or "").lower() == "dialogue" or (str(st.get("speaker") or "旁白") != "旁白") else "narration",
                "speaker": str(st.get("speaker") or "旁白")[:16],
                "text": txt,
                "camera": str(st.get("camera") or "full"),
                "mood": st.get("mood") if st.get("mood") in valid_moods else mood,
                "particle": st.get("particle") if st.get("particle") in valid_parts else particle,
            }
            if sc_rating == "r18" and st.get("rhythm") is not None:
                try:
                    step["rhythm"] = max(0, min(4, int(st["rhythm"])))
                except (TypeError, ValueError):
                    pass
            if st.get("fx"):
                step["fx"] = st["fx"]
            if st.get("cutin"):
                c_val = st["cutin"]
                if isinstance(c_val, str) and c_val.strip():
                    step["cutin"] = c_val.strip().lower()[:36]
                elif isinstance(c_val, dict) and c_val.get("id"):
                    step["cutin"] = {"id": str(c_val["id"]).strip().lower()[:36], "pos": str(c_val.get("pos") or "tr")}
            if isinstance(st.get("loupe"), dict):
                step["loupe"] = st["loupe"]
            script_out.append(step)
        if not script_out:
            script_out = [{"type": "narration", "speaker": "旁白", "text": str(sc.get("summary") or sc.get("title") or f"第 {idx} 幕"), "camera": "full"}]
        cstate = str(sc.get("clothing_state") or "").strip().lower()
        if cstate not in ("clothed", "disheveled", "half_nude", "nude"):
            cstate = ""
        loc_id = cg.safe_id(str(sc.get("location_id") or ""), "bg") if sc.get("location_id") else ""
        if loc_id not in locs_map:
            loc_id = locs_out[0]["id"] if locs_out else ""
        item: dict[str, Any] = {
            "id": sid,
            "title": str(sc.get("title") or f"第 {idx} 幕")[:30],
            "summary": str(sc.get("summary") or "")[:160],
            "location_id": loc_id,
            "clothing_state": cstate,
            "characters": chars,
            "outfit_overrides": overrides,
            "crowd_tags": str(sc.get("crowd_tags") or "").strip()[:160],
            "scene_tags": str(sc.get("scene_tags") or "").strip()[:360],
            "natural_language": str(sc.get("natural_language") or "").strip()[:500],
            "mood": mood,
            "particle": particle,
            "rating": sc_rating,
            "script": script_out,
        }
        if isinstance(sc.get("fx_anchors"), dict):
            item["fx_anchors"] = sc["fx_anchors"]
        if isinstance(sc.get("face_box"), list) and len(sc["face_box"]) >= 4:
            item["face_box"] = sc["face_box"]
        if isinstance(sc.get("detected_parts"), dict):
            item["detected_parts"] = sc["detected_parts"]
        if isinstance(sc.get("video"), dict):
            item["video"] = _normalize_video_config(sc["video"])
        style_preset = str(raw.get("style_preset") or "").strip()
        style_custom = str(raw.get("style_custom") or "").strip()
        item["prompt"] = str(sc.get("prompt") or "").strip() or compose_scene_prompt(
            item, cast_map, meta.get("reference_tags"),
            engine=prompt_engine, locations_map=locs_map,
            style_id=style_preset, custom_style=style_custom,
        )
        scenes_out.append(item)

    if not scenes_out:
        raise ShortError("分鏡結果沒有任何有效幕次")
    return {
        "source": "llm",
        "llm_error": "",
        "rating": rating,
        "prompt_engine": prompt_engine,
        "style_preset": str(raw.get("style_preset") or "").strip(),
        "style_custom": str(raw.get("style_custom") or "").strip(),
        "aspect": raw.get("aspect") if raw.get("aspect") in ("portrait", "landscape") else "landscape",
        "cast": cast_out,
        "locations": locs_out,
        "scenes": scenes_out,
    }


def _parse_json_obj(raw_text: str) -> dict[str, Any]:
    cleaned = _JSON_FENCE.sub("", (raw_text or "").strip()).strip()
    a, b = cleaned.find("{"), cleaned.rfind("}")
    if a < 0 or b <= a:
        raise ShortError("模型沒有回傳 JSON")
    obj = json.loads(cleaned[a:b + 1])
    if not isinstance(obj, dict):
        raise ShortError("模型回傳的 JSON 不是物件")
    return obj


def _split_prose_chunks(meta: dict[str, Any], target_n: int) -> list[str]:
    """把原作段落均勻切分給每一幕，讓第二階段每幕都能拿到完整對應段落（約 1,200–3,000 字）而不被截斷。"""
    segs = [s.strip() for s in (meta.get("prose_segments") or []) if s and s.strip()]
    if len(segs) >= target_n:
        chunks: list[str] = []
        for i in range(target_n):
            lo = round(i * len(segs) / target_n)
            hi = round((i + 1) * len(segs) / target_n)
            chunks.append("\n\n".join(segs[lo:max(lo + 1, hi)]))
        return chunks
    prose = (meta.get("prose") or "").strip()
    if not prose:
        return [""] * target_n
    paras = [p.strip() for p in re.split(r"\n{2,}", prose) if p.strip()]
    if len(paras) >= target_n:
        chunks = []
        for i in range(target_n):
            lo = round(i * len(paras) / target_n)
            hi = round((i + 1) * len(paras) / target_n)
            chunks.append("\n\n".join(paras[lo:max(lo + 1, hi)]))
        return chunks
    step = max(1, len(prose) // target_n)
    return [prose[i * step:(i + 1) * step if i + 1 < target_n else len(prose)] for i in range(target_n)]


def make_plan(config: Any, work: Path, short_id: str, llm: Callable[..., Any] | None = None, *,
              rating: str = "all", scene_count: int = 5, prompt_engine: str | None = None,
              style_preset: str | None = None) -> dict[str, Any]:
    """兩階段分段產出分鏡：
    Stage 1：抽人物總表（含明確性別）、不重複場景表與各幕骨架；
    Stage 2：將原作正文分段逐幕呼叫 LLM，為每幕展開 8–14 個完整台詞／旁白 Beat 與雙軌畫面描述。
    """
    meta = load(work, short_id)
    engine = (prompt_engine or "").strip().lower()
    if engine not in ("anima", "moss"):
        engine = detect_prompt_engine(config)
    cfg_st, cfg_custom = lab_styles.style_from_config(config)
    use_style = style_preset if style_preset is not None else cfg_st
    plan: dict[str, Any] | None = None
    llm_error = ""
    if llm is not None:
        try:
            # Stage 1: 全篇資產總表與幕次骨架
            outline_raw = _parse_json_obj(llm(_build_outline_messages(meta, rating=rating, scene_count=scene_count)).text)
            outline_raw["prompt_engine"] = engine
            outline_raw["style_preset"] = use_style
            outline_raw["style_custom"] = cfg_custom
            scenes_raw = outline_raw.get("scenes") if isinstance(outline_raw.get("scenes"), list) else []
            cast_raw = outline_raw.get("cast") if isinstance(outline_raw.get("cast"), list) else []
            locs_raw = {str(x.get("id") or ""): x for x in (outline_raw.get("locations") or []) if isinstance(x, dict)}

            # Stage 2: 逐幕分段展開完整台詞與雙軌構圖（每幕單獨吃自己的原作段落，不受全篇上下文壓縮）
            if scenes_raw:
                chunks = _split_prose_chunks(meta, len(scenes_raw))
                for idx_s, sc_stub in enumerate(scenes_raw):
                    if not isinstance(sc_stub, dict):
                        continue
                    # 若 Stage 1 已經自帶 >=6 句完整台詞且有 natural_language 就直接保留，否則進 Stage 2 細化
                    if len(sc_stub.get("script") or []) >= 6 and str(sc_stub.get("natural_language") or "").strip():
                        continue
                    loc_obj = locs_raw.get(str(sc_stub.get("location_id") or "")) or (next(iter(locs_raw.values()), {}) if locs_raw else {})
                    try:
                        beat_raw = _parse_json_obj(llm(_build_scene_beat_messages(
                            sc_stub, chunks[idx_s], cast_raw, loc_obj,
                            rating=rating, prompt_engine=engine,
                            scene_idx=idx_s + 1, total_scenes=len(scenes_raw),
                        )).text)
                        if beat_raw.get("natural_language"):
                            sc_stub["natural_language"] = beat_raw["natural_language"]
                        if beat_raw.get("scene_tags"):
                            sc_stub["scene_tags"] = beat_raw["scene_tags"]
                        if isinstance(beat_raw.get("script"), list) and beat_raw["script"]:
                            sc_stub["script"] = beat_raw["script"]
                    except Exception:
                        pass
            plan = validate_plan(outline_raw, meta, rating=rating)
        except Exception as exc:
            llm_error = str(exc)
    if plan is None:
        plan = _fallback_plan(meta, rating=rating, scene_count=scene_count)
        plan["prompt_engine"] = engine
        plan["llm_error"] = llm_error
        # 依目前出圖引擎（anima / moss）重算規則版提示詞
        cast_map = {c["id"]: c for c in plan.get("cast") or []}
        locs_map = {x["id"]: x for x in plan.get("locations") or []}
        for sc in plan.get("scenes") or []:
            sc["prompt"] = compose_scene_prompt(sc, cast_map, meta.get("reference_tags"), engine=engine, locations_map=locs_map)
    meta["plan"] = plan
    meta["built"] = None
    _save(config, work, meta)
    return meta


def export_markdown(meta: dict[str, Any]) -> str:
    """匯出人類易讀的 Markdown 分鏡腳本（對照 skill.md Part 1 格式：資產總表＋逐幕 Beat 分鏡表）。"""
    plan = meta.get("plan") or {}
    lines: list[str] = [
        f"# {meta.get('title') or meta.get('id')} — AVG 分鏡腳本",
        "",
        f"- 出圖引擎格式：`{plan.get('prompt_engine') or 'anima'}`",
        f"- 畫面比率：`{plan.get('aspect') or 'landscape'}`",
        f"- 分級：`{plan.get('rating') or 'all'}`",
        "",
        "## 一、資產總表",
        "",
        "### 1. 登場角色（Cast）",
        "| ID | 名稱 | 性別 | 定位 | 固定外貌（core_tags） | 預設服裝 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for c in plan.get("cast") or []:
        lines.append(f"| `{c.get('id')}` | {c.get('name')} | {c.get('gender', '')} | {c.get('role', '')} | {c.get('core_tags', '')} | {c.get('default_outfit', '')} |")
    locs = plan.get("locations") or []
    if locs:
        lines.extend(["", "### 2. 場景地點（Locations）", "| ID | 地點 | 環境描述 | 標籤 |", "| :--- | :--- | :--- | :--- |"])
        for loc in locs:
            lines.append(f"| `{loc.get('id')}` | {loc.get('name')} | {loc.get('description', '')} | {loc.get('tags', '')} |")

    lines.extend(["", "## 二、逐幕分鏡表", ""])
    for idx, sc in enumerate(plan.get("scenes") or [], 1):
        lines.append(f"### 【{sc.get('id', f'sc{idx:02d}')}】{sc.get('title', '')}（{sc.get('clothing_state') or 'clothed'} / {sc.get('rating', 'all')}）")
        if sc.get("summary"):
            lines.append(f"- **摘要**：{sc['summary']}")
        if sc.get("natural_language"):
            lines.append(f"- **自然語言構圖**：{sc['natural_language']}")
        lines.append(f"- **送出提示詞**：`{sc.get('prompt', '')}`")
        lines.extend(["", "| 鏡號 | 類型 | 說話者 | 鏡頭 / 特效 | 對話框文本 |", "| :--- | :--- | :--- | :--- | :--- |"])
        for bi, st in enumerate(sc.get("script") or [], 1):
            cam_fx = " / ".join(x for x in (st.get("camera") or "full", str(st.get("fx") or ""), f"律動{st['rhythm']}" if st.get("rhythm") else "") if x)
            txt = str(st.get("text") or "").replace("|", "｜").replace("\n", " ")
            lines.append(f"| {idx:02d}-{bi:02d} | {st.get('type', 'narration')} | {st.get('speaker', '旁白')} | {cam_fx} | {txt} |")
        lines.append("")
    return "\n".join(lines)


def update_plan(config: Any, work: Path, short_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    meta = load(work, short_id)
    plan = meta.get("plan")
    if not plan:
        raise ShortError("還沒有分鏡計畫")
    merged = {**plan, **patch}
    rating = plan.get("rating") or "all"
    # 重算 prompt（若呼叫端沒有手動鎖定 prompt，或更新了 cast／outfit_overrides）
    if "cast" in patch or "scenes" in patch:
        for sc in merged.get("scenes") or []:
            if isinstance(sc, dict) and patch.get("recompose_prompts"):
                sc.pop("prompt", None)
    validated = validate_plan(merged, meta, rating=rating)
    validated["source"] = "edited"
    meta["plan"] = validated
    meta["built"] = None
    _save(config, work, meta)
    return meta


# ───────────────────────── 3. 批次產圖與送進圖文差分 AVG ─────────────────────────

def generate_images(config: Any, work: Path, backend: Any, short_id: str, scene_ids: list[str] | None = None, *,
                    should_stop: Callable[[], bool] = lambda: False,
                    progress: Callable[[int, int, str], None] | None = None, seed: int | None = None) -> dict[str, Any]:
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    scenes = [sc for sc in plan.get("scenes") or [] if not scene_ids or sc["id"] in scene_ids]
    if not scenes:
        raise ShortError("計畫裡沒有要產圖的幕次")
    profile, _ = avg_lab._profile(config, work, backend)
    prof_kind = str(profile.get("kind") or detect_prompt_engine(config) or "anima").lower()
    aspect = plan.get("aspect") or "landscape"
    width, height = (1344, 768) if aspect == "landscape" else (896, 1152)
    folder = short_dir(work, short_id)
    cast_map = {c["id"]: c for c in plan.get("cast") or []}
    locs_map = {x["id"]: x for x in plan.get("locations") or []}
    plan_engine = str(plan.get("prompt_engine") or "anima").lower()
    result: dict[str, Any] = {"generated": [], "failed": {}, "stopped": False}
    for idx, sc in enumerate(scenes, 1):
        if should_stop():
            result["stopped"] = True
            break
        if progress:
            progress(idx, len(scenes), sc["id"])
        # 若使用者換了 ComfyUI profile（Anima ↔ MOSS），且未手動改寫為對應格式，自動依目前 profile 重組
        if not sc.get("prompt") or (plan_engine != prof_kind and plan.get("source") != "edited"):
            prompt = compose_scene_prompt(sc, cast_map, meta.get("reference_tags"), engine=prof_kind, locations_map=locs_map)
        else:
            prompt = sc["prompt"]
        negative = compose_scene_negative(sc)
        used = random.randrange(2**31) if seed is None else seed + idx
        wf = backend.prepare(profile, prompt, negative, used, width, height)
        try:
            images = backend.run(wf, should_stop)
        except JobStopped:
            result["stopped"] = True
            break
        except art_gen.ImageFailure as exc:
            result["failed"][sc["id"]] = str(exc)
            continue
        if not images:
            result["failed"][sc["id"]] = "ComfyUI 沒有回傳圖片"
            continue
        with Image.open(io.BytesIO(images[0])) as im:
            rgb = im.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, "PNG")
        art_gen._write_bytes(config, folder / f"scene_{sc['id']}.png", buf.getvalue())
        result["generated"].append(sc["id"])
    meta["built"] = None
    _save(config, work, meta)
    return result


def detect_scene_parts(config: Any, work: Path, short_id: str, scene_ids: list[str] | None = None) -> dict[str, Any]:
    """對短篇中指定（或全部已產圖）幕次執行部位自動偵測，將 detected_parts / face_box / fx_anchors 寫回 short.json。"""
    meta = load(work, short_id)
    plan = meta.get("plan")
    if not plan or not plan.get("scenes"):
        raise ShortError("還沒有分鏡計畫")
    folder = short_dir(work, short_id)
    adult = bool(getattr(config, "adult_mode", False))
    updated: dict[str, list[str]] = {}
    for sc in plan["scenes"]:
        if scene_ids and sc["id"] not in scene_ids:
            continue
        img_path = folder / f"scene_{sc['id']}.png"
        if not img_path.is_file():
            continue
        with Image.open(img_path) as opened:
            det = part_detect.detect_parts(opened.convert("RGB"), config.project_root, adult_mode=adult)
        sc["detected_parts"] = det.get("parts") or {}
        if det.get("face_box"):
            sc["face_box"] = det["face_box"]
        else:
            sc.pop("face_box", None)
        sc["fx_anchors"] = det.get("fx_anchors") or {}
        updated[sc["id"]] = list(sc["detected_parts"].keys())
    _save(config, work, meta)
    return {"updated": updated, "scenes": plan["scenes"]}


def update_scene_anchors(config: Any, work: Path, short_id: str, scene_id: str, anchors: dict[str, Any]) -> dict[str, Any]:
    """手動微調並儲存短篇單幕的特效定位點（blush / splash / loupe）。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((x for x in plan.get("scenes") or [] if x["id"] == scene_id), None)
    if sc is None:
        raise ShortError("找不到幕次：%s" % scene_id)
    clean: dict[str, list[float]] = {}
    for ak in ("blush", "splash", "loupe"):
        pt = (anchors or {}).get(ak)
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            try:
                clean[ak] = [round(max(0.0, min(1.0, float(pt[0]))), 3), round(max(0.0, min(1.0, float(pt[1]))), 3)]
            except (TypeError, ValueError):
                pass
    sc["fx_anchors"] = clean
    meta["built"] = None
    _save(config, work, meta)
    return {"scene_id": scene_id, "fx_anchors": clean}


def update_scene_prompt(
    config: Any,
    work: Path,
    short_id: str,
    scene_id: str,
    *,
    prompt: str | None = None,
    clothing_state: str | None = None,
) -> dict[str, Any]:
    """單獨修改某一幕的出圖 prompt（與選填服裝階段），不影響其他幕次與劇本。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((x for x in plan.get("scenes") or [] if x["id"] == scene_id), None)
    if sc is None:
        raise ShortError("找不到幕次：%s" % scene_id)
    if prompt is not None:
        sc["prompt"] = str(prompt).strip()
        plan["source"] = "edited"
    if clothing_state is not None and clothing_state in ("", "clothed", "disheveled", "half_nude", "nude"):
        sc["clothing_state"] = clothing_state
    meta["built"] = None
    _save(config, work, meta)
    return {"scene_id": scene_id, "prompt": sc.get("prompt") or "", "clothing_state": sc.get("clothing_state") or ""}


_ALLOWED_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def replace_scene_image(
    config: Any,
    work: Path,
    short_id: str,
    scene_id: str,
    data: bytes,
    filename: str = "",
) -> dict[str, Any]:
    """上傳／替換單幕底圖，驗證圖片格式後原子覆蓋 scene_<id>.png，並清除過期部位偵測。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((x for x in plan.get("scenes") or [] if x["id"] == scene_id), None)
    if sc is None:
        raise ShortError("找不到幕次：%s" % scene_id)
    if not data:
        raise ShortError("上傳的圖片檔案是空的")
    if filename:
        ext = Path(str(filename).strip()).suffix.lower()
        if ext and ext not in _ALLOWED_IMAGE_EXTS:
            raise ShortError("只支援 PNG / JPG / WebP 圖片格式：%s" % ext)
    try:
        with Image.open(io.BytesIO(data)) as opened:
            opened.load()
            rgba = opened.convert("RGBA")
    except Exception as exc:
        raise ShortError("圖片格式無法讀取：%s" % exc) from exc
    white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    rgb = Image.alpha_composite(white, rgba).convert("RGB")
    buf = io.BytesIO()
    rgb.save(buf, "PNG")
    png_bytes = buf.getvalue()

    folder = short_dir(work, short_id)
    out_path = folder / f"scene_{scene_id}.png"
    tmp_path = folder / f"scene_{scene_id}.png.tmp"
    config.assert_writable(out_path)
    config.assert_writable(tmp_path)
    folder.mkdir(parents=True, exist_ok=True)
    tmp_path.write_bytes(png_bytes)
    tmp_path.replace(out_path)

    had_parts = bool(sc.get("detected_parts") or sc.get("face_box"))
    sc.pop("detected_parts", None)
    sc.pop("face_box", None)
    meta["built"] = None
    _save(config, work, meta)
    return {
        "scene_id": scene_id,
        "file": out_path.name,
        "width": rgb.width,
        "height": rgb.height,
        "size_kb": max(1, round(len(png_bytes) / 1024)),
        "parts_cleared": had_parts,
    }


def send_scene_to_single(config: Any, work: Path, short_id: str, scene_id: str) -> dict[str, Any]:
    """將短篇某一幕底圖與正向提示詞送進「單張動態場景（works/_lab/single/）」精修，並寫入 origin 追蹤。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((x for x in plan.get("scenes") or [] if x["id"] == scene_id), None)
    if sc is None:
        raise ShortError("找不到幕次：%s" % scene_id)
    folder = short_dir(work, short_id)
    img_path = folder / f"scene_{scene_id}.png"
    if not img_path.is_file() or img_path.stat().st_size == 0:
        raise ShortError("本幕尚未產圖或上傳底圖，無法送至單張動態")

    vcfg = _normalize_video_config(sc.get("video"))
    prompt_text = (
        str(vcfg.get("prompt") or "").strip()
        or str(sc.get("image_prompt") or "").strip()
        or str(sc.get("prompt") or "").strip()
        or str(sc.get("natural_language") or "").strip()
        or str(sc.get("summary") or "").strip()
    )
    origin = {
        "short_id": short_id,
        "scene_id": scene_id,
        "title": str(sc.get("title") or meta.get("title") or scene_id),
        "sent_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    proj_name = f"{meta.get('title') or short_id} - {scene_id}"
    created = single_scene.create(
        config,
        work,
        proj_name,
        img_path.read_bytes(),
        prompt=prompt_text,
        origin=origin,
    )
    vcfg["source_single_id"] = created["id"]
    sc["video"] = vcfg
    _save(config, work, meta)
    return {
        "single_id": created["id"],
        "short_id": short_id,
        "scene_id": scene_id,
        "url": f"#/lab/single/{created['id']}",
        "origin": created.get("origin"),
    }


def import_scene_video_from_single(
    config: Any,
    work: Path,
    short_id: str,
    scene_id: str,
    mp4_path: Path,
    *,
    single_id: str = "",
    clip_name: str = "",
) -> dict[str, Any]:
    """將單張動態產出的 MP4 原子覆蓋回短篇對應幕次的 videos/scene_<id>.mp4，若已有舊 _ext.mp4 則標記 needs_reextend。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((x for x in plan.get("scenes") or [] if x["id"] == scene_id), None)
    if sc is None:
        raise ShortError("找不到幕次：%s" % scene_id)
    src = Path(mp4_path)
    if not src.is_file() or src.stat().st_size == 0:
        raise ShortError("找不到有效的來源 MP4 檔案：%s" % src.name)

    folder = short_dir(work, short_id)
    vdir = folder / VIDEOS_DIR
    vdir.mkdir(parents=True, exist_ok=True)
    out_path = vdir / f"scene_{scene_id}.mp4"
    tmp_path = vdir / f"scene_{scene_id}.mp4.tmp"
    config.assert_writable(out_path)
    config.assert_writable(tmp_path)
    tmp_path.write_bytes(src.read_bytes())
    tmp_path.replace(out_path)

    ext_path = vdir / f"scene_{scene_id}_ext.mp4"
    needs_reextend = bool(ext_path.is_file() and ext_path.stat().st_size > 0)
    updated_at = datetime.now().astimezone().isoformat(timespec="seconds")

    vcfg = _normalize_video_config(sc.get("video"))
    vcfg["status"] = "done"
    vcfg["file"] = out_path.name
    if single_id:
        vcfg["source_single_id"] = str(single_id).strip()[:120]
    vcfg["source_clip"] = str(clip_name or src.name).strip()[:160]
    vcfg["needs_reextend"] = needs_reextend
    vcfg["updated_at"] = updated_at
    sc["video"] = vcfg
    _save(config, work, meta)

    return {
        "short_id": short_id,
        "scene_id": scene_id,
        "file": out_path.name,
        "source_single_id": vcfg.get("source_single_id", ""),
        "source_clip": vcfg.get("source_clip", ""),
        "needs_reextend": needs_reextend,
        "updated_at": updated_at,
        "size_kb": max(1, round(out_path.stat().st_size / 1024)),
    }


def send_scene_to_avg(config: Any, work: Path, short_id: str, scene_id: str) -> dict[str, Any]:
    """將短篇中的某一幕送進「圖文差分 AVG（works/_lab/avg/）」做進階遮罩、臉部特寫與差分精修，並完整帶入該幕劇本與氣氛。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((x for x in plan.get("scenes") or [] if x["id"] == scene_id), None)
    if sc is None:
        raise ShortError("找不到幕次：%s" % scene_id)
    folder = short_dir(work, short_id)
    img_path = folder / f"scene_{scene_id}.png"
    img_bytes = img_path.read_bytes() if img_path.is_file() else None
    avg_meta = avg_lab.create(
        config,
        work,
        name=f"{meta['id']}_{scene_id}",
        image=img_bytes,
        text=sc.get("prompt") or sc.get("summary") or sc["title"],
    )
    # 將該幕完整劇本（script）、氣氛、粒子、比率與提示詞同步帶進 avg.json 的 plan
    sc_rating = "r18" if (getattr(config, "adult_mode", False) and sc.get("rating") == "r18") else "all"
    avg_script: list[dict[str, Any]] = []
    for st in sc.get("script") or []:
        if not isinstance(st, dict) or not str(st.get("text") or "").strip():
            continue
        cam = str(st.get("camera") or "full")
        if cam not in ("full", "left", "right", "upper", "lower"):
            cam = "full"
        row: dict[str, Any] = {
            "speaker": str(st.get("speaker") or "旁白"),
            "text": str(st.get("text") or "").strip(),
            "camera": cam,
            "rating": sc_rating,
        }
        if st.get("mood"):
            row["mood"] = st["mood"]
        if st.get("particle"):
            row["particle"] = st["particle"]
        if sc_rating == "r18" and st.get("rhythm") is not None:
            row["rhythm"] = st["rhythm"]
        if st.get("fx"):
            row["fx"] = st["fx"]
        avg_script.append(row)
    if avg_script:
        raw_plan = {
            "mood": sc.get("mood") or "indoor_night",
            "particle": sc.get("particle") or "bokeh",
            "image_prompt": sc.get("prompt") or "",
            "aspect": plan.get("aspect") or "landscape",
            "diffs": [],
            "closeups": [],
            "script": avg_script,
        }
        try:
            avg_lab.update_plan(config, work, avg_meta["id"], raw_plan)
        except Exception:
            pass
    return {"avg_id": avg_meta["id"], "scene_id": scene_id, "beats": len(avg_script)}


# ───────────────────────── 4. 封裝多幕互動電子小說單檔 HTML ─────────────────────────

def _placeholder_image(title: str, subtitle: str, size: tuple[int, int] = (1280, 720)) -> Image.Image:
    im = Image.new("RGB", size, (24, 22, 34))
    d = ImageDraw.Draw(im)
    w, h = size
    for y in range(0, h, 4):
        t = y / h
        c = (int(28 + 30 * (1 - t)), int(22 + 20 * (1 - t)), int(44 + 32 * (1 - t)))
        d.rectangle([0, y, w, y + 4], fill=c)
    d.rectangle([48, 48, w - 48, h - 48], outline=(110, 96, 145), width=2)
    return im


def build_html(config: Any, work: Path, short_id: str) -> dict[str, Any]:
    """把多幕分鏡封裝成單檔互動電子小說 HTML（story.html 一般向；含 r18 幕時另生 story_r18.html）。"""
    meta = load(work, short_id)
    plan = meta.get("plan")
    if not plan or not plan.get("scenes"):
        raise ShortError("還沒有分鏡計畫，請先產生")
    auto, cg = _cg()
    folder = short_dir(work, short_id)
    all_scenes = plan["scenes"]
    has_r18 = any(sc.get("rating") == "r18" for sc in all_scenes)
    outputs: dict[str, int] = {}
    scene_counts: dict[str, int] = {"sfw": 0, "r18": 0}

    for adult, fname in ((False, HTML_NAME), (True, HTML_R18_NAME)):
        if adult and not has_r18:
            stale = folder / fname
            if stale.exists():
                stale.unlink()
            continue
        chosen = [sc for sc in all_scenes if adult or sc.get("rating") != "r18"]
        if not chosen:
            if not adult:
                # 全部都是 r18 幕時，一般向僅保留第 1 幕的乾淨預覽劇本（不含成人特效）
                chosen = [{**all_scenes[0], "rating": "all"}]
            else:
                continue
        scene_entries: list[dict[str, Any]] = []
        for sc in chosen:
            img_path = folder / f"scene_{sc['id']}.png"
            if img_path.is_file():
                with Image.open(img_path) as opened:
                    im = opened.convert("RGB")
            else:
                im = _placeholder_image(sc["title"], sc.get("summary") or "")
            # 優先沿用使用者已檢視／微調並存進 short.json 的定位點；還沒偵測過才即時跑 part_detect
            if sc.get("fx_anchors") is not None and (sc.get("detected_parts") is not None or sc.get("face_box")):
                face_box = sc.get("face_box")
                anchors = sc.get("fx_anchors") or {}
            else:
                det = part_detect.detect_parts(im, config.project_root, adult_mode=adult)
                face_box = det.get("face_box")
                anchors = det.get("fx_anchors") or {}
            cams = auto._cameras(*im.size, face_box=face_box)
            # 自動將字串型（"blush" / "splash"）與物件型 fx 補上偵測到的部位座標（ax, ay）
            script_resolved: list[dict[str, Any]] = []
            for st in sc.get("script") or []:
                s2 = dict(st)
                if not adult:
                    s2.pop("rhythm", None)
                if s2.get("fx"):
                    fx_list = s2["fx"] if isinstance(s2["fx"], list) else [s2["fx"]]
                    new_fx = []
                    for f in fx_list:
                        if isinstance(f, str):
                            ftype = f.strip().lower()
                            if not adult and ftype in ("climax", "splash"):
                                continue
                            if ftype == "blush" and anchors.get("blush"):
                                ax, ay = anchors["blush"]
                                brad = round(max(0.028, min(0.11, (face_box[2] - face_box[0]) * 0.22)), 4) if face_box else 0.048
                                new_fx.append({"type": "blush", "ax": ax, "ay": ay, "radius": brad})
                            elif ftype == "splash" and anchors.get("splash"):
                                ax, ay = anchors["splash"]
                                new_fx.append({"type": "splash", "ax": ax, "ay": ay})
                            else:
                                new_fx.append(f)
                        elif isinstance(f, dict):
                            ftype = str(f.get("type") or "").strip().lower()
                            if not adult and ftype in ("climax", "splash"):
                                continue
                            if ftype == "blush" and "ax" not in f and "x" not in f and anchors.get("blush"):
                                ax, ay = anchors["blush"]
                                brad = round(max(0.028, min(0.11, (face_box[2] - face_box[0]) * 0.22)), 4) if face_box else 0.048
                                new_fx.append({**f, "ax": ax, "ay": ay, "radius": f.get("radius") or brad})
                            elif ftype == "splash" and "ax" not in f and "x" not in f and anchors.get("splash"):
                                ax, ay = anchors["splash"]
                                new_fx.append({**f, "ax": ax, "ay": ay})
                            else:
                                new_fx.append(f)
                    if new_fx:
                        s2["fx"] = new_fx if len(new_fx) > 1 else new_fx[0]
                    else:
                        s2.pop("fx", None)
                script_resolved.append(s2)
            scene_entries.append({
                "id": sc["id"],
                "title": sc["title"],
                "image": im,
                "cameras": cams,
                "defaults": {
                    "mood": sc.get("mood") or "neutral",
                    "particle": sc.get("particle") or "none",
                    "breathe": True,
                    "breath_rate": 1.1 if adult else 0.9,
                    "rhythm": 1 if (adult and sc.get("rating") == "r18") else 0,
                    "face_box": face_box,
                    "fx_anchors": anchors,
                    "mode": "avg",
                },
                "script": script_resolved,
            })
        wanted_cutins: set[str] = set()
        for se in scene_entries:
            for st in se.get("script") or []:
                ci = st.get("cutin")
                if isinstance(ci, str) and ci:
                    wanted_cutins.add(ci)
                elif isinstance(ci, dict) and ci.get("id"):
                    wanted_cutins.add(str(ci["id"]))
        cutin_map = cutin_lib.cutin_data_urls(work, wanted_cutins, adult_mode=adult, override_dir=folder / "cutins")
        html = cg.build_story_html(
            title=meta.get("title") or meta["id"],
            story_id=meta["id"],
            scenes=scene_entries,
            adult_mode=adult,
            track="adult" if adult else (meta.get("track") or "drama"),
            cutins=cutin_map,
        )
        art_gen._write_bytes(config, folder / fname, html.encode("utf-8"))
        outputs[fname] = len(html)
        scene_counts["r18" if adult else "sfw"] = len(scene_entries)

    meta["built"] = {
        "html": HTML_NAME,
        "r18": HTML_R18_NAME in outputs,
        "sfw_scenes": scene_counts["sfw"],
        "r18_scenes": scene_counts["r18"],
        "time": int(time.time()),
    }
    _save(config, work, meta)
    return meta


def html_file(work: Path, short_id: str, adult: bool = False) -> Path:
    p = short_dir(work, short_id) / (HTML_R18_NAME if adult else HTML_NAME)
    if not p.is_file():
        raise ShortError("還沒有封裝多幕 HTML")
    return p


# ───────────────────────── 5. 一鍵匯入路線 A（寫入 works/<book_id>/，不碰 book_library） ─────────────────────────

def promote_to_book(config: Any, lab_work: Path, short_id: str, *, book_id: str | None = None) -> dict[str, Any]:
    """把短篇專案一鍵轉進路線 A：在 works/<book_id>/ 建立完整 VN 作品資料（透過 ingest.write_book 建 book.json / cast.json / chapters/index.json + 各幕 AVG 素材與劇本），絕不寫入唯讀 book_library。"""
    from . import ingest, studio as studio_mod

    meta = load(lab_work, short_id)
    plan = meta.get("plan") or {}
    _, cg = _cg()
    bid = cg.safe_id(book_id or f"short_{meta['id']}", "short")[:30].rstrip("_")
    if len(bid) < 2 or not bid[0].isalpha():
        bid = f"s_{bid}"[:30]
    target = config.works_dir / bid
    config.assert_writable(target)
    (target / "raw").mkdir(parents=True, exist_ok=True)

    # 1. 清洗後正文 → raw/ch001.md 與完整 Studio 書籍結構（book.json / chapters/index.json / cast.json）
    prose_text = (meta.get("prose") or "").strip() or (meta.get("title") or "正文")
    chapter_md = f"# {meta['title']}\n\n{prose_text}\n"
    art_gen._write_bytes(config, target / "raw" / "ch001.md", chapter_md.encode("utf-8"))
    if not (target / "chapters" / "index.json").is_file():
        ingest.write_book(
            target,
            bid,
            meta["title"],
            "zh-TW",
            [{"no": 1, "title": meta["title"], "text": prose_text, "source_file": f"short_lab:{meta['id']}"}],
            {"kind": "import", "files": [f"short_lab:{meta['id']}"]},
        )
        studio_mod.Studio(config)._ensure_cast_voice(bid, target)

    # 2. 簡易人物卡 → short_cast.json，並將角色寫進 cast.json 讓「角色與外觀」頁看得到
    cards = [
        {
            "character_id": c["id"],
            "display_name": c["name"],
            "role": c.get("role") or "角色",
            "gender": c.get("gender") or _infer_gender(c),
            "core_tags": c.get("core_tags") or "",
            "default_outfit": c.get("default_outfit") or "",
        }
        for c in plan.get("cast") or []
    ]
    cast_path = target / "cast.json"
    if cast_path.is_file():
        try:
            cast_doc = json.loads(cast_path.read_text(encoding="utf-8"))
        except Exception:
            cast_doc = {"schema_version": "0.1", "book_id": bid, "characters": {}}
    else:
        cast_doc = {"schema_version": "0.1", "book_id": bid, "characters": {}}
    chars_map = cast_doc.setdefault("characters", {})
    for idx_c, c in enumerate(cards):
        cid = c["character_id"]
        if cid not in chars_map:
            chars_map[cid] = {
                "names": {"zh-TW": c["display_name"]},
                "aliases": [c["display_name"]],
                "role": "protagonist" if idx_c == 0 else "supporting",
                "first_chapter": "ch001",
                "hue": (idx_c * 75 + 28) % 360,
                "shape": "small" if c.get("gender") == "female" else "broad",
            }
    art_gen._write_json(config, cast_path, cast_doc)
    art_gen._write_json(config, target / "short_cast.json", {"book_id": bid, "title": meta["title"], "characters": cards})
    art_gen._write_json(config, target / "short_origin.json", {
        "source_short_id": meta["id"],
        "title": meta["title"],
        "track": meta.get("track") or "drama",
        "promoted_at": int(time.time()),
        "reference_tags": meta.get("reference_tags") or [],
    })

    # 3. 同步每幕已產出的底圖與完整分鏡劇本到 works/<book_id>/avg/
    src_folder = short_dir(lab_work, short_id)
    synced_avg: list[str] = []
    for sc in plan.get("scenes") or []:
        img_p = src_folder / f"scene_{sc['id']}.png"
        img_bytes = img_p.read_bytes() if img_p.is_file() else None
        created = avg_lab.create(
            config,
            target,
            name=sc["id"],
            image=img_bytes,
            text=sc.get("prompt") or sc.get("summary") or sc["title"],
        )
        sc_rating = "r18" if (getattr(config, "adult_mode", False) and sc.get("rating") == "r18") else "all"
        avg_script = [
            {
                "speaker": str(st.get("speaker") or "旁白"),
                "text": str(st.get("text") or "").strip(),
                "camera": str(st.get("camera") or "full") if str(st.get("camera") or "full") in ("full", "left", "right", "upper", "lower") else "full",
                "rating": sc_rating,
                **({"fx": st["fx"]} if st.get("fx") else {}),
            }
            for st in (sc.get("script") or []) if isinstance(st, dict) and str(st.get("text") or "").strip()
        ]
        if avg_script:
            try:
                avg_lab.update_plan(config, target, created["id"], {
                    "mood": sc.get("mood") or "neutral",
                    "particle": sc.get("particle") or "none",
                    "image_prompt": sc.get("prompt") or "",
                    "aspect": plan.get("aspect") or "landscape",
                    "diffs": [],
                    "closeups": [],
                    "script": avg_script,
                })
            except Exception:
                pass
        synced_avg.append(created["id"])

    meta["promoted_book"] = bid
    _save(config, lab_work, meta)
    return {
        "book_id": bid,
        "work_dir": str(target),
        "characters": len(cards),
        "avg_scenes": synced_avg,
    }


# ───────────────────────── 6. 短篇一鍵匯出 Ren'Py（.rpy ＋ 主圖 ＋ Cut-in，一般向／成人向分軌） ─────────────────────────

def _rpy_escape(text: str) -> str:
    backslash = "\\"
    return (
        str(text or "")
        .replace(backslash, backslash * 2)
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("[", "[[")
        .replace("{", "{{")
    )


def export_renpy_short(config: Any, lab_work: Path, short_id: str, *, project_dir: str | Path | None = None) -> dict[str, Any]:
    """將多幕短篇直接匯出為可執行的 Ren'Py 劇本與圖片素材。

    - 若有指定 Ren'Py 專案目錄（內含 game/），直接寫進該專案的 game/；
    - 留空則匯出到 ``works/_lab/short/<short_id>/renpy_export/game/``（可直接複製進任何 Ren'Py 專案的 game/）。
    - 一般向輸出 ``short_<id>.rpy``；若含成人向幕次（且 adult_mode 開啟）另獨立輸出 ``short_<id>_r18.rpy``，互不引用。
    """
    meta = load(lab_work, short_id)
    plan = meta.get("plan")
    if not plan or not plan.get("scenes"):
        raise ShortError("還沒有分鏡計畫，請先產生")

    _, cg = _cg()
    sid_safe = cg.safe_id(meta["id"], "short")
    folder = short_dir(lab_work, short_id)
    if project_dir and str(project_dir).strip():
        proj = Path(str(project_dir).strip()).expanduser().resolve()
        game_dir = (proj / "game") if (proj / "game").is_dir() else proj
        if not game_dir.is_dir():
            raise ShortError(f"找不到 Ren'Py 專案或 game 資料夾：{proj}")
        use_writable_check = False
    else:
        proj = folder / "renpy_export"
        game_dir = proj / "game"
        config.assert_writable(game_dir)
        game_dir.mkdir(parents=True, exist_ok=True)
        use_writable_check = True

    def _write_out(path: Path, data: bytes) -> None:
        if use_writable_check:
            art_gen._write_bytes(config, path, data)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    all_scenes = plan["scenes"]
    adult_allowed = bool(getattr(config, "adult_mode", False))
    has_r18 = adult_allowed and any(sc.get("rating") == "r18" for sc in all_scenes)
    files_written: list[str] = []
    labels: dict[str, str] = {}

    for adult_ver in ((False, True) if has_r18 else (False,)):
        chosen = [sc for sc in all_scenes if adult_ver or sc.get("rating") != "r18"]
        if not chosen:
            chosen = [{**all_scenes[0], "rating": "all"}]
        suffix = "_r18" if adult_ver else ""
        label_name = f"short_{sid_safe}{suffix}"
        img_sub = f"short{'_r18' if adult_ver else ''}/{sid_safe}"
        rpy_lines: list[str] = [
            f"# 由 T2VN 短篇小說匯入自動產生：{meta.get('title') or sid_safe}（{'成人向完整版' if adult_ver else '一般向'}）",
            f"# 在 script.rpy 中使用 `call {label_name}` 即可播放本短篇。",
            "",
            'define short_flash = Fade(0.08, 0.0, 0.25, color="#ffffff")',
            "transform short_cutin_tr:",
            "    xalign 0.96 yalign 0.08 zoom 0.45",
            "transform short_cutin_br:",
            "    xalign 0.96 yalign 0.72 zoom 0.45",
            "transform short_cutin_bl:",
            "    xalign 0.04 yalign 0.72 zoom 0.45",
            "transform short_cutin_tl:",
            "    xalign 0.04 yalign 0.08 zoom 0.45",
            "",
        ]
        # 角色定義
        speaker_vars: dict[str, str] = {}
        for idx_c, c in enumerate(plan.get("cast") or [], 1):
            cname = str(c.get("name") or "").strip()
            if not cname:
                continue
            vname = f"ch_{sid_safe}_{cg.safe_id(c.get('id') or f'c{idx_c}', 'c')}"
            speaker_vars[cname] = vname
            rpy_lines.append(f'define {vname} = Character("{_rpy_escape(cname)}")')
        rpy_lines.append("")

        # 複製主圖與用到的 Cut-in 圖
        copied_cutins: set[str] = set()
        for sc in chosen:
            sc_id = cg.safe_id(sc["id"], "sc")
            src_img = folder / f"scene_{sc['id']}.png"
            if src_img.is_file():
                rel = f"images/{img_sub}/{sc_id}.png"
                _write_out(game_dir / rel, src_img.read_bytes())
                files_written.append(rel)
                rpy_lines.append(f'image bg_{sid_safe}_{sc_id}{suffix} = "{img_sub}/{sc_id}.png"')
            for st in sc.get("script") or []:
                ci = st.get("cutin")
                cid = ci if isinstance(ci, str) else (ci.get("id") if isinstance(ci, dict) else "")
                if not cid or cid in copied_cutins:
                    continue
                try:
                    cpath = cutin_lib.cutin_file(lab_work, cid, override_dir=folder / "cutins")
                    tpl = cutin_lib._TPL_MAP.get(cid) or {}
                    if tpl.get("adult") and not adult_ver:
                        continue
                    rel_ci = f"images/{img_sub}/cutin_{cid}.png"
                    _write_out(game_dir / rel_ci, cpath.read_bytes())
                    files_written.append(rel_ci)
                    rpy_lines.append(f'image cutin_{sid_safe}_{cid}{suffix} = "{img_sub}/cutin_{cid}.png"')
                    copied_cutins.add(cid)
                except Exception:
                    continue

        rpy_lines.extend(["", f"label {label_name}:"])
        for sc in chosen:
            sc_id = cg.safe_id(sc["id"], "sc")
            rpy_lines.append(f"    # ── {sc['id']}：{sc.get('title') or ''} ──")
            if (folder / f"scene_{sc['id']}.png").is_file():
                rpy_lines.append(f"    scene bg_{sid_safe}_{sc_id}{suffix} with dissolve")
            else:
                rpy_lines.append("    scene black with dissolve")
            showing_cutin = False
            for st in sc.get("script") or []:
                txt = str(st.get("text") or "").strip()
                if not txt:
                    continue
                ci = st.get("cutin")
                cid = ci if isinstance(ci, str) else (ci.get("id") if isinstance(ci, dict) else "")
                if cid and cid in copied_cutins:
                    pos = (ci.get("pos") if isinstance(ci, dict) else None) or (cutin_lib._TPL_MAP.get(cid) or {}).get("pos") or "tr"
                    rpy_lines.append(f"    show cutin_{sid_safe}_{cid}{suffix} at short_cutin_{pos} with dissolve")
                    showing_cutin = True
                elif showing_cutin:
                    rpy_lines.append("    hide expression \"\" # 隱藏上一段小分鏡")
                    for prev_c in copied_cutins:
                        rpy_lines.append(f"    hide cutin_{sid_safe}_{prev_c}{suffix}")
                    showing_cutin = False
                fx_v = st.get("fx")
                fx_name = fx_v if isinstance(fx_v, str) else (fx_v.get("type") if isinstance(fx_v, dict) else "")
                if fx_name in ("flash", "climax", "splash") and (adult_ver or fx_name == "flash"):
                    rpy_lines.append("    with short_flash")
                elif fx_name == "shake":
                    rpy_lines.append("    with vpunch")
                spk = str(st.get("speaker") or "旁白").strip()
                esc = _rpy_escape(txt)
                if spk == "旁白" or not spk:
                    rpy_lines.append(f'    "{esc}"')
                elif spk in speaker_vars:
                    rpy_lines.append(f'    {speaker_vars[spk]} "{esc}"')
                else:
                    rpy_lines.append(f'    "{_rpy_escape(spk)}" "{esc}"')
            rpy_lines.append("")
        rpy_lines.append("    return")
        rpy_name = f"short_{sid_safe}{suffix}.rpy"
        _write_out(game_dir / rpy_name, ("\n".join(rpy_lines) + "\n").encode("utf-8"))
        files_written.append(rpy_name)
        labels["r18_label" if adult_ver else "label"] = label_name

    return {
        "project": str(proj),
        "game_dir": str(game_dir),
        "files": files_written,
        **labels,
    }


# ───────────────────────── 7. 短篇多幕 MiniMax 動態化與串接（v1.6.2） ─────────────────────────


def _default_video_config() -> dict[str, Any]:
    return {
        "duration_sec": 5,
        "size": "auto",
        "audio_mode": "off",
        "motion_preset": "gentle_idle",
        "motion_pace": "medium",
        "camera_intensity": "subtle",
        "subject_action": "",
        "camera_note": "",
        "sound_note": "",
        "voice_lang": "Chinese",
        "voice_style": "",
        "voice_note": "",
        "bgm_style": "none",
        "bgm_tempo": "medium",
        "prompt": "",
        "status": "idle",
        "file": "",
        "seed": None,
    }


def _normalize_video_config(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = dict(base) if isinstance(base, dict) else _default_video_config()
    if not isinstance(raw, dict):
        return cfg
    if "duration_sec" in raw and raw["duration_sec"] not in (None, ""):
        try:
            cfg["duration_sec"] = round(max(2.0, min(15.0, float(raw["duration_sec"]))), 2)
            if float(cfg["duration_sec"]).is_integer():
                cfg["duration_sec"] = int(cfg["duration_sec"])
        except (TypeError, ValueError):
            pass
    if "size" in raw and raw["size"] is not None:
        cfg["size"] = str(raw["size"]).strip() or "auto"
    if "audio_mode" in raw:
        aud = str(raw.get("audio_mode") or "off").strip().lower()
        cfg["audio_mode"] = aud if aud in ("off", "ambient", "full") else "off"
    if "motion_preset" in raw:
        mp = str(raw.get("motion_preset") or "gentle_idle").strip().lower()
        cfg["motion_preset"] = mp if mp in single_scene._MOTION_PRESETS else "gentle_idle"
    if "motion_pace" in raw:
        pace = str(raw.get("motion_pace") or "medium").strip().lower()
        cfg["motion_pace"] = pace if pace in single_scene._MOTION_PACES else "medium"
    if "camera_intensity" in raw:
        cam = str(raw.get("camera_intensity") or "subtle").strip().lower()
        cfg["camera_intensity"] = cam if cam in single_scene._CAMERA_INTENSITIES else "subtle"
    for key in ("subject_action", "camera_note", "sound_note", "voice_style", "voice_note", "prompt"):
        if key in raw and raw[key] is not None:
            cfg[key] = str(raw[key]).strip()[:1000]
    if "voice_lang" in raw and raw["voice_lang"] is not None:
        vl = str(raw.get("voice_lang") or "Chinese").strip()
        cfg["voice_lang"] = vl if vl in ("Chinese", "Japanese", "English", "Korean") else "Chinese"
    if "bgm_style" in raw:
        bs = str(raw.get("bgm_style") or "none").strip().lower()
        cfg["bgm_style"] = bs if bs in single_scene._BGM_STYLES else "none"
    if "bgm_tempo" in raw:
        bt = str(raw.get("bgm_tempo") or "medium").strip().lower()
        cfg["bgm_tempo"] = bt if bt in single_scene._BGM_TEMPOS else "medium"
    if "status" in raw:
        st = str(raw.get("status") or "idle").strip().lower()
        cfg["status"] = st if st in ("idle", "running", "done", "error") else "idle"
    if "file" in raw and raw["file"] is not None:
        cfg["file"] = str(raw["file"]).strip()[:120]
    for key in ("extended_file", "extended_mode", "voice_file", "voice_engine", "source_single_id", "source_clip", "updated_at"):
        if key in raw and raw[key] is not None:
            cfg[key] = str(raw[key]).strip()[:160]
    if "needs_reextend" in raw:
        cfg["needs_reextend"] = bool(raw["needs_reextend"])
    if "voice_map" in raw and isinstance(raw["voice_map"], dict):
        cfg["voice_map"] = {str(k)[:40]: str(v)[:80] for k, v in raw["voice_map"].items()}
    for key in ("extended_duration_sec", "voice_duration_sec", "voice_speed"):
        if key in raw and raw[key] not in (None, ""):
            try:
                cfg[key] = round(float(raw[key]), 2)
            except (TypeError, ValueError):
                pass
    if "voice_speaker_id" in raw and raw["voice_speaker_id"] not in (None, ""):
        try:
            cfg["voice_speaker_id"] = max(0, int(raw["voice_speaker_id"]))
        except (TypeError, ValueError):
            pass
    if "seed" in raw:
        sv = raw["seed"]
        if sv in (None, ""):
            cfg["seed"] = None
        else:
            try:
                iv = int(sv)
                cfg["seed"] = iv if iv >= 0 else None
            except (TypeError, ValueError):
                cfg["seed"] = None
    return cfg


def save_scene_video_config(
    config: Any,
    work: Path,
    short_id: str,
    scene_id: str,
    patch: dict[str, Any],
) -> dict[str, Any]:
    """儲存短篇單幕的 MiniMax 動畫參數設定。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((x for x in plan.get("scenes") or [] if x["id"] == scene_id), None)
    if sc is None:
        raise ShortError("找不到幕次：%s" % scene_id)
    cur = _normalize_video_config(sc.get("video"))
    updated = _normalize_video_config(patch, base=cur)
    sc["video"] = updated
    _save(config, work, meta)
    return {"scene_id": scene_id, "video": updated}


def suggest_scene_motion(scene: dict[str, Any]) -> dict[str, Any]:
    """依單幕劇本（對白／動作線索／R18 狀態／鏡頭標記）產生預設英文動作與運鏡建議。"""
    script = scene.get("script") or []
    is_r18 = str(scene.get("rating") or "all").lower() == "r18"
    cstate = str(scene.get("clothing_state") or "").lower()
    tags_blob = " ".join(
        str(scene.get(k) or "") for k in ("scene_tags", "natural_language", "summary")
    ).lower()
    text_blob = " ".join(str(st.get("text") or "") for st in script if isinstance(st, dict))
    has_dialogue = any(
        isinstance(st, dict) and (st.get("type") == "dialogue" or (st.get("speaker") and st.get("speaker") != "旁白"))
        for st in script
    )
    rhythms = [int(st.get("rhythm") or 0) for st in script if isinstance(st, dict) and str(st.get("rhythm") or "").isdigit()]
    max_rhythm = max(rhythms) if rhythms else 0
    cameras = [str(st.get("camera") or "full").lower() for st in script if isinstance(st, dict)]
    fx_names: set[str] = set()
    for st in script:
        if not isinstance(st, dict) or not st.get("fx"):
            continue
        raw_fx = st["fx"] if isinstance(st["fx"], list) else [st["fx"]]
        for f in raw_fx:
            if isinstance(f, str):
                fx_names.add(f.strip().lower())
            elif isinstance(f, dict) and f.get("type"):
                fx_names.add(str(f["type"]).strip().lower())

    # 動作方向與節奏
    if is_r18 and (max_rhythm >= 2 or cstate == "nude" or any(k in tags_blob for k in ("intimate", "penetration", "sex", "climax"))):
        motion_preset = "forward_back"
        motion_pace = "fast" if max_rhythm >= 3 or "climax" in fx_names else "medium"
        camera_intensity = "handheld" if max_rhythm >= 3 or "shake" in fx_names else "subtle"
    elif any(k in tags_blob for k in ("leaning forward", "lean", "closer", "kiss", "embrace")):
        motion_preset = "lean_in"
        motion_pace = "slow"
        camera_intensity = "subtle"
    else:
        motion_preset = "gentle_idle"
        motion_pace = "slow" if any(k in text_blob for k in ("安靜", "輕輕", "低聲", "微風")) else "medium"
        camera_intensity = "subtle"

    # 主體動作描述（英文）
    actions: list[str] = []
    if any(k in tags_blob for k in ("kiss", "embracing", "embrace")):
        actions.append("leans closer with soft breathing and gentle head tilt")
    elif is_r18 and (cstate in ("nude", "half_nude") or max_rhythm >= 2):
        actions.append("moves rhythmically with natural torso recoil, flushed cheeks, and swaying hair")
    else:
        actions.append("blinks gently with subtle breathing and soft hair movement")
    if has_dialogue:
        actions.append("speaks naturally with subtle lip and expression shifts")
    if "blush" in fx_names or "blush" in tags_blob:
        actions.append("shows a shy warm expression")
    subject_action = ", ".join(actions)

    # 鏡頭運鏡描述（英文）
    if "shake" in fx_names or "zoompunch" in fx_names or "impact" in fx_names:
        camera_note = "subtle handheld micro-shake with gentle responsive push-in"
    elif "face" in cameras:
        camera_note = "the camera pushes in slowly with small amplitude toward the character"
    elif "left" in cameras or "right" in cameras:
        camera_note = "gentle slow camera pan following the interaction"
    else:
        camera_note = "smooth steady framing with very subtle breathing drift"

    return {
        "motion_preset": motion_preset,
        "motion_pace": motion_pace,
        "camera_intensity": camera_intensity,
        "subject_action": subject_action,
        "camera_note": camera_note,
    }


def video_file_path(work: Path, short_id: str, name: str) -> Path:
    """安全取得短篇 videos/ 內的單幕或完整合併影片檔路徑。"""
    clean = str(name or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        raise ShortError("不合法的影片檔名")
    ext = Path(clean).suffix.lstrip(".").lower()
    if ext not in VIDEO_FORMATS:
        raise ShortError("不支援的影片格式：%r" % ext)
    p = short_dir(work, short_id) / VIDEOS_DIR / clean
    if not p.is_file():
        raise ShortError("找不到影片檔案：%s" % clean)
    return p


def list_videos(work: Path, short_id: str) -> list[dict[str, Any]]:
    """列出短篇 videos/ 目錄下所有已產出影片（單幕與完整合併長片，新到舊）。"""
    vdir = short_dir(work, short_id) / VIDEOS_DIR
    if not vdir.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for p in vdir.iterdir():
        if not p.is_file():
            continue
        ext = p.suffix.lstrip(".").lower()
        if ext not in VIDEO_FORMATS:
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        kind = "full" if p.name.startswith("short_full_") else ("scene" if p.name.startswith("scene_") else "video")
        rows.append({
            "name": p.name,
            "format": ext,
            "kind": kind,
            "size_kb": max(1, round(st.st_size / 1024)),
            "mtime": round(st.st_mtime, 1),
        })
    rows.sort(key=lambda r: r["mtime"], reverse=True)
    return rows


def _build_short_scene_prompt(sc: dict[str, Any], vcfg: dict[str, Any]) -> str:
    custom = str(vcfg.get("prompt") or "").strip()
    if custom:
        return custom
    ms = single_scene._build_motion_script(
        motion_preset=vcfg.get("motion_preset", "gentle_idle"),
        motion_pace=vcfg.get("motion_pace", "medium"),
        camera_intensity=vcfg.get("camera_intensity", "subtle"),
        subject_action=vcfg.get("subject_action", ""),
        camera_note=vcfg.get("camera_note", ""),
        sound_note=vcfg.get("sound_note", ""),
        voice_lang=vcfg.get("voice_lang", "Chinese"),
        voice_style=vcfg.get("voice_style", ""),
        voice_note=vcfg.get("voice_note", ""),
        bgm_style=vcfg.get("bgm_style", "none"),
        bgm_tempo=vcfg.get("bgm_tempo", "medium"),
        audio_mode=vcfg.get("audio_mode", "off"),
    )
    motion_desc = single_scene._MOTION_PRESETS[ms["preset"]]
    pace_desc = single_scene._MOTION_PACES[ms["pace"]]
    cam_desc = single_scene._CAMERA_INTENSITIES[ms["camera_intensity"]]
    subj = single_scene._clean_minimax_tags(ms["subject_action"]) if ms["subject_action"] else ""
    cam_note = single_scene._clean_minimax_tags(ms["camera_note"]) if ms["camera_note"] else ""
    voice_text = ms["voice_note"].strip()
    voice_lang_val = ms["voice_lang"]
    voice_style_val = ms["voice_style"].strip()

    lines: list[str] = []
    shot1 = f"[Shot 1] At 00:00.000, starting from <Picture 1>, {cam_desc}."
    if ms["preset"] == "custom" and (subj or cam_note):
        if subj:
            shot1 += f" Subject action ({pace_desc}): {subj}."
        if cam_note:
            shot1 += f" Camera and direction: {cam_note}."
    else:
        shot1 += f" The scene performs {pace_desc} {motion_desc}."
        if subj:
            shot1 += f" Subject action: {subj}."
        if cam_note:
            shot1 += f" Camera and direction: {cam_note}."
    if voice_text:
        delivery = voice_style_val or "in a soft natural voice"
        shot1 += f" (S1) says {delivery}: <d>[{voice_lang_val}] {voice_text}</d>"
    lines.append(shot1)

    nat = str(sc.get("natural_language") or "").strip()
    if nat:
        lines.append(f"scene_context: {nat[:320]}")
    else:
        clean_tags = single_scene._clean_minimax_tags(str(sc.get("scene_tags") or ""))
        if clean_tags:
            lines.append(f"visual_style_and_subject: {clean_tags}")

    aud = ms["audio_mode"]
    sound_note = ms["sound_note"]
    bgm_desc = single_scene._BGM_STYLES[ms["bgm_style"]]
    bgm_tempo_desc = single_scene._BGM_TEMPOS[ms["bgm_tempo"]]
    if aud in ("ambient", "full") or sound_note or bgm_desc:
        if sound_note:
            lines.append(f"overall_soundscape: {sound_note}")
        elif aud == "ambient":
            lines.append("overall_soundscape: quiet room tone with soft cloth rustle.")
        elif aud == "full":
            lines.append("overall_soundscape: natural room tone, soft cloth rustle, subtle breathing.")
        if bgm_desc:
            lines.append(f"non_diegetic_music: {bgm_desc.capitalize()} music at {bgm_tempo_desc}.")
        else:
            lines.append("non_diegetic_music: N/A")
    return "\n".join(lines) + "\n"


def generate_scene_videos(
    config: Any,
    work: Path,
    short_id: str,
    scene_ids: list[str] | None = None,
    *,
    fps: int = 24,
    turbo: bool = True,
    tiled_vae: bool = True,
    steps: int | None = None,
    force: bool = False,
    models: dict[str, Any] | None = None,
    backend: single_scene.MinimaxBackend | None = None,
    should_stop: Callable[[], bool] | None = None,
    on_progress: Callable[[int, int, str, str], None] | None = None,
) -> dict[str, Any]:
    """批次或單幕呼叫 MiniMax H3 產出各幕 MP4（預設靜音 audio_mode='off'、loop_back=False、支援斷點續跑）。"""
    stop_fn = should_stop or (lambda: False)
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    all_scenes = plan.get("scenes") or []
    if not all_scenes:
        raise ShortError("還沒有分鏡計畫")

    folder = short_dir(work, short_id)
    vdir = folder / VIDEOS_DIR
    targets = [
        sc for sc in all_scenes
        if (not scene_ids or sc["id"] in scene_ids) and (folder / f"scene_{sc['id']}.png").is_file()
    ]
    if not targets:
        raise ShortError("找不到已產出底圖的幕次，請先完成步驟 ③ 批次產圖")

    try:
        fps_val = max(16, min(30, int(fps)))
    except (TypeError, ValueError) as exc:
        raise ShortError("FPS 必須是整數") from exc

    runner = backend or single_scene.VendorMinimaxBackend(config.comfyui_base_url)
    turbo_on = bool(turbo)
    try:
        resolved_models = minimax_workflow.resolve_models(runner.object_info(), models, turbo=turbo_on)
    except ValueError as exc:
        raise ShortError(str(exc)) from exc
    mode = str(resolved_models.get("mode") or "ref2va")

    if steps is None or steps == "":
        steps_val = (8 if mode == "fl2va" else 4) if turbo_on else 20
    else:
        try:
            steps_val = int(steps)
        except (TypeError, ValueError) as exc:
            raise ShortError("步數必須是整數") from exc
    if not 1 <= steps_val <= 100:
        raise ShortError("步數需在 1 到 100 之間")

    result: dict[str, Any] = {"generated": [], "skipped": [], "failed": {}, "stopped": False}
    is_batch_all = not scene_ids

    for idx, sc in enumerate(targets, 1):
        sid = sc["id"]
        if stop_fn():
            result["stopped"] = True
            break

        vcfg = _normalize_video_config(sc.get("video"))
        out_name = f"scene_{sid}.mp4"
        out_path = vdir / out_name

        # 斷點續跑：整批執行且未強制重算時，略過已完成且實體檔存在的幕次
        if is_batch_all and not force and vcfg.get("status") == "done" and out_path.is_file() and out_path.stat().st_size > 0:
            result["skipped"].append(sid)
            if on_progress:
                on_progress(idx, len(targets), sid, f"略過已完成幕次 {sid}")
            continue

        if on_progress:
            on_progress(idx, len(targets), sid, f"正在生成第 {idx}/{len(targets)} 幕動態（{sid}）")

        img_path = folder / f"scene_{sid}.png"
        try:
            with Image.open(img_path) as opened:
                src_w, src_h = opened.size
        except Exception as exc:
            vcfg["status"] = "error"
            sc["video"] = vcfg
            _save(config, work, meta)
            result["failed"][sid] = f"讀取底圖失敗：{exc}"
            continue

        dur = float(vcfg.get("duration_sec") or 4)
        total_frames = single_scene._minimax_frame_count(dur, fps_val)
        rec_size = single_scene._minimax_canvas_size(src_w, src_h)
        try:
            w, h = single_scene._resolve_minimax_size(str(vcfg.get("size") or "auto"), rec_size, source_size=(src_w, src_h))
        except single_scene.SingleError as exc:
            vcfg["status"] = "error"
            sc["video"] = vcfg
            _save(config, work, meta)
            result["failed"][sid] = str(exc)
            continue

        seed_val = int(vcfg["seed"]) if isinstance(vcfg.get("seed"), int) and vcfg["seed"] >= 0 else random.randint(1, 2**31 - 1)
        # 若使用者尚未填寫主體動作與自訂 Prompt，自動套用本幕建議，避免整片完全靜止
        if not vcfg.get("prompt") and not vcfg.get("subject_action"):
            suggested = suggest_scene_motion(sc)
            vcfg = _normalize_video_config(suggested, base=vcfg)

        prompt_text = _build_short_scene_prompt(sc, vcfg).strip()
        audio_mode = str(vcfg.get("audio_mode") or "off").strip().lower()
        if audio_mode not in ("off", "ambient", "full"):
            audio_mode = "off"

        try:
            fitted = single_scene._fit_reference_png(img_path.read_bytes(), (w, h))
            uploaded = runner.upload(fitted, f"short_{short_id}_{sid}_{w}x{h}.png")
            wf = minimax_workflow.build_ref2va_workflow(
                prompt=prompt_text,
                ref_images=[uploaded],
                guides=[{"image": uploaded, "frame_idx": 0}],
                width=w,
                height=h,
                total_frames=total_frames,
                fps=fps_val,
                seed=seed_val,
                steps=steps_val,
                ref_image_size="match",
                models=resolved_models,
                turbo=turbo_on,
                tiled_vae=bool(tiled_vae),
                audio_mode=audio_mode,
                filename_prefix=f"video/t2vn_short_{short_id}_{sid}",
            )
            outputs = runner.run_video(wf, stop_fn)
        except JobStopped:
            result["stopped"] = True
            break
        except (single_scene.SingleError, ValueError) as exc:
            vcfg["status"] = "error"
            sc["video"] = vcfg
            _save(config, work, meta)
            result["failed"][sid] = str(exc)
            continue

        if not outputs:
            vcfg["status"] = "error"
            sc["video"] = vcfg
            _save(config, work, meta)
            result["failed"][sid] = "ComfyUI 沒有回傳影片資料"
            continue

        _, video_bytes = outputs[0]
        art_gen._write_bytes(config, out_path, video_bytes)
        vcfg["status"] = "done"
        vcfg["file"] = out_name
        vcfg["seed"] = seed_val
        ext_existing = vdir / f"scene_{sid}_ext.mp4"
        if ext_existing.is_file() and ext_existing.stat().st_size > 0:
            vcfg["needs_reextend"] = True
        sc["video"] = vcfg
        _save(config, work, meta)
        result["generated"].append(sid)

    return result


def extend_scene_video(
    config: Any,
    work: Path,
    short_id: str,
    scene_id: str,
    *,
    mode: str = "pingpong",
    target_sec: float | None = None,
    voice_wav: str | Path | None = None,
    pad_sec: float = 0.5,
    reuse_voice: bool = False,
    gap_sec: float = 0.35,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """方案 1（省 VRAM）：將單幕 4–5 秒底片以 pingpong／loop 延展至指定秒數或語音總長，輸出 scene_<sid>_ext.mp4。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((s for s in (plan.get("scenes") or []) if s.get("id") == scene_id), None)
    if not sc:
        raise ShortError(f"找不到幕次：{scene_id}")

    folder = short_dir(work, short_id)
    vdir = folder / VIDEOS_DIR
    src_mp4 = vdir / f"scene_{scene_id}.mp4"
    if not src_mp4.is_file() or src_mp4.stat().st_size == 0:
        raise ShortError(f"找不到 {scene_id} 的底片 MP4，請先產出本幕 MP4")

    use_voice = Path(voice_wav) if voice_wav and str(voice_wav).strip() else None
    if use_voice is None and reuse_voice:
        cached_wav = vdir / f"scene_{scene_id}_voice.wav"
        if cached_wav.is_file() and cached_wav.stat().st_size > 0:
            use_voice = cached_wav
            target_sec = None
        else:
            lines_dir = vdir / "lines"
            non_empty = [
                ln for ln in (sc.get("script") or [])
                if (str(ln.get("text") or ln.get("line") or "").strip() if isinstance(ln, dict) else str(ln or "").strip())
            ]
            line_files = [lines_dir / f"scene_{scene_id}_{i:02d}.wav" for i in range(1, len(non_empty) + 1)]
            if line_files and all(p.is_file() and p.stat().st_size > 0 for p in line_files):
                combined_wav, _ = _concat_wav_bytes([p.read_bytes() for p in line_files], gap_sec=gap_sec)
                art_gen._write_bytes(config, cached_wav, combined_wav)
                use_voice = cached_wav
                target_sec = None
            else:
                raise ShortError(f"{scene_id} 沒有可重用的既有語音或完整逐句快取，請先執行語音生成")
    if use_voice is None and target_sec is None:
        # 依本幕對白字數估算（約 4 字／秒 + pad_sec）
        script = sc.get("script") or []
        total_chars = sum(
            len(str(st.get("text") or "").replace(" ", "").replace("\n", ""))
            for st in script if isinstance(st, dict)
        )
        if total_chars > 0:
            target_sec = round(max(4.0, total_chars / 4.0 + float(pad_sec)), 2)
        else:
            raise ShortError("請提供目標秒數（target_sec）或語音檔（voice_wav）")

    out_name = f"scene_{scene_id}_ext.mp4"
    out_path = vdir / out_name
    config.assert_writable(out_path)
    if on_progress:
        on_progress(f"正在以 {mode} 延展 {scene_id} 影片")
    try:
        info = video_stitch.extend_video_to_audio(
            src_mp4,
            out_path,
            target_sec=target_sec,
            mode=mode,
            voice_wav=use_voice,
            pad_sec=pad_sec,
        )
    except video_stitch.VideoStitchError as exc:
        raise ShortError(str(exc)) from exc

    vcfg = _normalize_video_config(sc.get("video"))
    vcfg["extended_file"] = out_name
    vcfg["extended_duration_sec"] = info["duration_sec"]
    vcfg["extended_mode"] = info["mode"]
    vcfg["needs_reextend"] = False
    sc["video"] = vcfg
    _save(config, work, meta)

    return {
        "scene_id": scene_id,
        "file": out_name,
        "source_file": src_mp4.name,
        "reused_voice": bool(use_voice is not None and reuse_voice),
        **info,
    }


def audio_file_path(work: Path, short_id: str, name: str) -> Path:
    """安全取得短篇 videos/ 內的單幕 TTS 音檔（.wav/.ogg/.flac/.mp3）。"""
    clean = str(name or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        raise ShortError("不合法的音檔名稱")
    ext = Path(clean).suffix.lstrip(".").lower()
    if ext not in ("wav", "ogg", "flac", "mp3"):
        raise ShortError("不支援的音檔格式：%r" % ext)
    p = short_dir(work, short_id) / VIDEOS_DIR / clean
    if not p.is_file():
        raise ShortError("找不到音檔：%s" % clean)
    return p


def _concat_wav_bytes(wav_chunks: list[bytes], gap_sec: float = 0.35) -> tuple[bytes, float]:
    """將多段 16-bit PCM WAV bytes 依序串接，句間插入靜音；回傳 (合併後 WAV bytes, 總秒數)。"""
    if not wav_chunks:
        raise ShortError("沒有可串接的語音資料")
    params: tuple[int, int, int] | None = None
    frames_out: list[bytes] = []
    total_frames = 0
    for idx, raw in enumerate(wav_chunks):
        with wave.open(io.BytesIO(raw), "rb") as wf:
            cur = (wf.getnchannels(), wf.getsampwidth(), wf.getframerate())
            if params is None:
                params = cur
            elif cur != params:
                raise ShortError("語音取樣率或聲道不一致，無法直接串接")
            data = wf.readframes(wf.getnframes())
            frames_out.append(data)
            total_frames += wf.getnframes()
            if idx < len(wav_chunks) - 1 and gap_sec > 0:
                gap_frames = int(round(params[2] * float(gap_sec)))
                silence = b"\x00" * (gap_frames * params[0] * params[1])
                frames_out.append(silence)
                total_frames += gap_frames
    assert params is not None
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out_wf:
        out_wf.setnchannels(params[0])
        out_wf.setsampwidth(params[1])
        out_wf.setframerate(params[2])
        for chunk in frames_out:
            out_wf.writeframes(chunk)
    duration = round(total_frames / float(params[2]), 2) if params[2] > 0 else 0.0
    return buf.getvalue(), duration


_EDGE_NARRATOR_VOICE = "zh-TW-YunJheNeural"
_EDGE_FEMALE_VOICES = (
    "zh-TW-HsiaoChenNeural",
    "zh-TW-HsiaoYuNeural",
    "zh-CN-XiaoxiaoNeural",
    "zh-CN-XiaoyiNeural",
)
_EDGE_MALE_VOICES = (
    "zh-CN-YunxiNeural",
    "zh-CN-YunjianNeural",
    "zh-TW-YunJheNeural",
)
_FEMALE_HINT_RE = re.compile(r"(女|姐|妹|娘|妃|仙|聖女|少女|少婦|公主|夫人|丫鬟|小姐|阿姨|媽|母)")
_MALE_HINT_RE = re.compile(r"(男|哥|弟|叔|伯|父|王|皇|尊|魔|修|將|爺|少爺|公子|老師|大叔|爸)")


def _infer_speaker_gender(speaker: str, cast_list: list[dict[str, Any]]) -> str:
    """依 plan.cast 或稱呼關鍵字判斷說話者性別：'narrator' / 'female' / 'male' / 'unknown'。"""
    spk = str(speaker or "").strip()
    if not spk or spk in ("旁白", "narrator", "Narrator", "系統"):
        return "narrator"
    for c in cast_list or []:
        if not isinstance(c, dict):
            continue
        if spk in (str(c.get("name") or "").strip(), str(c.get("id") or "").strip()):
            g = str(c.get("gender") or "").strip().lower()
            if g in ("female", "f", "girl", "woman", "女"):
                return "female"
            if g in ("male", "m", "boy", "man", "男"):
                return "male"
    if _FEMALE_HINT_RE.search(spk):
        return "female"
    if _MALE_HINT_RE.search(spk):
        return "male"
    return "unknown"


def _build_edge_voice_map(
    cast_list: list[dict[str, Any]],
    speakers: list[str],
    narrator_voice: str = _EDGE_NARRATOR_VOICE,
) -> dict[str, str]:
    """為整幕的每位說話者固定分配對應性別與角色的 edge-tts 聲線，確保同一角色前後一致。"""
    voice_map: dict[str, str] = {}
    f_idx = 0
    m_idx = 0
    ordered: list[str] = []
    for c in cast_list or []:
        if isinstance(c, dict):
            name = str(c.get("name") or "").strip()
            if name and name not in ordered:
                ordered.append(name)
    for spk in speakers:
        clean = str(spk or "").strip() or "旁白"
        if clean not in ordered:
            ordered.append(clean)
    for spk in ordered:
        gender = _infer_speaker_gender(spk, cast_list)
        if gender == "narrator":
            voice_map[spk] = narrator_voice
        elif gender == "female":
            voice_map[spk] = _EDGE_FEMALE_VOICES[f_idx % len(_EDGE_FEMALE_VOICES)]
            f_idx += 1
        elif gender == "male":
            voice_map[spk] = _EDGE_MALE_VOICES[m_idx % len(_EDGE_MALE_VOICES)]
            m_idx += 1
        else:
            voice_map[spk] = narrator_voice
    return voice_map


def _edge_rate_str(speed: float) -> str:
    pct = int(round((float(speed) - 1.0) * 100))
    pct = max(-50, min(100, pct))
    return f"{pct:+d}%"


def _synthesize_edge_line_wav(text: str, voice: str, rate_str: str, ffmpeg_exe: str) -> bytes:
    """呼叫 edge-tts 合成單句 MP3，再用 ffmpeg 轉成統一 24kHz 單聲道 16-bit PCM WAV bytes。"""
    import asyncio
    import subprocess
    import tempfile

    try:
        import edge_tts
    except ImportError as exc:
        raise ShortError("找不到 edge-tts 套件，請先在專案 venv 執行 pip install edge-tts") from exc

    async def _save(out_mp3: str) -> None:
        comm = edge_tts.Communicate(text=text, voice=voice, rate=rate_str)
        await comm.save(out_mp3)

    with tempfile.TemporaryDirectory() as td:
        mp3_path = Path(td) / "line.mp3"
        wav_path = Path(td) / "line.wav"
        try:
            asyncio.run(_save(str(mp3_path)))
        except Exception as exc:
            raise ShortError(f"edge-tts 合成失敗（{voice}）：{exc}") from exc
        if not mp3_path.is_file() or mp3_path.stat().st_size == 0:
            raise ShortError(f"edge-tts 未回傳音訊（{voice}）")
        cmd = [
            ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(mp3_path),
            "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le",
            str(wav_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        if proc.returncode != 0 or not wav_path.is_file() or wav_path.stat().st_size == 0:
            raise ShortError(f"ffmpeg 轉檔 WAV 失敗：{proc.stderr[:200]}")
        return wav_path.read_bytes()


_MOSS_NARRATOR_INSTRUCTION = ("旁白", "沉穩溫柔的中文男聲旁白，說書感自然，語調有起伏，停頓清晰")
_MOSS_FEMALE_INSTRUCTIONS = (
    ("清冷女聲", "清冷溫柔的年輕女性聲線，吐字清晰，帶有微妙情感起伏"),
    ("明亮少女", "活潑明亮的少女聲線，自然生動，情緒表達豐富"),
    ("成熟御姐", "成熟柔和的御姐女聲，低沉有磁性，娓娓道來"),
)
_MOSS_MALE_INSTRUCTIONS = (
    ("磁性男聲", "低沉磁性的年輕男性聲線，語氣自然沉著，帶有情感張力"),
    ("溫潤青年", "溫潤平和的青年男聲，吐字清晰自然"),
    ("沉穩大叔", "粗獷低啞的中年男聲，氣勢沉穩"),
)


def _speaker_seed(speaker: str) -> int:
    import hashlib

    digest = hashlib.sha256(str(speaker or "旁白").encode("utf-8")).hexdigest()
    return int(digest[:7], 16) % (2**31 - 1)


def _build_moss_voice_map(
    cast_list: list[dict[str, Any]],
    speakers: list[str],
) -> dict[str, tuple[str, str]]:
    """回傳 {speaker: (short_label, instruction)}，依角色性別自動分配且前後固定一致。"""
    voice_map: dict[str, tuple[str, str]] = {}
    f_idx = 0
    m_idx = 0
    ordered: list[str] = []
    for c in cast_list or []:
        if isinstance(c, dict):
            name = str(c.get("name") or "").strip()
            if name and name not in ordered:
                ordered.append(name)
    for spk in speakers:
        clean = str(spk or "").strip() or "旁白"
        if clean not in ordered:
            ordered.append(clean)
    for spk in ordered:
        gender = _infer_speaker_gender(spk, cast_list)
        if gender == "narrator":
            voice_map[spk] = _MOSS_NARRATOR_INSTRUCTION
        elif gender == "female":
            voice_map[spk] = _MOSS_FEMALE_INSTRUCTIONS[f_idx % len(_MOSS_FEMALE_INSTRUCTIONS)]
            f_idx += 1
        elif gender == "male":
            voice_map[spk] = _MOSS_MALE_INSTRUCTIONS[m_idx % len(_MOSS_MALE_INSTRUCTIONS)]
            m_idx += 1
        else:
            voice_map[spk] = _MOSS_NARRATOR_INSTRUCTION
    return voice_map


def _split_tts_clauses(text: str, max_chars: int = 28) -> list[str]:
    """將過長的中文台詞依標點符號切分成較短子句，避免 MOSS-TTS 在約 209 frames（~16.7s）處提前截斷；並避免切出過短尾巴造成念白拖慢。"""
    clean = str(text or "").strip()
    if len(clean) <= max_chars:
        return [clean] if clean else []
    parts = re.split(r"([。！？；，、])", clean)
    raw_clauses: list[str] = []
    i = 0
    while i < len(parts):
        seg = parts[i].strip()
        punct = parts[i + 1] if i + 1 < len(parts) else ""
        if seg or punct:
            raw_clauses.append(seg + punct)
        i += 2
    merged: list[str] = []
    buf = ""
    for c in raw_clauses:
        if not buf:
            buf = c
        elif len(buf) + len(c) <= max_chars:
            buf += c
        else:
            merged.append(buf)
            buf = c
    if buf:
        if merged and len(buf) <= 8 and len(merged[-1]) + len(buf) <= max_chars + 10:
            merged[-1] += buf
        else:
            merged.append(buf)
    return merged or [clean]


VOICE_REFS_DIR = "voice_refs"
_VOICE_REF_EXTS = (".flac", ".wav", ".ogg", ".mp3", ".m4a")
_VOICE_REF_ALIASES: dict[str, tuple[str, ...]] = dict([
    ("旁白", ("narrator", "pangbai", "旁白")),
    ("narrator", ("narrator", "pangbai", "旁白")),
    ("魔修", ("moxiu", "demon_cultivator", "魔修")),
    ("魔將", ("mojiang", "demon_general", "魔將")),
])


def _find_voice_ref(work: Path, folder: Path, speaker: str) -> Path | None:
    """依序在單篇 videos/refs/ 與共用 short/voice_refs/ 尋找該角色的參考音檔。"""
    spk = str(speaker or "").strip()
    if not spk:
        return None
    names = list(_VOICE_REF_ALIASES.get(spk, (spk,)))
    if spk not in names:
        names.append(spk)
    dirs = [folder / VIDEOS_DIR / "refs", work / SHORT_DIR / VOICE_REFS_DIR]
    for d in dirs:
        if not d.is_dir():
            continue
        for stem in names:
            for ext in _VOICE_REF_EXTS:
                cand = d / f"{stem}{ext}"
                if cand.is_file() and cand.stat().st_size > 0:
                    return cand
    return None


def list_voice_refs(work: Path, short_id: str) -> list[dict[str, Any]]:
    """列出單篇與共用的角色參考音檔。"""
    folder = short_dir(work, short_id)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for scope, d in (("short", folder / VIDEOS_DIR / "refs"), ("shared", work / SHORT_DIR / VOICE_REFS_DIR)):
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if p.is_file() and p.suffix.lower() in _VOICE_REF_EXTS and p.stem not in seen:
                seen.add(p.stem)
                found.append({"speaker": p.stem, "file": p.name, "scope": scope, "size_kb": max(1, round(p.stat().st_size / 1024))})
    return found


def save_voice_ref(config: Any, work: Path, short_id: str, speaker: str, filename: str, data: bytes, *, shared: bool = False) -> dict[str, Any]:
    """儲存角色參考音檔到 videos/refs/（或共用 short/voice_refs/）。"""
    spk = re.sub(r'[\\/:*?"<>|]+', "_", str(speaker or "").strip())
    if not spk:
        spk = re.sub(r'[\\/:*?"<>|]+', "_", Path(str(filename or "ref")).stem.strip())
    if not spk:
        raise ShortError("無法辨識參考音名稱")
    ext = Path(str(filename or "")).suffix.lower()
    if ext not in _VOICE_REF_EXTS:
        raise ShortError(f"不支援的參考音格式：{ext or '(無副檔名)'}")
    if not data:
        raise ShortError("參考音檔案是空的")
    folder = short_dir(work, short_id)
    target_dir = (work / SHORT_DIR / VOICE_REFS_DIR) if shared else (folder / VIDEOS_DIR / "refs")
    out_path = target_dir / f"{spk}{ext}"
    art_gen._write_bytes(config, out_path, data)
    return {"speaker": spk, "file": out_path.name, "scope": "shared" if shared else "short", "size_kb": max(1, round(len(data) / 1024))}


COSYVOICE3_WORKFLOW_PATH = Path(__file__).resolve().parents[1] / "workflows" / "cosyvoice3_clone_api.json"


def voice_ref_file_path(work: Path, short_id: str, filename: str) -> Path:
    """安全取得單篇 videos/refs/ 或共用 short/voice_refs/ 中的參考音路徑。"""
    name = str(filename or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        raise ShortError("無效的參考音檔名")
    ext = Path(name).suffix.lower()
    if ext not in _VOICE_REF_EXTS:
        raise ShortError(f"不支援的參考音格式：{ext or '(無副檔名)'}")
    folder = short_dir(work, short_id)
    for d in (folder / VIDEOS_DIR / "refs", work / SHORT_DIR / VOICE_REFS_DIR):
        cand = d / name
        if cand.is_file():
            return cand
    raise ShortError(f"找不到參考音檔：{name}")


def _resolve_ref_by_name(work: Path, folder: Path, ref_file: str) -> Path | None:
    name = str(ref_file or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    for d in (folder / VIDEOS_DIR / "refs", work / SHORT_DIR / VOICE_REFS_DIR):
        cand = d / name
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


def build_voice_roster(work: Path, short_id: str) -> dict[str, Any]:
    """比照 VN page_voice.js：自動掃描全篇所有幕次的說話角色，回傳角色聲線清單與共用參考音庫。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    folder = short_dir(work, short_id)
    cast_list = plan.get("cast") or []
    saved_cast = plan.get("voice_cast") if isinstance(plan.get("voice_cast"), dict) else {}
    library = list_voice_refs(work, short_id)

    stats: dict[str, dict[str, Any]] = {}
    for sc in plan.get("scenes") or []:
        sid = str(sc.get("id") or "")
        for ln in sc.get("script") or []:
            if isinstance(ln, dict):
                spk = str(ln.get("speaker") or "旁白").strip() or "旁白"
                txt = str(ln.get("text") or ln.get("line") or "").strip()
            else:
                spk = "旁白"
                txt = str(ln or "").strip()
            if not txt:
                continue
            entry = stats.get(spk)
            if entry is None:
                entry = {"speaker": spk, "line_count": 0, "scenes": []}
                stats[spk] = entry
            entry["line_count"] += 1
            if sid and sid not in entry["scenes"]:
                entry["scenes"].append(sid)

    roster: list[dict[str, Any]] = []
    for spk, info in stats.items():
        saved = saved_cast.get(spk) if isinstance(saved_cast.get(spk), dict) else {}
        saved_ref = str(saved.get("ref_file") or "").strip()
        resolved = _resolve_ref_by_name(work, folder, saved_ref) if saved_ref else None
        if resolved is None:
            resolved = _find_voice_ref(work, folder, spk)
        try:
            spd = max(0.5, min(2.0, float(saved.get("speed") if saved.get("speed") not in (None, "") else 1.0)))
        except (TypeError, ValueError):
            spd = 1.0
        if spk == "旁白":
            gender = "narrator"
        else:
            gender = _infer_speaker_gender(spk, cast_list)
        roster.append({
            "speaker": spk,
            "gender": gender,
            "line_count": info["line_count"],
            "scenes": info["scenes"],
            "ref_file": resolved.name if resolved is not None else "",
            "saved_ref_file": saved_ref,
            "speed": round(spd, 2),
            "status": "bound" if resolved is not None else "missing",
        })
    return {
        "roster": roster,
        "voice_library": library,
        "voice_cast": saved_cast,
    }


def save_voice_cast(config: Any, work: Path, short_id: str, cast_map: dict[str, Any]) -> dict[str, Any]:
    """將全篇角色參考音與語速綁定寫入 short.json 的 plan.voice_cast。"""
    meta = load(work, short_id)
    plan = meta.get("plan")
    if not isinstance(plan, dict):
        raise ShortError("尚未產生分鏡")
    cleaned: dict[str, dict[str, Any]] = {}
    if isinstance(cast_map, dict):
        for raw_spk, cfg in cast_map.items():
            spk = str(raw_spk or "").strip()
            if not spk or not isinstance(cfg, dict):
                continue
            ref_file = str(cfg.get("ref_file") or "").strip()
            if ref_file and ("/" in ref_file or "\\" in ref_file or ".." in ref_file):
                raise ShortError(f"無效的參考音檔名：{ref_file}")
            try:
                spd = max(0.5, min(2.0, float(cfg.get("speed") if cfg.get("speed") not in (None, "") else 1.0)))
            except (TypeError, ValueError):
                spd = 1.0
            cleaned[spk] = {"ref_file": ref_file, "speed": round(spd, 2)}
    plan["voice_cast"] = cleaned
    _save(config, work, meta)
    return build_voice_roster(work, short_id)


def fill_cosyvoice3_clone(
    template: dict[str, Any],
    *,
    text: str,
    reference_audio: str,
    speed: float = 1.0,
    seed: int = 42,
    filename_prefix: str = "voice/short/line",
    audio_format: str = "flac",
) -> dict[str, Any]:
    """填入 ComfyUI FL CosyVoice3 Zero-Shot 工作流模板參數。"""
    import copy

    wf = copy.deepcopy(template)
    for node in wf.values():
        if not isinstance(node, dict):
            continue
        ct = node.get("class_type")
        inp = node.setdefault("inputs", {})
        if ct == "LoadAudio":
            inp["audio"] = reference_audio
        elif ct == "FL_CosyVoice3_ZeroShot":
            inp["text"] = str(text or "").strip()
            inp["speed"] = max(0.5, min(2.0, float(speed)))
            inp["seed"] = int(seed)
            inp["text_frontend"] = True
        elif ct == "SaveAudioAdvanced":
            inp["filename_prefix"] = filename_prefix
            inp["format"] = audio_format
    return wf


def _audio_bytes_to_wav_24k(audio_bytes: bytes, suffix: str, ffmpeg_exe: str) -> bytes:
    import subprocess
    import tempfile

    ext = suffix if suffix.startswith(".") else f".{suffix or 'flac'}"
    with tempfile.TemporaryDirectory() as td:
        src_path = Path(td) / f"line{ext}"
        wav_path = Path(td) / "line.wav"
        src_path.write_bytes(audio_bytes)
        cmd = [
            ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(src_path),
            "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le",
            str(wav_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        if proc.returncode != 0 or not wav_path.is_file() or wav_path.stat().st_size == 0:
            raise ShortError(f"ffmpeg 轉檔 WAV 失敗：{proc.stderr[:200]}")
        return wav_path.read_bytes()


def generate_scene_tts_and_extend(
    config: Any,
    work: Path,
    short_id: str,
    scene_id: str,
    *,
    engine: str = "cosyvoice3",
    speaker_id: int = 0,
    speed: float = 1.0,
    model_dir: str | Path | None = None,
    mode: str = "pingpong",
    pad_sec: float = 0.5,
    gap_sec: float = 0.35,
    tts: Any | None = None,
    edge_synth: Callable[[str, str, str], bytes] | None = None,
    cosyvoice3_backend: Any | None = None,
    should_stop: Callable[[], bool] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """一鍵將單幕 script 全部台詞合成為單一 .wav（預設 CosyVoice 3 鎖聲線＋穩語速，另支援 edge-tts 或本機 Sherpa-TTS），若已有底片 MP4 則自動 pingpong/loop 延展並混音。"""
    stop_fn = should_stop or (lambda: False)
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((s for s in (plan.get("scenes") or []) if s.get("id") == scene_id), None)
    if not sc:
        raise ShortError(f"找不到幕次：{scene_id}")

    entries: list[tuple[str, str]] = []
    for ln in sc.get("script") or []:
        if isinstance(ln, dict):
            spk = str(ln.get("speaker") or "旁白").strip() or "旁白"
            txt = str(ln.get("text") or ln.get("line") or "").strip()
        else:
            spk = "旁白"
            txt = str(ln or "").strip()
        if txt:
            entries.append((spk, txt))
    if not entries:
        raise ShortError(f"{scene_id} 沒有可合成的台詞")

    eng_name = str(engine or "cosyvoice3").strip().lower()
    if eng_name not in ("cosyvoice3", "edge_tts", "sherpa"):
        eng_name = "cosyvoice3"

    spk_id = max(0, int(speaker_id))
    try:
        speed_val = max(sherpa_tts.MIN_SPEED, min(sherpa_tts.MAX_SPEED, float(speed)))
    except (TypeError, ValueError) as exc:
        raise ShortError("語速必須是數字") from exc

    wav_chunks: list[bytes] = []
    total = len(entries)
    assigned_map: dict[str, str] = {}
    folder = short_dir(work, short_id)

    if eng_name == "cosyvoice3":
        backend = cosyvoice3_backend or voice_gen.VendorTtsBackend(config.comfyui_base_url)
        try:
            ffmpeg_exe = video_stitch.find_ffmpeg()
        except video_stitch.VideoStitchError as exc:
            raise ShortError(str(exc)) from exc
        if not COSYVOICE3_WORKFLOW_PATH.is_file():
            raise ShortError(f"找不到 CosyVoice 3 工作流模板：{COSYVOICE3_WORKFLOW_PATH.name}")
        cv_tpl = json.loads(COSYVOICE3_WORKFLOW_PATH.read_text(encoding="utf-8"))

        saved_cast = plan.get("voice_cast") if isinstance(plan.get("voice_cast"), dict) else {}
        library = list_voice_refs(work, short_id)
        fallback_ref = _resolve_ref_by_name(work, folder, library[0]["file"]) if library else None
        ref_files: dict[str, Path] = {}
        spk_speeds: dict[str, float] = {}
        for spk in dict.fromkeys(s for s, _ in entries):
            saved = saved_cast.get(spk) if isinstance(saved_cast.get(spk), dict) else {}
            saved_ref = str(saved.get("ref_file") or "").strip()
            rp = _resolve_ref_by_name(work, folder, saved_ref) if saved_ref else None
            if rp is None:
                rp = _find_voice_ref(work, folder, spk)
            if rp is None:
                rp = fallback_ref
            if rp is None:
                raise ShortError(f"共用參考音庫目前是空的，請先在「全篇角色聲線表」上傳至少一個 .flac / .wav 參考音（缺角色：{spk}）")
            ref_files[spk] = rp
            try:
                spk_speeds[spk] = max(0.5, min(2.0, float(saved.get("speed") if saved.get("speed") not in (None, "") else speed_val)))
            except (TypeError, ValueError):
                spk_speeds[spk] = speed_val
            assigned_map[spk] = rp.stem

        uploaded_refs: dict[str, str] = {}
        for idx, (spk, txt) in enumerate(entries, 1):
            if stop_fn():
                raise JobStopped("stopped")
            ref_path = ref_files[spk]
            use_speed = spk_speeds[spk]
            if on_progress:
                on_progress(f"CosyVoice 3 第 {idx}/{total} 句（{spk} → {ref_path.stem}，{use_speed}x）")
            if spk not in uploaded_refs:
                up_name = voice_workflow.reference_filename(short_id, spk, ref_path)
                uploaded_refs[spk] = backend.upload_reference(ref_path, up_name)
            wf = fill_cosyvoice3_clone(
                cv_tpl,
                text=txt,
                reference_audio=uploaded_refs[spk],
                speed=use_speed,
                seed=_speaker_seed(spk),
                filename_prefix=f"voice/short/{short_id}/{scene_id}_{idx:02d}",
                audio_format="flac",
            )
            try:
                files = backend.run(wf, stop_fn)
            except (voice_gen.VoiceFailure, voice_gen.VoiceGenError) as exc:
                raise ShortError(f"CosyVoice 3 合成失敗（第 {idx} 句）：{exc}") from exc
            if not files:
                raise ShortError(f"CosyVoice 3 未回傳音訊（第 {idx} 句）")
            suffix, data = files[0]
            wav_chunks.append(_audio_bytes_to_wav_24k(data, suffix, ffmpeg_exe))
    elif eng_name == "edge_tts":
        cast_list = plan.get("cast") or []
        voice_map = _build_edge_voice_map(cast_list, [s for s, _ in entries])
        assigned_map = {s: voice_map[s] for s in dict.fromkeys(s for s, _ in entries)}
        rate_str = _edge_rate_str(speed_val)
        if edge_synth is not None:
            synth_fn = edge_synth
        else:
            try:
                ffmpeg_exe = video_stitch.find_ffmpeg()
            except video_stitch.VideoStitchError as exc:
                raise ShortError(str(exc)) from exc
            synth_fn = lambda txt, v, r: _synthesize_edge_line_wav(txt, v, r, ffmpeg_exe)
        for idx, (spk, txt) in enumerate(entries, 1):
            voice = voice_map.get(spk, _EDGE_NARRATOR_VOICE)
            if on_progress:
                on_progress(f"edge-tts 第 {idx}/{total} 句（{spk} → {voice}）")
            wav_chunks.append(synth_fn(txt, voice, rate_str))
    else:
        sherpa_engine = tts or sherpa_tts.SherpaTts(model_dir)
        for idx, (spk, txt) in enumerate(entries, 1):
            if on_progress:
                on_progress(f"Sherpa-TTS 第 {idx}/{total} 句（{scene_id}）")
            try:
                wav_chunks.append(sherpa_engine.wav_bytes(txt, speaker_id=spk_id, speed=speed_val))
            except sherpa_tts.SherpaTtsError as exc:
                raise ShortError(f"TTS 合成失敗（第 {idx} 句）：{exc}") from exc

    combined_wav, wav_dur = _concat_wav_bytes(wav_chunks, gap_sec=gap_sec)
    folder = short_dir(work, short_id)
    vdir = folder / VIDEOS_DIR
    lines_dir = vdir / "lines"
    lines_dir.mkdir(parents=True, exist_ok=True)
    for idx, chunk in enumerate(wav_chunks, 1):
        art_gen._write_bytes(config, lines_dir / f"scene_{scene_id}_{idx:02d}.wav", chunk)
    wav_name = f"scene_{scene_id}_voice.wav"
    wav_path = vdir / wav_name
    art_gen._write_bytes(config, wav_path, combined_wav)

    try:
        probed_dur = video_stitch.probe_audio_duration(wav_path)
        if probed_dur > 0:
            wav_dur = round(probed_dur, 2)
    except Exception:
        pass

    vcfg = _normalize_video_config(sc.get("video"))
    vcfg["voice_file"] = wav_name
    vcfg["voice_engine"] = eng_name
    vcfg["voice_duration_sec"] = wav_dur
    vcfg["voice_speaker_id"] = spk_id
    vcfg["voice_speed"] = round(speed_val, 2)
    if assigned_map:
        vcfg["voice_map"] = assigned_map
    sc["video"] = vcfg
    _save(config, work, meta)

    src_mp4 = vdir / f"scene_{scene_id}.mp4"
    if src_mp4.is_file() and src_mp4.stat().st_size > 0:
        if on_progress:
            on_progress(f"語音完成（{wav_dur}s），正在以 {mode} 延展底片並混音")
        ext_info = extend_scene_video(
            config,
            work,
            short_id,
            scene_id,
            mode=mode,
            voice_wav=wav_path,
            pad_sec=pad_sec,
            on_progress=on_progress,
        )
        return {
            "scene_id": scene_id,
            "voice_file": wav_name,
            "voice_engine": eng_name,
            "voice_map": assigned_map,
            "voice_duration_sec": wav_dur,
            "line_count": total,
            "extended": True,
            **ext_info,
        }

    return {
        "scene_id": scene_id,
        "voice_file": wav_name,
        "voice_engine": eng_name,
        "voice_map": assigned_map,
        "voice_duration_sec": wav_dur,
        "line_count": total,
        "extended": False,
        "message": f"已生成 {total} 句語音（{wav_dur}s）；請先產出本幕底片 MP4，再按「延展本幕底片」完成對齊混音",
    }


def generate_all_scenes_tts_and_extend(
    config: Any,
    work: Path,
    short_id: str,
    *,
    engine: str = "cosyvoice3",
    speaker_id: int = 0,
    speed: float = 1.0,
    model_dir: str | Path | None = None,
    mode: str = "pingpong",
    pad_sec: float = 0.5,
    gap_sec: float = 0.35,
    force: bool = False,
    should_stop: Callable[[], bool] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """一鍵依序將全篇所有有台詞的幕次合成語音（預設 CosyVoice 3），有底片 MP4 者同步延展混音。"""
    stop_fn = should_stop or (lambda: False)
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    scenes = list(plan.get("scenes") or [])
    if not scenes:
        raise ShortError("還沒有分鏡計畫")

    folder = short_dir(work, short_id)
    vdir = folder / VIDEOS_DIR
    results: list[dict[str, Any]] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []
    total = len(scenes)

    for idx, sc in enumerate(scenes, 1):
        if stop_fn():
            break
        sid = str(sc.get("id") or "").strip()
        if not sid:
            continue
        has_lines = any(
            (str(ln.get("text") or ln.get("line") or "").strip() if isinstance(ln, dict) else str(ln or "").strip())
            for ln in (sc.get("script") or [])
        )
        if not has_lines:
            skipped.append(sid)
            continue
        ext_mp4 = vdir / f"scene_{sid}_ext.mp4"
        raw_wav = vdir / f"scene_{sid}_voice.wav"
        if not force and ((ext_mp4.is_file() and ext_mp4.stat().st_size > 0) or (raw_wav.is_file() and raw_wav.stat().st_size > 0 and not (vdir / f"scene_{sid}.mp4").is_file())):
            skipped.append(sid)
            if on_progress:
                on_progress(f"[{idx}/{total}] {sid} 已有語音，跳過")
            continue
        if on_progress:
            on_progress(f"[{idx}/{total}] 正在生成 {sid} 語音（{engine}）…")
        try:
            r = generate_scene_tts_and_extend(
                config,
                work,
                short_id,
                sid,
                engine=engine,
                speaker_id=speaker_id,
                speed=speed,
                model_dir=model_dir,
                mode=mode,
                pad_sec=pad_sec,
                gap_sec=gap_sec,
                should_stop=stop_fn,
                on_progress=(lambda msg, _s=sid, _i=idx: on_progress(f"[{_i}/{total}] {_s}：{msg}")) if on_progress else None,
            )
            results.append({"scene_id": sid, "extended": bool(r.get("extended")), "wav_duration": r.get("wav_duration")})
        except Exception as exc:
            failed.append({"scene_id": sid, "error": str(exc)})
            if on_progress:
                on_progress(f"[{idx}/{total}] {sid} 失敗：{exc}")

    return {
        "total": total,
        "done_count": len(results),
        "skipped_count": len(skipped),
        "failed_count": len(failed),
        "results": results,
        "skipped": skipped,
        "failed": failed,
        "message": f"全篇語音完成：生成 {len(results)} 幕、跳過 {len(skipped)} 幕" + (f"、失敗 {len(failed)} 幕" if failed else ""),
    }


def list_scene_voice_lines(work: Path, short_id: str, scene_id: str) -> dict[str, Any]:
    """列出單幕所有台詞與對應的單句快取音檔狀態。"""
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((s for s in (plan.get("scenes") or []) if s.get("id") == scene_id), None)
    if not sc:
        raise ShortError(f"找不到幕次：{scene_id}")
    folder = short_dir(work, short_id)
    lines_dir = folder / VIDEOS_DIR / "lines"
    items: list[dict[str, Any]] = []
    idx = 0
    for ln in sc.get("script") or []:
        if isinstance(ln, dict):
            spk = str(ln.get("speaker") or "旁白").strip() or "旁白"
            txt = str(ln.get("text") or ln.get("line") or "").strip()
        else:
            spk = "旁白"
            txt = str(ln or "").strip()
        if not txt:
            continue
        idx += 1
        p = lines_dir / f"scene_{scene_id}_{idx:02d}.wav"
        exists = p.is_file() and p.stat().st_size > 0
        items.append({
            "index": idx,
            "speaker": spk,
            "text": txt,
            "cached": exists,
            "size_kb": round(p.stat().st_size / 1024, 1) if exists else 0,
        })
    return {"scene_id": scene_id, "lines": items, "cached_count": sum(1 for x in items if x["cached"]), "total": len(items)}


def regenerate_scene_voice_line(
    config: Any,
    work: Path,
    short_id: str,
    scene_id: str,
    line_index: int,
    *,
    mode: str = "pingpong",
    pad_sec: float = 0.5,
    gap_sec: float = 0.35,
    speed: float | None = None,
    seed_offset: int | None = None,
    cosyvoice3_backend: Any | None = None,
    should_stop: Callable[[], bool] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """針對單幕內的某一句重新用 CosyVoice 3 合成，更新單句快取後重接整幕語音與混音 MP4。"""
    import random

    stop_fn = should_stop or (lambda: False)
    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    sc = next((s for s in (plan.get("scenes") or []) if s.get("id") == scene_id), None)
    if not sc:
        raise ShortError(f"找不到幕次：{scene_id}")

    entries: list[tuple[str, str]] = []
    for ln in sc.get("script") or []:
        if isinstance(ln, dict):
            spk = str(ln.get("speaker") or "旁白").strip() or "旁白"
            txt = str(ln.get("text") or ln.get("line") or "").strip()
        else:
            spk = "旁白"
            txt = str(ln or "").strip()
        if txt:
            entries.append((spk, txt))
    if not (1 <= int(line_index) <= len(entries)):
        raise ShortError(f"台詞編號超出範圍：{line_index}（共 {len(entries)} 句）")

    folder = short_dir(work, short_id)
    vdir = folder / VIDEOS_DIR
    lines_dir = vdir / "lines"
    missing = [i for i in range(1, len(entries) + 1) if i != int(line_index) and not (lines_dir / f"scene_{scene_id}_{i:02d}.wav").is_file()]
    if missing:
        raise ShortError(f"尚未建立其他句的快取（缺少第 {', '.join(str(x) for x in missing[:5])} 句），請先跑一次本幕完整語音生成。")

    spk, txt = entries[int(line_index) - 1]
    saved_cast = plan.get("voice_cast") if isinstance(plan.get("voice_cast"), dict) else {}
    saved = saved_cast.get(spk) if isinstance(saved_cast.get(spk), dict) else {}
    saved_ref = str(saved.get("ref_file") or "").strip()
    ref_path = _resolve_ref_by_name(work, folder, saved_ref) if saved_ref else None
    if ref_path is None:
        ref_path = _find_voice_ref(work, folder, spk)
    if ref_path is None:
        lib = list_voice_refs(work, short_id)
        ref_path = _resolve_ref_by_name(work, folder, lib[0]["file"]) if lib else None
    if ref_path is None:
        raise ShortError(f"找不到 {spk} 的參考音檔，請先至「全篇角色聲線表」設定。")

    use_speed = float(speed if speed not in (None, "") else (saved.get("speed") if saved.get("speed") not in (None, "") else 1.0))
    use_speed = max(0.5, min(2.0, use_speed))
    offset = int(seed_offset) if seed_offset is not None else random.randint(1, 99999)
    seed = _speaker_seed(spk) + offset

    if on_progress:
        on_progress(f"重算 {scene_id} 第 {line_index} 句（{spk} → {ref_path.stem}，seed={seed}）")

    backend = cosyvoice3_backend or voice_gen.VendorTtsBackend(config.comfyui_base_url)
    ffmpeg_exe = video_stitch.find_ffmpeg()
    cv_tpl = json.loads(COSYVOICE3_WORKFLOW_PATH.read_text(encoding="utf-8"))
    up_name = voice_workflow.reference_filename(short_id, spk, ref_path)
    uploaded = backend.upload_reference(ref_path, up_name)
    wf = fill_cosyvoice3_clone(
        cv_tpl,
        text=txt,
        reference_audio=uploaded,
        speed=use_speed,
        seed=seed,
        filename_prefix=f"voice/short/{short_id}/{scene_id}_{int(line_index):02d}_re",
        audio_format="flac",
    )
    files = backend.run(wf, stop_fn)
    if not files:
        raise ShortError(f"CosyVoice 3 未回傳音訊（第 {line_index} 句）")
    suffix, data = files[0]
    new_chunk = _audio_bytes_to_wav_24k(data, suffix, ffmpeg_exe)
    lines_dir.mkdir(parents=True, exist_ok=True)
    art_gen._write_bytes(config, lines_dir / f"scene_{scene_id}_{int(line_index):02d}.wav", new_chunk)

    wav_chunks = [(lines_dir / f"scene_{scene_id}_{i:02d}.wav").read_bytes() for i in range(1, len(entries) + 1)]
    combined_wav, wav_dur = _concat_wav_bytes(wav_chunks, gap_sec=gap_sec)
    wav_name = f"scene_{scene_id}_voice.wav"
    wav_path = vdir / wav_name
    art_gen._write_bytes(config, wav_path, combined_wav)
    try:
        probed_dur = video_stitch.probe_audio_duration(wav_path)
        if probed_dur > 0:
            wav_dur = round(probed_dur, 2)
    except Exception:
        pass

    vcfg = _normalize_video_config(sc.get("video"))
    vcfg["voice_file"] = wav_name
    vcfg["voice_duration_sec"] = wav_dur
    sc["video"] = vcfg
    _save(config, work, meta)

    src_mp4 = vdir / f"scene_{scene_id}.mp4"
    extended = False
    if src_mp4.is_file() and src_mp4.stat().st_size > 0:
        if on_progress:
            on_progress(f"單句已重算，重新延展混音 {scene_id}（{wav_dur}s）")
        extend_scene_video(config, work, short_id, scene_id, mode=mode, voice_wav=wav_path, pad_sec=pad_sec, on_progress=on_progress)
        extended = True

    return {
        "scene_id": scene_id,
        "line_index": int(line_index),
        "seed": seed,
        "voice_file": wav_name,
        "voice_duration_sec": wav_dur,
        "extended": extended,
        "message": f"已重算第 {line_index} 句並重接 {scene_id} 語音（{wav_dur}s）" + ("，已重新延展混音" if extended else ""),
    }


def concat_short_video(
    config: Any,
    work: Path,
    short_id: str,
    *,
    scene_ids: list[str] | None = None,
    transition: str = "crossfade",
    crossfade_sec: float = 0.35,
    target_size: str = "auto",
    fps: int = 24,
    voice_wav: str | Path | None = None,
    bgm_audio: str | Path | None = None,
    bgm_volume: float = 0.25,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """依劇本順序收集所有已產出的單幕 MP4（優先採用已延展的 _ext.mp4），串接成單一完整短片。"""
    import subprocess

    meta = load(work, short_id)
    plan = meta.get("plan") or {}
    scenes = plan.get("scenes") or []
    if not scenes:
        raise ShortError("還沒有分鏡計畫")

    folder = short_dir(work, short_id)
    vdir = folder / VIDEOS_DIR
    clips: list[Path] = []
    used_ids: list[str] = []
    stale_scenes: list[str] = []
    for sc in scenes:
        sid = sc["id"]
        if scene_ids and sid not in scene_ids:
            continue
        p_ext = vdir / f"scene_{sid}_ext.mp4"
        p = vdir / f"scene_{sid}.mp4"
        chosen = p_ext if (p_ext.is_file() and p_ext.stat().st_size > 0) else p
        if chosen.is_file() and chosen.stat().st_size > 0:
            clips.append(chosen)
            used_ids.append(sid)
            if bool((sc.get("video") or {}).get("needs_reextend")):
                stale_scenes.append(sid)
    if len(clips) < 2:
        raise ShortError("至少需要 2 幕已產出 MP4 才能合併完整短片（目前：%d 幕）" % len(clips))

    trans = str(transition or "crossfade").strip().lower()
    if trans not in video_stitch.CONCAT_MODES:
        raise ShortError("轉場模式只支援 crossfade 或 cut：%r" % transition)
    try:
        fade_val = float(crossfade_sec)
    except (TypeError, ValueError) as exc:
        raise ShortError("轉場秒數必須是數字") from exc
    try:
        fps_val = max(16, min(60, int(fps)))
    except (TypeError, ValueError) as exc:
        raise ShortError("FPS 必須是整數") from exc

    size_pair: tuple[int, int] | None = None
    size_spec = str(target_size or "auto").strip().lower()
    if size_spec and size_spec != "auto":
        if "x" not in size_spec:
            raise ShortError("解析度格式應為 auto 或 寬x高：%r" % target_size)
        try:
            tw, th = (int(x.strip()) for x in size_spec.split("x", 1))
        except ValueError as exc:
            raise ShortError("解析度格式錯誤：%r" % target_size) from exc
        size_pair = (tw, th)

    ts = int(time.time())
    out_name = f"short_full_{len(clips)}scenes_{ts}.mp4"
    out_path = vdir / out_name
    config.assert_writable(out_path)

    has_audio_mux = bool((voice_wav and str(voice_wav).strip()) or (bgm_audio and str(bgm_audio).strip()))
    concat_target = (vdir / f"_tmp_concat_{ts}.mp4") if has_audio_mux else out_path
    if has_audio_mux:
        config.assert_writable(concat_target)

    if on_progress:
        on_progress(f"合併 {len(clips)} 幕影片（{trans}）")
    try:
        info = video_stitch.concat_videos(
            clips,
            concat_target,
            mode=trans,
            crossfade_sec=fade_val,
            target_size=size_pair,
            fps=fps_val,
        )
    except video_stitch.VideoStitchError as exc:
        raise ShortError(str(exc)) from exc

    if has_audio_mux:
        if on_progress:
            on_progress("疊加音軌（配音／BGM）")
        try:
            exe = video_stitch.find_ffmpeg()
            mux_cmd = video_stitch.build_mux_audio_cmd(
                concat_target,
                out_path,
                voice_wav=voice_wav,
                bgm_audio=bgm_audio,
                bgm_volume=float(bgm_volume),
                video_has_audio=bool(info.get("has_audio")),
                ffmpeg=exe,
            )
            proc = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=300, check=False)
            if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
                detail = video_stitch._stderr_summary(proc.stderr) or f"exit={proc.returncode}"
                raise ShortError(f"混音疊加失敗：{detail}")
        except (video_stitch.VideoStitchError, ValueError) as exc:
            raise ShortError(str(exc)) from exc
        finally:
            if concat_target.is_file():
                try:
                    concat_target.unlink()
                except OSError:
                    pass

    meta["full_video"] = out_path.name
    _save(config, work, meta)
    return {
        "file": out_path.name,
        "format": "mp4",
        "scenes": used_ids,
        "clip_count": len(clips),
        "transition": trans,
        "crossfade_sec": info.get("crossfade_sec", 0.0),
        "width": info.get("width", 0),
        "height": info.get("height", 0),
        "fps": fps_val,
        "duration_sec": info.get("duration_sec", 0.0),
        "size_kb": max(1, round(out_path.stat().st_size / 1024)),
        "muxed_audio": has_audio_mux,
        "stale_scenes": stale_scenes,
    }
