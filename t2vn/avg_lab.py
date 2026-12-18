"""視覺實驗室「圖文差分 AVG」（實驗功能）：單張圖或一段文字 → 差分計畫＋劇本 → 單檔 AVG HTML。

仿 Novel Studio 的圖文短篇（picwrite）：讀圖片內嵌的 prompt（或使用者輸入的文字），
由 LLM 寫出劇本與差分計畫；LLM 不可用或回傳不合格時退回規則版（只有劇本與特效，沒有差分）。
差分圖用局部重繪（只改框內，其餘像素不動），結果存成整張圖，交給 ``t2vn_cg`` 自動裁成差分圖層。

產出在 ``works/<book_id>/avg/<avg_id>/``：``source.png``、``avg.json``、``diff_*.png``、``scene.json``、``avg.html``
（含成人向差分時另有 ``avg_r18.html``，一般向 HTML 完全不含那些圖）。不影響正式匯出。
渲染與封裝在專案根目錄的 ``t2vn_cg``。
"""
from __future__ import annotations

import io
import json
import random
import re
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageChops, ImageFilter

from . import art_gen, visual_lab
from .errors import JobStopped, T2vnError

AVG_DIR = "avg"
META_NAME = "avg.json"
HTML_NAME = "avg.html"
HTML_R18_NAME = "avg_r18.html"
GROUPS = {"expression": "表情", "stage": "姿勢", "state": "狀態"}
RATINGS = ("all", "r18")
MAX_DIFFS = 6
MAX_STEPS = 12
WORK_SIZE = 1024
_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_FILE_RE = re.compile(r"^[a-z][a-z0-9_]*/(source\.png|diff_[a-z][a-z0-9_]*\.png|subject_mask\.png|actor_(?:weapon|foe)_mask\.png|subject_main\.png|pose_[a-z][a-z0-9_]*\.png|closeup_[a-z][a-z0-9_]*\.png)$")
_JSON_FENCE = re.compile(r"^```(?:json)?|```$", re.M)


class AvgError(T2vnError):
    """圖文差分 AVG 的錯誤（訊息直接給人看）。"""


def _cg() -> tuple[Any, Any]:
    try:
        from t2vn_cg import auto_scene, cg_core
    except ImportError as exc:  # pragma: no cover
        raise AvgError("找不到 t2vn_cg 套件（專案根目錄下）") from exc
    return auto_scene, cg_core


def avg_dir(work: Path, avg_id: str) -> Path:
    if not _ID_RE.match(avg_id or ""):
        raise AvgError("AVG id 不合法：%r" % avg_id)
    return work / AVG_DIR / avg_id


def avg_file(work: Path, rel: str) -> Path:
    """網頁要顯示的圖，只准 ``<id>/source.png`` 與 ``<id>/diff_*.png``。"""
    if not _FILE_RE.match(rel or "") or not (work / AVG_DIR / rel).is_file():
        raise AvgError("image not found")
    return work / AVG_DIR / rel


def load(work: Path, avg_id: str) -> dict[str, Any]:
    path = avg_dir(work, avg_id) / META_NAME
    if not path.is_file():
        raise AvgError("找不到這個 AVG：%s" % avg_id)
    return json.loads(path.read_text(encoding="utf-8"))


def _save(config: Any, work: Path, meta: dict[str, Any]) -> None:
    art_gen._write_json(config, avg_dir(work, meta["id"]) / META_NAME, meta)


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def overview(work: Path) -> dict[str, Any]:
    items = []
    root = work / AVG_DIR
    for folder in sorted(root.iterdir()) if root.is_dir() else []:
        path = folder / META_NAME
        if not path.is_file():
            continue
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        built = meta.get("built") or {}
        items.append({"id": meta["id"], "title": meta.get("title") or meta["id"], "mode": meta.get("mode"),
                      "has_image": (folder / "source.png").is_file(), "genre": (meta.get("info") or {}).get("label"),
                      "planned": bool(meta.get("plan")), "plan_source": (meta.get("plan") or {}).get("source"),
                      "diffs": len((meta.get("plan") or {}).get("diffs") or []), "html": bool(built.get("html"))})
    return {"items": items, "groups": GROUPS, "ratings": list(RATINGS)}


# ───────────────────────── 光效區域（機器人的感應器、眼燈；不用 AI 重繪，用特效） ─────────────────────────

MAX_SPOTS = 3
MAX_SPOT_AREA = 0.2
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def accent_spots(image: Image.Image, count: int = MAX_SPOTS) -> list[dict[str, Any]]:
    """找「和周圍顏色特別不同」的小區域（發光的感應器、眼燈、槍口、飾品）。只用 numpy，粗略，使用者可以在圖上調整。"""
    scale = 96 / max(image.size)
    small = image.convert("RGB").resize((max(8, round(image.width * scale)), max(8, round(image.height * scale))), Image.BILINEAR)
    a = np.asarray(small, dtype=np.float32)
    h, w, _ = a.shape
    r = max(3, int(min(h, w) * 0.08))
    pad = np.pad(a, ((r, r), (r, r), (0, 0)), mode="edge")
    integral = np.pad(pad.cumsum(0).cumsum(1), ((1, 0), (1, 0), (0, 0)))
    size = 2 * r + 1
    surround = (integral[size:size + h, size:size + w] - integral[:h, size:size + w] - integral[size:size + h, :w] + integral[:h, :w]) / (size * size)
    diff = np.sqrt(((a - surround) ** 2).sum(-1))
    mx, mn = a.max(-1), a.min(-1)
    sat, val = (mx - mn) / (mx + 1.0), mx / 255.0
    score = diff * (0.4 + 0.6 * sat) * (0.5 + 0.5 * val)
    peak0 = float(score.max())
    spots: list[dict[str, Any]] = []
    work = score.copy()
    yy, xx = np.mgrid[0:h, 0:w]
    for _ in range(count):
        peak = float(work.max())
        if peak < peak0 * 0.35 or peak < 18:
            break
        y, x = np.unravel_index(int(work.argmax()), work.shape)
        near = (work > peak * 0.5) & ((yy - y) ** 2 + (xx - x) ** 2 <= (min(h, w) * 0.12) ** 2)
        ys, xs = np.nonzero(near)
        x0, x1, y0, y1 = xs.min() / w, (xs.max() + 1) / w, ys.min() / h, (ys.max() + 1) / h
        px, py = 0.015, 0.015
        box = [max(0.0, x0 - px), max(0.0, y0 - py), min(1.0, x1 + px), min(1.0, y1 + py)]
        if (box[2] - box[0]) * (box[3] - box[1]) > MAX_SPOT_AREA:
            work[(yy - y) ** 2 + (xx - x) ** 2 <= (min(h, w) * 0.15) ** 2] = 0
            continue
        weights = score[near][:, None]
        color = (a[near] * weights).sum(0) / max(1.0, float(weights.sum()))
        color = color * (255.0 / max(1.0, float(color.max())))
        spots.append({"id": f"spot{len(spots) + 1}", "label": f"光點{len(spots) + 1}", "box": [round(float(v), 4) for v in box],
                      "color": "#%02x%02x%02x" % tuple(int(min(255, max(0, c))) for c in color)})
        work[(yy - y) ** 2 + (xx - x) ** 2 <= (min(h, w) * 0.15) ** 2] = 0
    return spots


def _clean_spots(raw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or len(out) >= MAX_SPOTS:
            continue
        sid, box = str(item.get("id") or "").strip().lower(), _box(item.get("box"))
        if not _ID_RE.match(sid) or box is None or any(sid == o["id"] for o in out):
            continue
        if (box[2] - box[0]) * (box[3] - box[1]) > MAX_SPOT_AREA:
            continue
        color = str(item.get("color") or "")
        out.append({"id": sid, "label": str(item.get("label") or sid)[:20], "box": box, "color": color if _HEX.match(color) else "#5affdc"})
    return out


# ───────────────────────── 建立 ─────────────────────────


def _unique_id(work: Path, name: str) -> str:
    _, cg = _cg()
    base = cg.safe_id(name or "avg", "avg")
    candidate, n = base, 2
    while (work / AVG_DIR / candidate).exists():
        candidate, n = f"{base}_{n}", n + 1
    return candidate


def create(config: Any, work: Path, *, name: str = "", image: bytes | None = None, text: str = "") -> dict[str, Any]:
    """單張圖（可附文字）或純文字。圖片裡的 prompt 優先，文字當補充；兩者都沒有就報錯。"""
    text = (text or "").strip()
    if not image and not text:
        raise AvgError("請提供一張圖片或一段文字描述")
    auto, _ = _cg()
    meta_prompt = {"positive": "", "negative": "", "settings": ""}
    size: list[int] | None = None
    avg_id = _unique_id(work, name or ("avg" if image else "text"))
    if image:
        try:
            opened = Image.open(io.BytesIO(image))
            opened.load()
        except Exception as exc:
            raise AvgError("圖片讀不進來：%s" % exc) from exc
        meta_prompt = auto.split_parameters(str(opened.info.get("parameters") or ""))
        rgb = opened.convert("RGB")
        size = [rgb.width, rgb.height]
        art_gen._write_bytes(config, avg_dir(work, avg_id) / "source.png", _png(rgb))
    positive = meta_prompt["positive"] or text
    info = auto.classify(positive, text if meta_prompt["positive"] else "", allow_adult=bool(getattr(config, "adult_mode", False)))
    info = {k: info[k] for k in ("genre", "track", "label", "mood", "particle", "fx", "mods")}
    meta = {"id": avg_id, "title": name or avg_id, "mode": "image" if image else "text", "created": int(time.time()),
            "size": size, "text": text, "prompt": meta_prompt, "info": info, "plan": None, "built": None,
            "spots": accent_spots(rgb) if image else []}
    _save(config, work, meta)
    return meta


# ───────────────────────── 劇本與差分計畫 ─────────────────────────

SYSTEM_PROMPT = (
    "你是視覺小說（AVG）的演出企劃。根據一張動作類插圖的提示詞（或使用者的文字描述），寫出短篇演出劇本與差分計畫。"
    "只輸出一個 JSON 物件，不要任何其他文字。文字一律使用繁體中文（台灣用語）。不要編造圖片裡沒有的重要設定。"
    "你看不到圖片，只看得到提示詞，所以不知道人物在畫面哪裡、什麼姿勢；差分的 box 只是大略猜測，之後使用者會用滑鼠校正。"
)


def _enums() -> dict[str, list[str]]:
    auto, cg = _cg()
    return {"moods": list(cg.MOOD_IDS), "particles": list(cg.PARTICLE_IDS), "fx": list(cg.ACTION_FX_IDS)}


def build_messages(meta: dict[str, Any], rating: str = "all", with_diffs: bool = True) -> list[dict[str, str]]:
    en = _enums()
    prompt = meta.get("prompt") or {}
    positive = (prompt.get("positive") or meta.get("text") or "")[:1800]
    size = meta.get("size") or [0, 0]
    cams = ["full"] + (["upper", "lower"] if size and size[1] >= size[0] else ["left", "right"])
    spec = {
        "mood": "氣氛，從 %s 選一個" % "/".join(en["moods"]),
        "particle": "粒子，從 %s 選一個" % "/".join(en["particles"]),
        "image_prompt": "（只有純文字輸入才需要）給 Anima 模型的英文提示詞：Danbooru 標籤，逗號分隔",
        "aspect": "portrait 或 landscape",
        "script": "%d 到 %d 步。每步 {speaker, text, camera, mood?, particle?, fx?, set?, talk?, closeup?}。"
                  "camera 從 %s 選；fx 從 %s 選，可為字串、{type,x,y,angle}（x,y 為 0..1 畫面座標）或陣列；"
                  "光效 glow（發光脈動）、flare（閃光）、tint（變色）、aura（蓄力氣場）、snuff（熄滅，例如菸頭、燈火）、frost（結霜）、burn（燃燒）"
                  "要寫 {type, spot}，spot 必須是「光效區域」裡的 id，位置與顏色由程式帶入；"
                  "進階特效可加參數 dir（left/right/up/down）、color（%s）、power（0.3–2）、n（次數）、dur（秒）、text（擬聲字或技名，最多 %d 字）、"
                  "to（定位點 id，彈道終點）。選用原則：一段劇情最多 2 到 3 個重點才用強特效，不要每步都放；"
                  "斬擊用 slash，要有方向性的氣刃用 wave（dir 寫往哪邊飛），收刀後對手才倒用 delayed_cut，連斬用 multislash，突刺用 pierce；"
                  "命中重擊用 impact＋hitstop（定格）＋zoompunch，終結技才用 impactframe、chroma、radialblur；速度感用 motionblur 或 speedlines；"
                  "地面衝擊用 shockwave，牆或玻璃用 crack，艦隊／機器人用 tracer、shield、chain，雷電火焰用 lightning、flame；"
                  "擬聲字 onomato（ドン！ガキン！）與必殺技橫幅 banner 只放在最重的一擊；氣氛用 vignette、letterbox、focus、mono、tilt；"
                  "物件狀態（菸熄滅、燈滅、結冰、著火）不要做差分，改用 snuff／frost／burn 指到光效區域；"
                  "set 是 {群組id: 差分id 或 [差分id…]}，只能用 diffs 裡定義的差分；talk 為說話中。"
                  % (4, 8, "/".join(cams), "/".join(en["fx"]), "/".join(FX_COLORS), FX_TEXT_MAX),
        "diffs": "最多 %d 個差分，每個 {id（英文小寫底線）, group（expression/stage/state）, label（中文）, "
                 "box（[x0,y0,x1,y1] 0..1，框住只需要改的區域）, prompt（英文標籤，描述這個區域改成什麼）, "
                 "strength（0.4–0.55）, rating（all 或 r18）}。差分是「局部重繪」：只適合眼睛、嘴這類很小的變化（表情差分的 box 面積不得超過整張圖的 8%%）；"
                 "物件狀態（例如菸熄滅、刀收進鞘）、全身、背景、姿勢、整件衣服重繪都做不到，不要做差分，改用特效或 closeups。prompt 只描述這個小區域改成什麼（例如 closed eyes, smile），不要寫整張圖的內容。"
                 "沒有把握就給空陣列。" % MAX_DIFFS,
        "closeups": "0 到 %d 個「表情特寫」，每個 {id（英文小寫底線）, label（中文）, view（%s）, emotion（%s）, mood（%s；calm 平靜、"
                    "tense 緊張、inner 內心獨白、glare 瞪視／冷眼、shock 衝擊）, size（small/medium/large）, side（auto/left/right）, "
                    "extra（可省略，英文標籤補充細節）}。情緒轉折、台詞重點用特寫，不要用 diffs 重畫臉；特寫是另外生成的一張臉部特寫圖，"
                    "不要寫座標與型式（程式決定）。script 的步驟用 closeup 欄位寫 id 來顯示，沒寫就不顯示。"
                    % (MAX_CLOSEUPS, "/".join(CLOSEUP_VIEWS),
                       "/".join(k for k in CLOSEUP_EMOTIONS if rating == "r18" or k not in CLOSEUP_ADULT_EMOTIONS),
                       "/".join(CLOSEUP_MOODS)),
    }
    user = {
        "image_prompt": positive,
        "extra_description": meta.get("text") or "",
        "genre_label": meta.get("info", {}).get("label"),
        "fx_spots": [{"id": sp["id"], "box": sp["box"], "color": sp["color"]} for sp in (meta.get("spots") or [])],
        "genre_notes": ("主體是機器人／機械，不是人：差分只能改機械部位（感應器或眼燈發光、裝甲板、武器、噴口火花），"
                     "不要寫 face、eyes、expression、smile 這類人臉用語，group 不要用 expression。"
                     if meta.get("info", {}).get("genre") in NONHUMAN_GENRES else ""),
        "image_size": size,
        "allow_adult_diffs": rating == "r18",
        "diffs_policy": "使用者不要差分：diffs 一律給空陣列，script 的步驟不要寫 set，改用特效與 closeups 表現。" if not with_diffs else "",
        "output_format": spec,
    }
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]


def _parse_json(text: str) -> dict[str, Any]:
    t = _JSON_FENCE.sub("", text or "").strip()
    try:
        value = json.loads(t)
    except ValueError:
        a, b = t.find("{"), t.rfind("}")
        if a < 0 or b <= a:
            raise AvgError("模型沒有回傳 JSON")
        try:
            value = json.loads(t[a:b + 1])
        except ValueError as exc:
            raise AvgError("模型回傳的 JSON 格式錯誤：%s" % exc) from exc
    if not isinstance(value, dict):
        raise AvgError("模型回傳的不是 JSON 物件")
    return value


MAX_BOX_AREA = 0.30      # 局部重繪的框超過整張圖的 30% 就等於整張重畫，結果會跟底圖對不上
# 各群組的上限：表情只動眼口（很小）；狀態（菸、刀鞘…）重繪做不好，框大了連臉都會被改掉
MAX_BOX_AREA_BY_GROUP = {"expression": 0.08, "stage": 0.15, "state": 0.06}
GROUP_ADVICE = {"expression": "情緒轉折請改用「表情特寫」（closeups）", "stage": "姿勢請改用主體位移", "state": "物件狀態請改用特效或區域調色"}
MAX_STRENGTH = 0.6


def _box(raw: Any) -> list[float] | None:
    try:
        x0, y0, x1, y1 = [min(1.0, max(0.0, float(v))) for v in raw]
    except (TypeError, ValueError):
        return None
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    if x1 - x0 < 0.004 or y1 - y0 < 0.004:       # 全身圖裡的眼睛、嘴可以非常小
        return None
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


MOVE_PRESETS = ("lunge", "recoil", "retreat", "slash_down", "slash_up", "hit", "jump", "raise", "swing_down", "swing_up", "thrust", "reset")
AUTO_MOVE = {"slash": "slash_down", "muzzle": "recoil", "impact": "hit", "explosion": "hit", "wave": "slash_down", "multislash": "slash_down", "pierce": "thrust"}
ACTOR_IDS = ("main", "weapon", "foe")                 # 主體、武器（跟著主體動、另有擺動）、對手
SFX_IDS = ("slash", "clang", "gun", "hit", "boom", "beam", "whoosh", "step")
SFX_FROM_FX = {"slash": "slash", "muzzle": "gun", "impact": "hit", "explosion": "boom", "beam": "beam", "wave": "whoosh", "pierce": "slash",
               "impactframe": "hit", "shockwave": "hit", "crack": "hit", "tracer": "gun", "shield": "clang", "lightning": "beam"}   # delayed_cut／multislash／chain 由引擎自己配音
ANCHOR_IDS = ("tip", "muzzle", "hit")                 # 特效定位點：刀尖、槍口、命中點（圖上座標）
ANCHOR_FOR_FX = {"slash": "tip", "muzzle": "muzzle", "impact": "hit", "explosion": "hit", "beam": "muzzle",
                 "wave": "tip", "delayed_cut": "hit", "multislash": "hit", "pierce": "tip", "impactframe": "hit", "shockwave": "hit",
                 "crack": "hit", "chain": "hit", "radialblur": "hit", "tracer": "muzzle", "shield": "hit", "lightning": "hit", "flame": "hit"}
FX_COLORS = ("white", "red", "blue", "cyan", "gold", "green", "purple", "orange")
FX_DIRS = ("left", "right", "up", "down")
FX_TEXT_MAX = 10
MAX_ANCHORS = 6


def _clean_anchors(raw: Any) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    if isinstance(raw, dict):
        for key, pt in raw.items():
            if isinstance(key, str) and _ID_RE.match(key) and isinstance(pt, (list, tuple)) and len(pt) == 2 \
                    and all(isinstance(v, (int, float)) for v in pt) and len(out) < MAX_ANCHORS:
                out[key] = [round(min(1.0, max(0.0, float(pt[0]))), 4), round(min(1.0, max(0.0, float(pt[1]))), 4)]
    return out


def _clean_move(raw: Any) -> Any:
    """劇本的 move：預設動作名稱，或 {dx,dy,rot,scale,dur,dir,back}（數字夾在安全範圍）。"""
    if isinstance(raw, str):
        return raw if raw in MOVE_PRESETS else None
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    if raw.get("preset") in MOVE_PRESETS:
        out["preset"] = raw["preset"]
    for key, lo, hi in (("dx", -0.4, 0.4), ("dy", -0.4, 0.4), ("rot", -45, 45), ("scale", 0.7, 1.5), ("dur", 0.1, 3.0)):
        if isinstance(raw.get(key), (int, float)):
            out[key] = round(min(hi, max(lo, float(raw[key]))), 3)
    if raw.get("dir") == -1:
        out["dir"] = -1
    if raw.get("back"):
        out["back"] = True
    return out or None


def _fx_list(raw: Any, valid: set[str]) -> list[Any]:
    out: list[Any] = []
    for item in raw if isinstance(raw, list) else [raw]:
        if isinstance(item, str) and item in valid:
            out.append(item)
        elif isinstance(item, dict) and item.get("type") in valid:
            clean: dict[str, Any] = {"type": item["type"]}
            if isinstance(item.get("spot"), str) and _ID_RE.match(item["spot"]):
                clean["spot"] = item["spot"]
            if isinstance(item.get("anchor"), str) and _ID_RE.match(item["anchor"]):
                clean["anchor"] = item["anchor"]
            for key in ("x", "y", "angle"):
                if isinstance(item.get(key), (int, float)):
                    clean[key] = round(float(item[key]) if key == "angle" else min(1.0, max(0.0, float(item[key]))), 3)
            if isinstance(item.get("to"), str) and _ID_RE.match(item["to"]):
                clean["to"] = item["to"]
            if item.get("dir") in FX_DIRS:
                clean["dir"] = item["dir"]
            if item.get("color") in FX_COLORS:
                clean["color"] = item["color"]
            if isinstance(item.get("text"), str):
                text = re.sub(r"[\x00-\x1f<>]", "", item["text"]).strip()[:FX_TEXT_MAX]
                if text:
                    clean["text"] = text
            for key, lo, hi, nd in (("n", 1, 6, 0), ("dur", 0.15, 5.0, 2), ("power", 0.3, 2.0, 2), ("delay", 0.1, 2.0, 2)):
                val = item.get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    clean[key] = int(min(hi, max(lo, val))) if key == "n" else round(min(hi, max(lo, float(val))), nd)
            out.append(clean)
    return out


def validate_plan(raw: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """把模型回傳的東西收斂成合格的計畫：不認得的選項丟掉、框座標夾住、差分引用不存在的就略過。"""
    en = _enums()
    size = meta.get("size") or [1, 1]
    portrait = not size or size[1] >= size[0]
    cams = {"full", *({"upper", "lower"} if portrait else {"left", "right"})}
    info = meta.get("info") or {}
    plan: dict[str, Any] = {
        "source": "llm", "genre": info.get("genre"),
        "mood": raw.get("mood") if raw.get("mood") in en["moods"] else info.get("mood"),
        "particle": raw.get("particle") if raw.get("particle") in en["particles"] else info.get("particle"),
        "image_prompt": str(raw.get("image_prompt") or "").strip()[:1500],
        "aspect": raw.get("aspect") if raw.get("aspect") in ("portrait", "landscape") else ("portrait" if portrait else "landscape"),
        "diffs": [], "script": [],
    }
    plan["closeups"] = _clean_closeups(raw.get("closeups"))
    closeup_ids_in_plan = {c["id"] for c in plan["closeups"]}
    seen: set[str] = set()
    dropped: list[str] = []
    for d in raw.get("diffs") or []:
        if not isinstance(d, dict) or len(plan["diffs"]) >= MAX_DIFFS:
            continue
        did, box = str(d.get("id") or "").strip().lower(), _box(d.get("box"))
        if not _ID_RE.match(did) or did in seen or d.get("group") not in GROUPS or box is None or not str(d.get("prompt") or "").strip():
            continue
        if d.get("group") == "expression" and info.get("genre") in NONHUMAN_GENRES:
            dropped.append(f"{did}：機器人沒有表情，不用 AI 重繪（會長出人臉），請改用光效（光暈、閃光、變色）")
            continue
        area = (box[2] - box[0]) * (box[3] - box[1])
        limit = min(MAX_BOX_AREA, MAX_BOX_AREA_BY_GROUP.get(d.get("group"), MAX_BOX_AREA))
        if area > limit:
            dropped.append(f"{did}：框佔整張圖 {round(area * 100)}%，超過 {round(limit * 100)}%，局部重繪做不到，已略過（{GROUP_ADVICE.get(d.get('group'), '')}）")
            continue
        seen.add(did)
        try:
            strength = min(MAX_STRENGTH, max(0.3, float(d.get("strength", 0.5))))
        except (TypeError, ValueError):
            strength = 0.5
        plan["diffs"].append({"id": did, "group": d["group"], "label": str(d.get("label") or did)[:20], "box": box,
                              "prompt": str(d["prompt"]).strip()[:300], "strength": strength,
                              "rating": d.get("rating") if d.get("rating") in RATINGS else "all"})
    plan["dropped"] = dropped
    plan["boxes_confirmed"] = False
    plan["spots"] = _clean_spots(raw.get("spots") if "spots" in raw else meta.get("spots"))
    plan["anchors"] = _clean_anchors(raw.get("anchors"))
    by_group = {d["id"]: d["group"] for d in plan["diffs"]}
    valid_fx = set(en["fx"])
    for step in raw.get("script") or []:
        if not isinstance(step, dict) or len(plan["script"]) >= MAX_STEPS:
            continue
        text = str(step.get("text") or "").strip()
        if not text:
            continue
        out: dict[str, Any] = {"speaker": str(step.get("speaker") or "旁白")[:12], "text": text[:240],
                               "camera": step.get("camera") if step.get("camera") in cams else "full",
                               "talk": bool(step.get("talk"))}
        if step.get("mood") in en["moods"]:
            out["mood"] = step["mood"]
        if step.get("particle") in en["particles"]:
            out["particle"] = step["particle"]
        fx = _fx_list(step.get("fx"), valid_fx)
        if fx:
            out["fx"] = fx if len(fx) > 1 else fx[0]
        move = _clean_move(step.get("move"))
        if move:
            out["move"] = move
        if isinstance(step.get("pose"), str) and _ID_RE.match(step["pose"]):
            out["pose"] = step["pose"]
        if step.get("closeup") in closeup_ids_in_plan:
            out["closeup"] = step["closeup"]
        moves = {a: m for a, v in (step.get("moves") or {}).items() if a in ACTOR_IDS and (m := _clean_move(v))} if isinstance(step.get("moves"), dict) else {}
        if moves:
            out["moves"] = moves
        poses = {a: v for a, v in (step.get("poses") or {}).items() if a in ACTOR_IDS and isinstance(v, str) and _ID_RE.match(v)} if isinstance(step.get("poses"), dict) else {}
        if poses:
            out["poses"] = poses
        sfx = [x for x in (step.get("sfx") if isinstance(step.get("sfx"), list) else [step.get("sfx")]) if x in SFX_IDS]
        if sfx:
            out["sfx"] = sfx if len(sfx) > 1 else sfx[0]
        chosen = step.get("set")
        if isinstance(chosen, dict):
            clean: dict[str, Any] = {}
            for group, value in chosen.items():
                ids = [v for v in (value if isinstance(value, list) else [value]) if by_group.get(v) == group]
                if ids:
                    clean[group] = ids
            if clean:
                out["set"] = clean
        plan["script"].append(out)
    if len(plan["script"]) < 2:
        raise AvgError("模型給的劇本太短（至少 2 步）")
    _check_region_fx(plan)
    return plan


# ───────────────────────── 表情特寫小分鏡（closeups） ─────────────────────────
# 不在原圖上重繪臉，而是另外生成一張臉的特寫，在畫面上浮出一個小框（像漫畫的特寫格）。型式與位置由規則決定，AI 只給意圖。

CLOSEUP_VIEWS = {"front": "front view, looking at viewer", "side": "from side, profile", "down": "from above, looking down, head tilted down",
                 "up": "from below, looking up"}
CLOSEUP_EMOTIONS = {
    "calm": ("平靜", "calm expression, neutral"), "smile": ("微笑", "gentle smile"), "smug": ("得意", "smirk, half-closed eyes, confident"),
    "angry": ("憤怒", "angry, furrowed brow, clenched teeth"), "cold": ("冷眼", "cold stare, narrowed eyes, expressionless"),
    "sad": ("悲傷", "sad, teary eyes, downcast"), "surprised": ("驚訝", "surprised, wide eyes, open mouth"),
    "embarrassed": ("害羞", "embarrassed, blush, looking away"), "tired": ("疲憊", "tired, half-closed eyes, sigh"),
    "serious": ("認真", "serious, sharp eyes, determined"),
    # 成人向專屬特寫表情（僅 adult_mode／r18 時顯示與開放）
    "shy_blush": ("潮紅閃避", "heavy blush, shy, flushed face, watery eyes, looking away, biting lip"),
    "endure": ("忍耐咬唇", "enduring, biting lip, furrowed brow, heavy blush, trembling, sweat, teary eyes"),
    "dazed": ("迷離微醺", "dazed, half-closed eyes, unfocused eyes, flushed face, parted lips, heavy breathing, blush"),
    "rolling_eyes": ("翻白眼／失神", "rolling eyes, ahegao, heavy blush, open mouth, saliva, teary eyes, overwhelmed, ecstatic"),
    "tongue_out": ("吐舌陶醉", "ahegao, tongue out, half-closed eyes, heart-shaped pupils, heavy blush, drooling, ecstatic"),
    "afterglow": ("餘韻喘息", "afterglow, exhausted, half-closed eyes, flushed face, sweat, parted lips, gentle tears"),
}
CLOSEUP_ADULT_EMOTIONS = frozenset({"shy_blush", "endure", "dazed", "rolling_eyes", "tongue_out", "afterglow"})
CLOSEUP_STYLES = ("corner", "slant", "round", "band", "full")
CLOSEUP_MOODS = {"calm": "corner", "tense": "slant", "inner": "round", "glare": "band", "shock": "full"}   # 氣氛 → 預設型式
CLOSEUP_SIZES = {"small": 0.26, "medium": 0.34, "large": 0.46}
CLOSEUP_SIDES = ("auto", "left", "right")
MAX_CLOSEUPS = 6


def _clean_closeups(raw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or len(out) >= MAX_CLOSEUPS:
            continue
        cid = str(item.get("id") or "").strip().lower()
        if not _ID_RE.match(cid) or cid in seen or item.get("emotion") not in CLOSEUP_EMOTIONS:
            continue
        seen.add(cid)
        clean: dict[str, Any] = {
            "id": cid, "label": str(item.get("label") or CLOSEUP_EMOTIONS[item["emotion"]][0])[:20],
            "view": item.get("view") if item.get("view") in CLOSEUP_VIEWS else "front", "emotion": item["emotion"],
            "extra": str(item.get("extra") or "").strip()[:200],
            "mood": item.get("mood") if item.get("mood") in CLOSEUP_MOODS else "calm",
            "size": item.get("size") if item.get("size") in CLOSEUP_SIZES else "medium",
            "side": item.get("side") if item.get("side") in CLOSEUP_SIDES else "auto",
        }
        if item.get("style") in CLOSEUP_STYLES:          # 使用者手動指定的型式（不填就依 mood）
            clean["style"] = item["style"]
        pos = item.get("pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in pos):
            clean["pos"] = [round(min(1.0, max(0.0, float(v))), 3) for v in pos]     # 使用者手動拖的位置（畫面座標 0..1）
        out.append(clean)
    return out


def _face_center(meta: dict[str, Any], folder: Path) -> tuple[float, float] | None:
    """大略的臉位置（圖上座標 0..1），只用來讓特寫框避開：優先用表情差分的框，其次用主體遮罩的上緣。"""
    boxes = [d["box"] for d in (meta.get("plan") or {}).get("diffs") or [] if d.get("group") == "expression" and d.get("box")]
    if boxes:
        return (sum((b[0] + b[2]) / 2 for b in boxes) / len(boxes), sum((b[1] + b[3]) / 2 for b in boxes) / len(boxes))
    mask = folder / SUBJECT_MASK
    if mask.is_file():
        try:
            with Image.open(mask) as im:
                bbox = im.convert("L").point(lambda v: 255 if v > 127 else 0).getbbox()
                width, height = im.size
            if bbox:
                return ((bbox[0] + bbox[2]) / 2 / width, (bbox[1] + (bbox[3] - bbox[1]) * 0.15) / height)
        except OSError:
            return None
    src = folder / "source.png"
    if src.is_file():
        try:
            auto, _ = _cg()
            with Image.open(src) as im:
                fb = auto.detect_face(im)
            if fb:
                return ((fb[0] + fb[2]) / 2, (fb[1] + fb[3]) / 2)
        except Exception:
            return None
    return None


def resolve_closeup(c: dict[str, Any], face: tuple[float, float] | None) -> dict[str, Any]:
    """AI 只給意圖（mood／size／side），型式與位置在這裡用規則算：避開臉、避開底下的對話框；使用者手動指定的 style／pos 優先。"""
    style = c.get("style") or CLOSEUP_MOODS[c["mood"]]
    size = CLOSEUP_SIZES[c["size"]]
    side = c.get("side", "auto")
    if side == "auto":
        side = ("left" if face[0] > 0.5 else "right") if face else "right"
    margin = size / 2 + 0.04
    x = margin if side == "left" else 1 - margin
    y = 0.24 if style != "round" else 0.28
    tilt = 0.0
    if style == "slant":
        tilt = -5.0 if side == "left" else 5.0
        y = 0.27
    if style == "band":
        x, y, size = 0.5, 0.13, 1.0
    elif style == "full":
        x, y, size = 0.5, 0.5, 1.0
    pos = c.get("pos")
    if pos and style not in ("band", "full"):
        x, y = pos
    elif pos and style == "band":
        y = pos[1]
    return {"id": c["id"], "label": c["label"], "style": style, "x": round(x, 3), "y": round(y, 3), "size": size, "tilt": tilt,
            "shake": c["mood"] in ("shock", "tense")}


def closeup_layout(work: Path, avg_id: str) -> list[dict[str, Any]]:
    """每個特寫目前實際用的型式與位置（畫面座標 0..1），給編輯畫面顯示與拖曳。"""
    meta = load(work, avg_id)
    face = _face_center(meta, avg_dir(work, avg_id))
    return [resolve_closeup(c, face) for c in (meta.get("plan") or {}).get("closeups") or []]


def closeup_file(work: Path, avg_id: str, closeup_id: str) -> Path:
    return avg_dir(work, avg_id) / f"closeup_{closeup_id}.png"


def diff_ids(work: Path, avg_id: str) -> list[str]:
    folder = avg_dir(work, avg_id)
    return sorted(p.stem[len("diff_"):] for p in folder.glob("diff_*.png") if not p.stem.endswith("_mask"))


def closeup_ids(work: Path, avg_id: str) -> list[str]:
    folder = avg_dir(work, avg_id)
    return sorted(p.stem[len("closeup_"):] for p in folder.glob("closeup_*.png"))


def _with_target(fx: dict[str, Any], to: Any, anchors: dict[str, list[float]]) -> dict[str, Any]:
    """彈道這類有起點與終點的特效：起點是 anchor，終點用 to（預設命中點）。"""
    if fx.get("type") not in ("tracer", "lightning"):
        fx.pop("to", None)
        return fx
    pt = anchors.get(to or "hit") if (to or "hit") in anchors else None
    fx.pop("to", None)
    if pt and fx["type"] == "tracer":
        fx["bx"], fx["by"] = pt[0], pt[1]
    return fx


REGION_FX = ("glow", "flare", "tint", "aura", "snuff", "frost", "burn")   # 要指到光效區域（spot）的特效


def _check_region_fx(plan: dict[str, Any]) -> None:
    """glow／flare／tint 一定要指到一個存在的光效區域，否則丟掉（程式才知道位置與顏色）。"""
    ids = {sp["id"] for sp in plan.get("spots") or []}
    for step in plan["script"]:
        fx = step.get("fx")
        if fx is None:
            continue
        items = fx if isinstance(fx, list) else [fx]
        kept = [f for f in items if not (isinstance(f, dict) and f.get("type") in REGION_FX and f.get("spot") not in ids)
                and not (isinstance(f, str) and f in REGION_FX)]
        if kept:
            step["fx"] = kept if len(kept) > 1 else kept[0]
        else:
            step.pop("fx", None)


def auto_region_fx(plan: dict[str, Any], genre: str | None) -> None:
    """機器人／宇宙戰沒有人臉可以換表情，改在光點上放光效：說話或鎖定的那一步放光暈，斬擊／衝擊／爆炸那一步放閃光。"""
    spots = plan.get("spots") or []
    if genre not in NONHUMAN_GENRES or not spots:
        return
    if any(isinstance(f, dict) and f.get("type") in REGION_FX for st in plan["script"] for f in (st.get("fx") if isinstance(st.get("fx"), list) else [st.get("fx")])):
        return
    first = spots[0]["id"]
    glow_at = next((i for i, st in enumerate(plan["script"]) if st.get("talk")), min(1, len(plan["script"]) - 1))
    hit_at = next((i for i, st in enumerate(plan["script"]) if any((f if isinstance(f, str) else (f or {}).get("type")) in ("slash", "impact", "explosion", "muzzle")
                                                                    for f in (st.get("fx") if isinstance(st.get("fx"), list) else [st.get("fx")]))), None)
    def add(i: int, extra: dict[str, Any]) -> None:
        cur = plan["script"][i].get("fx")
        items = [] if cur is None else (cur if isinstance(cur, list) else [cur])
        plan["script"][i]["fx"] = items + [extra] if items else extra
    add(glow_at, {"type": "glow", "spot": first})
    if hit_at is not None:
        add(hit_at, {"type": "flare", "spot": spots[min(1, len(spots) - 1)]["id"]})


def rules_plan(meta: dict[str, Any]) -> dict[str, Any]:
    """沒有 LLM 時的規則版：只有劇本與特效，沒有差分。"""
    auto, _ = _cg()
    info = meta.get("info") or {}
    size = meta.get("size") or [1024, 1024]
    full = auto.classify((meta.get("prompt") or {}).get("positive") or meta.get("text") or "", meta.get("text") or "")
    script = auto.build_script(full, (0.5, 0.45), (size[0], size[1]))
    return {"source": "rules", "genre": info.get("genre"), "mood": info.get("mood"), "particle": info.get("particle"),
            "image_prompt": "", "aspect": "portrait" if size[1] >= size[0] else "landscape", "diffs": [], "script": script}


def make_plan(config: Any, work: Path, avg_id: str, llm: Callable[..., Any] | None = None, *, rating: str = "all", with_diffs: bool = True) -> dict[str, Any]:
    """產生計畫並存檔。``llm`` 是 ``llm(messages) -> LlmResult``（沒給就用規則版）。"""
    meta = load(work, avg_id)
    plan: dict[str, Any]
    if llm is None:
        plan = rules_plan(meta)
        plan["llm_error"] = ""
    else:
        try:
            plan = validate_plan(_parse_json(llm(build_messages(meta, rating, with_diffs)).text), meta)
            plan["llm_error"] = ""
        except Exception as exc:  # 連線、金鑰、回應格式…一律退回規則版，並把原因留給畫面看
            if isinstance(exc, JobStopped):
                raise
            plan = rules_plan(meta)
            plan["llm_error"] = str(exc)[:300]
    if meta["mode"] == "text" and not plan.get("image_prompt"):
        plan["image_prompt"] = (meta.get("text") or "").strip()
    plan["with_diffs"] = bool(with_diffs)
    if not with_diffs:                                   # 使用者選擇不要差分：清掉差分與步驟裡的 set
        plan["diffs"] = []
        for st in plan["script"]:
            st.pop("set", None)
    if "spots" not in plan:
        plan["spots"] = _clean_spots(meta.get("spots"))
    auto_region_fx(plan, (meta.get("info") or {}).get("genre"))
    meta["plan"] = plan
    meta["built"] = None
    _save(config, work, meta)
    return meta


def update_plan(config: Any, work: Path, avg_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """使用者手動改計畫（劇本、差分、氣氛…）。照同一套規則檢查。"""
    meta = load(work, avg_id)
    old_boxes = {d["id"]: d["box"] for d in (meta.get("plan") or {}).get("diffs") or []}
    merged = dict(meta.get("plan") or {})
    merged.update({k: v for k, v in data.items() if k in ("mood", "particle", "image_prompt", "aspect", "diffs", "script", "spots", "anchors", "closeups")})
    old_source = merged.get("source")
    plan = validate_plan(merged, meta)
    plan["source"] = "edited" if old_source else "llm"
    plan["llm_error"] = ""
    plan["with_diffs"] = bool(plan["diffs"]) or bool(merged.get("with_diffs", True))   # 手動加了差分就視為要差分
    plan["boxes_confirmed"] = bool(data.get("boxes_confirmed"))      # 只有使用者明確按「確認框的位置」才算
    for d in plan["diffs"]:      # 手動拖了框，原本畫的區域就對不上了
        stale = mask_file(work, avg_id, d["id"])
        if stale.is_file() and old_boxes.get(d["id"]) != d["box"]:
            config.assert_writable(stale)
            stale.unlink()
    old_closeups = {c["id"]: (c["view"], c["emotion"], c["extra"]) for c in (meta.get("plan") or {}).get("closeups") or []}
    for c in plan["closeups"]:        # 視角、情緒、提示詞改了，舊的特寫圖就對不上了
        stale = closeup_file(work, avg_id, c["id"])
        if stale.is_file() and c["id"] in old_closeups and old_closeups[c["id"]] != (c["view"], c["emotion"], c["extra"]):
            config.assert_writable(stale)
            stale.unlink()
    meta["plan"], meta["built"] = plan, None
    _save(config, work, meta)
    return meta


# ───────────────────────── 人物表情差分：預設與筆刷區域 ─────────────────────────

# 人物（立繪或場景裡的臉）只做這些「臉上的小變化」，其他不要用局部重繪做：id → (顯示名稱, 英文提示詞)
EXPRESSION_PRESETS = {
    "closed_eyes": ("閉眼", "closed eyes"),
    "smile": ("微笑", "smile, gentle smile"),
    "open_mouth": ("張嘴", "open mouth"),
    "blush": ("臉紅", "blush, embarrassed"),
    "angry": ("生氣", "angry, furrowed brow, clenched teeth"),
    "surprised": ("驚訝", "surprised, wide eyes, open mouth"),
    "sweat": ("流汗", "sweat, sweatdrop, worried"),
}
MASK_MIN_COVER = 0.00003     # 全身圖裡的眼睛、嘴可以只佔整張圖的萬分之一，不能設太高
MASK_MAX_COVER = 0.25


def mask_file(work: Path, avg_id: str, diff_id: str) -> Path:
    return avg_dir(work, avg_id) / f"diff_{diff_id}_mask.png"


def mask_ids(work: Path, avg_id: str) -> list[str]:
    plan = (load(work, avg_id).get("plan") or {})
    return [d["id"] for d in plan.get("diffs") or [] if mask_file(work, avg_id, d["id"]).is_file()]


def save_diff_mask(config: Any, work: Path, avg_id: str, diff_id: str, data: bytes) -> dict[str, Any]:
    """使用者用筆刷畫出差分的區域（斜的臉、不規則形狀都行）：白＝要重繪的地方。框會自動改成這個區域的外框。"""
    meta = load(work, avg_id)
    plan = meta.get("plan") or {}
    diff = next((d for d in plan.get("diffs") or [] if d["id"] == diff_id), None)
    if diff is None:
        raise AvgError("計畫裡沒有這個差分：%s" % diff_id)
    try:
        with Image.open(io.BytesIO(data)) as opened:
            opened.load()
            rgba = opened.convert("RGBA")
    except Exception as exc:
        raise AvgError("遮罩讀不進來：%s" % exc) from exc
    alpha = rgba.getchannel("A")
    gray = alpha if alpha.getextrema()[0] < 255 else rgba.convert("L")
    gray = gray.resize(tuple(meta["size"]), Image.LANCZOS).point(lambda v: 255 if v > 127 else 0)
    cover = float(np.asarray(gray, dtype=np.uint8).mean() / 255.0)
    if cover < MASK_MIN_COVER:
        raise AvgError("畫的區域太小或是空的（白色才是要重繪的地方）")
    if cover > MASK_MAX_COVER:
        raise AvgError("畫的區域超過整張圖的 %d%%，局部重繪做不到；請只畫要改的那一小塊（眼睛、嘴、臉）" % round(MASK_MAX_COVER * 100))
    left, top, right, bottom = gray.getbbox()
    width, height = meta["size"]
    diff["box"] = [round(max(0.0, left / width - 0.005), 4), round(max(0.0, top / height - 0.005), 4),
                   round(min(1.0, right / width + 0.005), 4), round(min(1.0, bottom / height + 0.005), 4)]
    art_gen._write_bytes(config, mask_file(work, avg_id, diff_id), _png(gray))
    plan["boxes_confirmed"] = False
    meta["plan"], meta["built"] = plan, None
    _save(config, work, meta)
    return load(work, avg_id)


def _region_mask(work: Path, avg_id: str, diff: dict[str, Any], base_size: tuple[int, int],
                 crop: tuple[int, int, int, int]) -> Image.Image | None:
    """有畫過區域就用它（裁切像素大小、邊緣羽化），沒有就回 None（改用方框）。"""
    path = mask_file(work, avg_id, diff["id"])
    if not path.is_file():
        return None
    with Image.open(path) as opened:
        region = opened.convert("L").resize(base_size, Image.LANCZOS)
    side = crop[2] - crop[0]
    out = Image.new("L", (side, side), 0)
    out.paste(region, (-crop[0], -crop[1]))
    left, top, right, bottom = region.getbbox() or (0, 0, 1, 1)
    return out.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(max(1.0, min(right - left, bottom - top) * 0.06)))


# ───────────────────────── 出圖 ─────────────────────────


def _profile(config: Any, work: Path, backend: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    art = art_gen.load_art(work)
    profile = art_gen.resolve_profile(backend, art, config)
    if profile["kind"] not in ("anima", "moss"):
        raise AvgError("圖文差分 AVG 目前支援 Anima 與 MOSS-Image 的出圖 profile")
    return profile, art


def generate_base(config: Any, work: Path, backend: Any, avg_id: str, *, seed: int | None = None) -> dict[str, Any]:
    """純文字輸入：用計畫裡的英文提示詞出一張底圖（存成 source.png）。"""
    meta = load(work, avg_id)
    prompt = ((meta.get("plan") or {}).get("image_prompt") or "").strip()
    if not prompt:
        raise AvgError("還沒有出圖提示詞，請先產生計畫")
    profile, art = _profile(config, work, backend)
    from . import art_prompts
    negative = str(art_prompts.merge_art(art).get("negative") or "")
    landscape = (meta["plan"].get("aspect") == "landscape")
    width, height = (1344, 768) if landscape else (896, 1152)
    used = random.randrange(2**31) if seed is None else seed
    job = backend.prepare(profile, prompt, negative, used, width, height)
    try:
        images = backend.run(job, lambda: False)
    except art_gen.ImageFailure as exc:
        raise AvgError("出圖失敗：%s" % exc) from exc
    if not images:
        raise AvgError("ComfyUI 沒有回傳圖片")
    with Image.open(io.BytesIO(images[0])) as opened:
        rgb = opened.convert("RGB")
    art_gen._write_bytes(config, avg_dir(work, avg_id) / "source.png", _png(rgb))
    meta["size"], meta["seed"], meta["built"], meta["spots"] = [rgb.width, rgb.height], used, None, accent_spots(rgb)
    _save(config, work, meta)
    return meta


def _crop_square(box: list[float], size: tuple[int, int]) -> tuple[int, int, int, int]:
    """包住框的正方形（像素），外面留足夠上下文，並優先夾在畫布內避免灰邊干擾重繪。"""
    width, height = size
    x0, y0, x1, y1 = box[0] * width, box[1] * height, box[2] * width, box[3] * height
    side = max(320, int(round(max(x1 - x0, y1 - y0) * 2.2)))
    side = min(side, max(width, height))
    left = int(round((x0 + x1) / 2 - side / 2))
    top = int(round((y0 + y1) / 2 - side / 2))
    if side <= width:
        left = max(0, min(width - side, left))
    if side <= height:
        top = max(0, min(height - side, top))
    return left, top, left + side, top + side


def _match_ring_color(base_crop: Image.Image, patch: Image.Image, mask: Image.Image) -> Image.Image:
    """用遮罩外圈未重繪像素校正 patch 的微幅色偏／亮度漂移，減少貼回時的接縫感。"""
    m = np.asarray(mask.convert("L"), dtype=np.uint8)
    dilated = np.asarray(mask.convert("L").filter(ImageFilter.MaxFilter(15)), dtype=np.uint8)
    ring = (dilated > 32) & (m < 16)
    if ring.sum() < 32:
        return patch
    b = np.asarray(base_crop.convert("RGB"), dtype=np.float32)
    p = np.asarray(patch.convert("RGB"), dtype=np.float32)
    raw_delta = b[ring].mean(axis=0) - p[ring].mean(axis=0)
    # 只有在「遮罩外圈確實保留原圖結構（僅輕微色偏 ≤ 40）」時才做校色；整張被替換時不硬調
    if float(np.max(np.abs(raw_delta))) > 40.0:
        return patch
    delta = np.clip(raw_delta, -24.0, 24.0)
    return Image.fromarray(np.clip(p + delta, 0, 255).astype(np.uint8), "RGB")


_KEEP_TAG = re.compile(r"^(masterpiece|best quality|newest|score_\d+(_up)?|highres|absurdres|ultra detail|illustration|"
                       r"\d+(girl|boy|girls|boys)|solo|mecha|robot|no_humans|.*\b(hair|eyes?)\b.*)$", re.I)


NONHUMAN_GENRES = ("mecha", "space")
_NONHUMAN_POSITIVE = "mecha, robot, no_humans, mechanical, metal armor, hard surface"
_NONHUMAN_NEGATIVE = "1girl, 1boy, human, face, skin, eyebrows, nose, lips, teeth, hair, eyelashes, realistic eyes"


def _diff_prompt(base_prompt: str, diff: dict[str, Any], genre: str | None = None) -> str:
    """局部重繪只看一小塊裁切圖：只留畫質／畫風／主體／髮色眼色這類標籤，姿勢、動作、手持物、背景的標籤全部丟掉，
    否則模型會想在這小塊裡畫出整個場景。機器人／宇宙戰題材另外鎖住「不是人」，否則 Anima 會把頭部畫成人臉。"""
    tags = [t.strip() for t in base_prompt.split(",")]
    kept = [t for t in tags if t and len(t.split()) <= 4 and _KEEP_TAG.match(t)]
    lead = [_NONHUMAN_POSITIVE] if genre in NONHUMAN_GENRES else []
    return ", ".join([diff["prompt"]] + lead + kept)


def _diff_negative(negative: str, genre: str | None = None) -> str:
    if genre in NONHUMAN_GENRES:
        return ", ".join(x for x in (negative.strip().strip(","), _NONHUMAN_NEGATIVE) if x)
    return negative


def generate_diffs(config: Any, work: Path, backend: Any, avg_id: str, ids: list[str] | None = None, *,
                   should_stop: Callable[[], bool] = lambda: False,
                   progress: Callable[[int, int, str], None] | None = None, seed: int | None = None) -> dict[str, Any]:
    """依計畫為每個差分局部重繪，存成 ``diff_<id>.png``（整張圖，框外與底圖逐像素相同）。"""
    meta = load(work, avg_id)
    plan = meta.get("plan") or {}
    diffs = [d for d in plan.get("diffs") or [] if not ids or d["id"] in ids]
    folder = avg_dir(work, avg_id)
    if not (folder / "source.png").is_file():
        raise AvgError("還沒有底圖")
    if not diffs:
        raise AvgError("計畫裡沒有要生成的差分")
    profile, _ = _profile(config, work, backend)
    base_prompt = (meta.get("prompt") or {}).get("positive") or meta.get("text") or ""
    genre = (meta.get("info") or {}).get("genre")
    negative = _diff_negative((meta.get("prompt") or {}).get("negative") or "", genre)
    with Image.open(folder / "source.png") as opened:
        base = opened.convert("RGB")
    result: dict[str, Any] = {"generated": [], "failed": {}, "stopped": False}
    for index, diff in enumerate(diffs, 1):
        if should_stop():
            result["stopped"] = True
            break
        if progress:
            progress(index, len(diffs), diff["id"])
        crop = _crop_square(diff["box"], base.size)
        side = crop[2] - crop[0]
        face = Image.new("RGB", (side, side), (127, 127, 127))
        face.paste(base, (-crop[0], -crop[1]))
        mask = _region_mask(work, avg_id, diff, base.size, crop) or visual_lab.part_mask(diff["box"], base.size, crop)
        used = random.randrange(2**31) if seed is None else seed
        image_name = backend.upload(_png(face.resize((WORK_SIZE, WORK_SIZE), Image.LANCZOS)), f"avg_{avg_id}_{diff['id']}.png")
        mask_name = backend.upload(_png(mask.resize((WORK_SIZE, WORK_SIZE), Image.LANCZOS).convert("RGB")), f"avg_{avg_id}_{diff['id']}_mask.png")
        job_wf, out_id = backend.prepare(profile, _diff_prompt(base_prompt, diff, genre), negative, used, WORK_SIZE, WORK_SIZE)
        try:
            images = backend.run((visual_lab.inpaint_graph(job_wf, image_name, mask_name, diff["strength"]), out_id), should_stop)
        except JobStopped:
            result["stopped"] = True
            break
        except (art_gen.ImageFailure, visual_lab.LabError) as exc:
            result["failed"][diff["id"]] = str(exc)
            continue
        if not images:
            result["failed"][diff["id"]] = "ComfyUI 沒有回傳圖片"
            continue
        with Image.open(io.BytesIO(images[0])) as painted:
            patch = painted.convert("RGB").resize((side, side), Image.LANCZOS)
        patch = _match_ring_color(face, patch, mask)
        out = base.copy()
        out.paste(patch, crop[:2], mask)   # 只有遮罩內被換掉；遮罩外與底圖逐像素相同
        art_gen._write_bytes(config, folder / f"diff_{diff['id']}.png", _png(out))
        result["generated"].append(diff["id"])
    meta["built"] = None
    _save(config, work, meta)
    return result


_DROP_FOR_CLOSEUP = re.compile(
    r"\b(from (side|behind|above|below)|dutch angle|full body|cowboy shot|standing|sitting|lying|holding\w*|weapon|sword|katana|scabbard|sheath\w*|"
    r"gun|rifle|smoke|smoking|cigarette|navel|midriff|stomach|groin|ribs|belt|pants|skirt|underboob|breasts?|cleavage|tube top|collarbone|"
    r"bare shoulders|hand up|hands?|arms?|legs?|armor\w*|gauntlets|breastplate|dress|background|outdoors|indoors|speed lines|motion blur|"
    r"multiple (girls|boys)|[2-9]\+?(girls?|boys?|others?)|crowd|people|faceless \w+|solo focus|everyone)\b", re.I)
_CLOSEUP_NEGATIVE = ("full body, multiple views, split screen, hands, text, watermark, multiple girls, 2girls, 3girls, 1boy, multiple boys, crowd, "
                     "people in background, background characters, faceless male, detailed background, indoors, outdoors scenery")


def closeup_gaze(layout: dict[str, Any] | None, view: str) -> list[str]:
    """視線跟著框的位置走：框在左就朝右看、在右就朝左看、在下就往上看、在最上緣往下看（朝向畫面中央的主體）。橫帶與全螢幕不加。"""
    if not layout or layout.get("style") in ("band", "full"):
        return []
    tags: list[str] = []
    x, y = layout["x"], layout["y"]
    if x < 0.4:
        tags += ["facing right", "looking to the right"] if view == "side" else ["looking to the right"]
    elif x > 0.6:
        tags += ["facing left", "looking to the left"] if view == "side" else ["looking to the left"]
    if y > 0.6:
        tags.append("looking up")
    elif y < 0.2:
        tags.append("looking down")
    return tags


def _closeup_prompt(base_prompt: str, closeup: dict[str, Any], layout: dict[str, Any] | None = None) -> str:
    """特寫要的是「同一個人的臉」：保留角色名、髮色眼色、畫風等標籤，丟掉姿勢、視角、身體、手持物、背景，再加上特寫、視角、情緒。"""
    tags = [t.strip() for t in base_prompt.replace("\n", ",").split(",")]
    kept = [t for t in tags if t and len(t.split()) <= 5 and not _DROP_FOR_CLOSEUP.search(t)]
    lead = ["close-up", "portrait", "face focus", "solo", "simple background", "plain background", CLOSEUP_VIEWS[closeup["view"]],
            *closeup_gaze(layout, closeup["view"]), CLOSEUP_EMOTIONS[closeup["emotion"]][1]]
    if closeup.get("extra"):
        lead.append(closeup["extra"])
    return ", ".join(lead + kept)


def generate_closeups(config: Any, work: Path, backend: Any, avg_id: str, ids: list[str] | None = None, *,
                      should_stop: Callable[[], bool] = lambda: False,
                      progress: Callable[[int, int, str], None] | None = None, seed: int | None = None) -> dict[str, Any]:
    """為每個表情特寫另外生成一張臉部特寫（``closeup_<id>.png``）。和差分不同，這張圖不需要跟底圖對齊。"""
    meta = load(work, avg_id)
    items = [c for c in (meta.get("plan") or {}).get("closeups") or [] if not ids or c["id"] in ids]
    if not items:
        raise AvgError("計畫裡沒有表情特寫")
    profile, _ = _profile(config, work, backend)
    base_prompt = (meta.get("prompt") or {}).get("positive") or (meta.get("plan") or {}).get("image_prompt") or meta.get("text") or ""
    negative = ", ".join(x for x in ((meta.get("prompt") or {}).get("negative", "").strip().strip(","), _CLOSEUP_NEGATIVE) if x)
    layouts = {c["id"]: c for c in closeup_layout(work, avg_id)}
    result: dict[str, Any] = {"generated": [], "failed": {}, "stopped": False}
    for index, item in enumerate(items, 1):
        if should_stop():
            result["stopped"] = True
            break
        if progress:
            progress(index, len(items), item["id"])
        used = seed if seed is not None else (meta.get("seed") if isinstance(meta.get("seed"), int) else random.randrange(2**31))
        job = backend.prepare(profile, _closeup_prompt(base_prompt, item, layouts.get(item["id"])), negative, used, 1024, 1024)
        try:
            images = backend.run(job, should_stop)
        except JobStopped:
            result["stopped"] = True
            break
        except art_gen.ImageFailure as exc:
            result["failed"][item["id"]] = str(exc)
            continue
        if not images:
            result["failed"][item["id"]] = "ComfyUI 沒有回傳圖片"
            continue
        with Image.open(io.BytesIO(images[0])) as opened:
            rgb = opened.convert("RGB")
        art_gen._write_bytes(config, closeup_file(work, avg_id, item["id"]), _png(rgb))
        result["generated"].append(item["id"])
    meta["built"] = None
    _save(config, work, meta)
    return result


# ───────────────────────── 主體位移（動作戲：背景不動、主體單獨移動／換姿勢） ─────────────────────────

SUBJECT_MASK = "subject_mask.png"                  # 主體 main；武器 weapon、對手 foe 各有 actor_<id>_mask.png
SUBJECT_PLATE = "subject_plate.png"
SUBJECT_MAIN = "subject_main.png"
_POSE_RE = re.compile(r"^(?:(foe)__)?([a-z][a-z0-9_]*)$")


def _mask_path(folder: Path, actor: str) -> Path:
    return folder / (SUBJECT_MASK if actor == "main" else f"actor_{actor}_mask.png")


def _gray_upload(data: bytes, size: tuple[int, int]) -> Image.Image:
    try:
        with Image.open(io.BytesIO(data)) as opened:
            opened.load()
            rgba = opened.convert("RGBA")
    except Exception as exc:
        raise AvgError("遮罩讀不進來：%s" % exc) from exc
    alpha = rgba.getchannel("A")
    gray = alpha if alpha.getextrema()[0] < 255 else rgba.convert("L")
    return gray.resize(size, Image.LANCZOS).point(lambda v: 255 if v > 127 else 0)


def save_subject_mask(config: Any, work: Path, avg_id: str, data: bytes, actor: str = "main") -> dict[str, Any]:
    """演員遮罩（白＝要單獨移動的地方）。actor：main 主體、weapon 武器（刀劍槍）、foe 對手。"""
    if actor not in ACTOR_IDS:
        raise AvgError("演員只能是 %s" % "、".join(ACTOR_IDS))
    meta = load(work, avg_id)
    gray = _gray_upload(data, tuple(meta["size"]))
    cover = float(np.asarray(gray, dtype=np.uint8).mean() / 255.0)
    low = 0.002 if actor == "weapon" else 0.01
    if cover < low:
        raise AvgError("遮罩是空的或太小（白色才是要單獨移動的地方）")
    if cover > (0.5 if actor == "weapon" else 0.85):
        raise AvgError("遮罩佔畫面 %d%%，多半是分割失敗；請改手動塗" % round(cover * 100))
    art_gen._write_bytes(config, _mask_path(avg_dir(work, avg_id), actor), _png(gray))
    meta["built"] = None
    _save(config, work, meta)
    return load(work, avg_id)


def auto_subject_mask(config: Any, work: Path, backend: Any, avg_id: str, *, should_stop: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    from . import single_scene
    with open(avg_dir(work, avg_id) / "source.png", "rb") as handle:
        name = backend.upload(handle.read(), f"avg_{avg_id}_subject.png")
    wf, out_id = single_scene.person_mask_graph(name)
    try:
        images = backend.run((wf, out_id), should_stop)
    except art_gen.ImageFailure as exc:
        raise AvgError("自動遮罩失敗（ComfyUI 要有 Manga Person Mask 節點與 onnxruntime）：%s" % exc) from exc
    if not images:
        raise AvgError("ComfyUI 沒有回傳遮罩")
    return save_subject_mask(config, work, avg_id, images[0])


def _pose_file(pose: str) -> str:
    m = _POSE_RE.match(pose or "")
    if not m or m.group(2) == "main":
        raise AvgError("姿勢 id 只能用英文小寫、數字、底線（不能叫 main）；對手的姿勢用 foe__<id>")
    return f"pose_{m.group(1) + '__' if m.group(1) else ''}{m.group(2)}.png"


def save_pose(config: Any, work: Path, avg_id: str, pose_id: str, data: bytes) -> dict[str, Any]:
    """其他姿勢：透明背景的 PNG（和底圖同比例，人物在同一個位置）。對手的姿勢 id 前面加 ``foe__``。"""
    name = _pose_file(pose_id)
    meta = load(work, avg_id)
    try:
        with Image.open(io.BytesIO(data)) as opened:
            opened.load()
            rgba = opened.convert("RGBA")
    except Exception as exc:
        raise AvgError("姿勢圖讀不進來：%s" % exc) from exc
    if rgba.getchannel("A").getextrema()[0] == 255:
        raise AvgError("這張圖沒有透明背景；姿勢圖要是去背的 PNG（透明＝背景）")
    art_gen._write_bytes(config, avg_dir(work, avg_id) / name, _png(rgba.resize(tuple(meta["size"]), Image.LANCZOS)))
    meta["built"] = None
    _save(config, work, meta)
    return load(work, avg_id)


def clear_subject(config: Any, work: Path, avg_id: str, pose_id: str | None = None) -> dict[str, Any]:
    """pose_id：姿勢 id；``mask_weapon`` / ``mask_foe`` 清掉該演員遮罩；不給就全清（主體、武器、對手、姿勢）。"""
    folder = avg_dir(work, avg_id)
    if pose_id in ("mask_weapon", "mask_foe"):
        names = [_mask_path(folder, pose_id[5:]).name]
    elif pose_id:
        names = [_pose_file(pose_id)]
    else:
        names = [SUBJECT_MASK, SUBJECT_PLATE, SUBJECT_MAIN, "actor_weapon_mask.png", "actor_foe_mask.png", "subject_weapon.png", "subject_foe.png",
                 *[p.name for p in folder.glob("pose_*.png")]]
    for name in names:
        path = folder / name
        if path.is_file():
            config.assert_writable(path)
            path.unlink()
    meta = load(work, avg_id)
    meta["built"] = None
    _save(config, work, meta)
    return load(work, avg_id)


def subject_info(work: Path, avg_id: str) -> dict[str, Any]:
    folder = avg_dir(work, avg_id)
    return {"has_mask": _mask_path(folder, "main").is_file(), "has_weapon": _mask_path(folder, "weapon").is_file(),
            "has_foe": _mask_path(folder, "foe").is_file(),
            "poses": sorted(p.stem[5:] for p in folder.glob("pose_*.png")),
            "moves": list(MOVE_PRESETS), "sfx": list(SFX_IDS), "anchors": list(ANCHOR_IDS)}


def _load_mask(folder: Path, actor: str, size: tuple[int, int]) -> Image.Image | None:
    path = _mask_path(folder, actor)
    if not path.is_file():
        return None
    with Image.open(path) as opened:
        return opened.convert("L").resize(size, Image.LANCZOS).point(lambda v: 255 if v > 127 else 0)


def _cutout(base: Image.Image, hard: Image.Image) -> Image.Image:
    """去背。透明度不內縮（內縮會讓邊緣半透明，透出底下補背景的淺色，變成一圈白線），只在邊緣羽化一點點；
    邊緣一圈的顏色換成內部的顏色（原圖邊緣常混到背景的亮色）。"""
    k = (max(3, base.width // 300) | 1)
    inner = hard.filter(ImageFilter.MinFilter(k + 2))                      # 只用來取「乾淨的內部顏色」
    soft = hard.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(0.9))
    rgb = np.asarray(base.convert("RGB"), dtype=np.float32)
    inside = (np.asarray(inner, dtype=np.float32) > 127).astype(np.float32)
    try:
        import cv2
        sigma = max(2.0, base.width / 200)
        num = cv2.GaussianBlur(rgb * inside[:, :, None], (0, 0), sigma)
        den = cv2.GaussianBlur(inside, (0, 0), sigma)[:, :, None]
        spread = num / np.maximum(den, 1e-3)
        band = (1.0 - inside)[:, :, None] * (den > 0.02)                   # 內部以外：用內部顏色延伸
        rgb = np.where(band > 0, spread, rgb)
    except ImportError:
        pass
    cut = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8)).convert("RGBA")
    cut.putalpha(soft)
    return cut


def delete_generated(config: Any, work: Path, avg_id: str, kind: str, item_id: str | None = None) -> dict[str, Any]:
    """棄用已生成的素材：kind 是 diff（差分圖）或 closeup（表情特寫）；item_id 不給就全清。不動計畫與筆刷遮罩。"""
    if kind not in ("diff", "closeup"):
        raise AvgError("不認得的素材種類：%s" % kind)
    if item_id is not None and not re.fullmatch(r"[a-z0-9_]+", item_id):
        raise AvgError("id 只能是小寫英數與底線")
    folder = avg_dir(work, avg_id)
    prefix = f"{kind}_"
    if item_id:
        paths = [folder / f"{prefix}{item_id}.png"]
    else:
        paths = [p for p in folder.glob(f"{prefix}*.png") if not p.stem.endswith("_mask")]
    for path in paths:
        if path.is_file():
            config.assert_writable(path)
            path.unlink()
    meta = load(work, avg_id)
    meta["built"] = None
    _save(config, work, meta)
    return load(work, avg_id)


def prepare_subject(config: Any, work: Path, avg_id: str) -> dict[str, Any] | None:
    """有遮罩就切出各演員（去背），並把他們原本的位置補成背景。回傳 manifest 的 subject 區塊，沒有主體遮罩回 None。

    武器遮罩會從主體裡扣掉（武器是獨立一層，跟著主體動、再自己擺動，轉軸在握把＝武器和主體重疊處）。"""
    folder = avg_dir(work, avg_id)
    if not _mask_path(folder, "main").is_file():
        return None
    try:
        import cv2
    except ImportError as exc:
        raise AvgError("缺少 opencv：請在 VN 的環境執行 `pip install opencv-python-headless`，再重開 VN") from exc
    with Image.open(folder / "source.png") as opened:
        base = opened.convert("RGB")
    size = base.size
    main = _load_mask(folder, "main", size)
    weapon = _load_mask(folder, "weapon", size)
    foe = _load_mask(folder, "foe", size)
    union = np.asarray(main, dtype=np.uint8).copy()
    main_only = main
    actors: list[dict[str, Any]] = []
    pivot_weapon = [0.5, 0.5]
    if weapon is not None:
        w = np.asarray(weapon, dtype=np.uint8)
        union = np.maximum(union, w)
        main_only = ImageChops.subtract(main, weapon)
        ys, xs = np.nonzero(w)
        grip = np.nonzero((np.asarray(main.filter(ImageFilter.MaxFilter(9)), dtype=np.uint8) > 0) & (w > 0))
        if len(grip[0]):                                       # 握把＝武器與主體相接的地方
            pivot_weapon = [float(grip[1].mean()) / size[0], float(grip[0].mean()) / size[1]]
        else:
            pivot_weapon = [float(xs.mean()) / size[0], float(ys.max()) / size[1]]
        art_gen._write_bytes(config, folder / "subject_weapon.png", _png(_cutout(base, weapon)))
    if foe is not None:
        union = np.maximum(union, np.asarray(foe, dtype=np.uint8))
        art_gen._write_bytes(config, folder / "subject_foe.png", _png(_cutout(base, foe)))
    art_gen._write_bytes(config, folder / SUBJECT_MAIN, _png(_cutout(base, main_only)))
    grow = max(5, base.width // 150) | 1
    wide = np.asarray(Image.fromarray(union).filter(ImageFilter.MaxFilter(grow * 2 + 1)), dtype=np.uint8)
    filled = cv2.inpaint(np.asarray(base, dtype=np.uint8)[:, :, ::-1].copy(), wide, 5, cv2.INPAINT_TELEA)[:, :, ::-1]
    art_gen._write_bytes(config, folder / SUBJECT_PLATE, _png(Image.fromarray(np.ascontiguousarray(filled))))
    poses = subject_info(work, avg_id)["poses"]
    main_poses = [{"id": "main", "file": SUBJECT_MAIN}] + [{"id": pid, "file": f"pose_{pid}.png"} for pid in poses if not pid.startswith("foe__")]
    actors.append({"id": "main", "poses": main_poses, "pivot": [0.5, 0.7], "z": 0})
    if weapon is not None:
        actors.append({"id": "weapon", "poses": [{"id": "main", "file": "subject_weapon.png"}], "pivot": pivot_weapon, "parent": "main", "z": 1})
    if foe is not None:
        foe_poses = [{"id": "main", "file": "subject_foe.png"}] + [{"id": pid[5:], "file": f"pose_{pid}.png"} for pid in poses if pid.startswith("foe__")]
        actors.append({"id": "foe", "poses": foe_poses, "pivot": [0.5, 0.7], "z": -1})
    return {"plate": SUBJECT_PLATE, "actors": actors}


# ───────────────────────── 封裝 ─────────────────────────


def manifest_for(meta: dict[str, Any], folder: Path, *, adult: bool, subject: dict[str, Any] | None = None) -> dict[str, Any]:
    auto, _ = _cg()
    plan = meta["plan"]
    size = tuple(meta["size"])
    have = {d["id"] for d in plan["diffs"] if (folder / f"diff_{d['id']}.png").is_file() and (adult or d["rating"] == "all")}
    groups: list[dict[str, Any]] = []
    for gid, label in GROUPS.items():
        items = [d for d in plan["diffs"] if d["group"] == gid and d["id"] in have]
        if not items:
            continue
        groups.append({"id": gid, "label": label, "mode": "single", "z_index": 10 + len(groups) * 5, "default": "default",
                       "items": [{"id": "default", "label": "預設", "file": None}] +
                                [{"id": d["id"], "label": d["label"], "file": f"diff_{d['id']}.png", "diff_threshold": 10} for d in items]})
    spots = {sp["id"]: sp for sp in plan.get("spots") or []}
    anchors = plan.get("anchors") or {}
    face = _face_center(meta, folder)
    closeups = [{**resolve_closeup(c, face), "file": f"closeup_{c['id']}.png"} for c in plan.get("closeups") or [] if (folder / f"closeup_{c['id']}.png").is_file()]
    closeup_have = {c["id"] for c in closeups}

    def resolve(fx: Any) -> Any:
        if isinstance(fx, list):
            return [r for r in (resolve(f) for f in fx) if r is not None]
        if isinstance(fx, dict) and fx.get("type") in REGION_FX:
            sp = spots.get(fx.get("spot"))
            if sp is None:
                return None
            return {"type": fx["type"], "box": sp["box"], "color": sp["color"]}
        if isinstance(fx, str) and fx in ANCHOR_FOR_FX and anchors.get(ANCHOR_FOR_FX[fx]):
            ax, ay = anchors[ANCHOR_FOR_FX[fx]]
            fx = {"type": fx, "ax": ax, "ay": ay}                   # 有定位點：特效打在刀尖、槍口、命中點
            return _with_target(fx, None, anchors)
        if isinstance(fx, dict):
            name = fx.get("anchor") or (ANCHOR_FOR_FX.get(fx["type"]) if "x" not in fx and "y" not in fx else None)
            pt = anchors.get(name) if name else None
            rest = {k: v for k, v in fx.items() if k != "anchor"}
            if pt:
                rest = {**rest, "ax": pt[0], "ay": pt[1]}
            return _with_target(rest, fx.get("to"), anchors)
        return fx

    script = []
    for step in plan["script"]:
        s = {k: v for k, v in step.items() if k != "set"}
        if "fx" in s:
            fx = resolve(s["fx"])
            if fx in (None, []):
                s.pop("fx")
            else:
                s["fx"] = fx
        s["set"] = {g: next((x for x in v if x in have), "default") for g, v in (step.get("set") or {}).items()}
        if s.get("closeup") not in closeup_have:
            s.pop("closeup", None)
        kinds = [(t.get("type") if isinstance(t, dict) else t) for t in (s.get("fx") if isinstance(s.get("fx"), list) else [s.get("fx")]) if t]
        if "sfx" not in s:                                  # 沒指定音效就依特效配
            auto_sfx = [SFX_FROM_FX[k] for k in kinds if k in SFX_FROM_FX]
            if auto_sfx:
                s["sfx"] = auto_sfx if len(auto_sfx) > 1 else auto_sfx[0]
        if subject:
            actors = {a["id"]: {p["id"] for p in a["poses"]} for a in subject["actors"]}
            if s.get("pose") not in actors.get("main", set()):
                s.pop("pose", None)
            s["poses"] = {a: v for a, v in (s.get("poses") or {}).items() if v in actors.get(a, set())} or None
            if not s["poses"]:
                s.pop("poses")
            moves = {a: v for a, v in (s.get("moves") or {}).items() if a in actors}
            if "move" not in s and "main" not in moves:    # 沒指定動作就依特效自動配：斬擊下劈、開槍後座、命中晃動
                for k in kinds:
                    if k in AUTO_MOVE:
                        if "foe" in actors and k in ("impact", "explosion"):
                            moves.setdefault("foe", "hit")          # 命中：挨打的是對手
                        else:
                            s["move"] = AUTO_MOVE[k]
                        if "weapon" in actors and k == "slash":
                            moves.setdefault("weapon", "swing_down")
                        elif "weapon" in actors and k == "muzzle":
                            moves.setdefault("weapon", "thrust")
                        break
            if moves:
                s["moves"] = moves
            else:
                s.pop("moves", None)
        else:
            for key in ("pose", "move", "poses", "moves"):
                s.pop(key, None)
        script.append(s)
    # 沒有指定的群組回到預設，避免上一步的差分殘留
    for step in script:
        step["set"] = {**{g["id"]: "default" for g in groups}, **step["set"]}
    genre = (meta.get("info") or {}).get("genre") or "drama"
    track = "adult" if adult else ("action" if genre in ("space", "mecha", "gun", "sword") else "drama")
    return {"format_version": 1, "id": meta["id"], "title": meta.get("title") or meta["id"], "base": "source.png",
            "track": track, "adult_mode": bool(adult),
            "groups": groups, "cameras": auto._cameras(*size),
            "defaults": {"mood": plan["mood"], "particle": plan["particle"], "breathe": True, "breath_rate": 0.9, "blink": False,
                         "rhythm": 0, "jiggle": 0.0, "mode": "avg"},
            "script": script, **({"subject": subject} if subject else {}), **({"closeups": closeups} if closeups else {})}


def build(config: Any, work: Path, avg_id: str) -> dict[str, Any]:
    """封裝 HTML。一般向版本不含任何 r18 差分；有 r18 差分時另外輸出 ``avg_r18.html``。"""
    meta = load(work, avg_id)
    if not meta.get("plan"):
        raise AvgError("還沒有計畫，請先產生")
    folder = avg_dir(work, avg_id)
    if not (folder / "source.png").is_file():
        raise AvgError("還沒有底圖（純文字輸入要先出圖）")
    _, cg = _cg()
    subject = prepare_subject(config, work, avg_id)
    outputs = {}
    for adult, name in ((False, HTML_NAME), (True, HTML_R18_NAME)):
        if adult and not any(d["rating"] == "r18" and (folder / f"diff_{d['id']}.png").is_file() for d in meta["plan"]["diffs"]):
            stale = folder / name
            if stale.exists():
                stale.unlink()
            continue
        manifest = manifest_for(meta, folder, adult=adult, subject=subject)
        html = cg.build_cg_html(manifest, folder)
        art_gen._write_bytes(config, folder / name, html.encode("utf-8"))
        art_gen._write_json(config, folder / "scene.json" if not adult else folder / "scene_r18.json", manifest)
        outputs[name] = len(html)
    meta["built"] = {"html": HTML_NAME, "r18": HTML_R18_NAME in outputs, "time": int(time.time())}
    _save(config, work, meta)
    return meta


def html_file(work: Path, avg_id: str, adult: bool = False) -> Path:
    path = avg_dir(work, avg_id) / (HTML_R18_NAME if adult else HTML_NAME)
    if not path.is_file():
        raise AvgError("還沒有封裝")
    return path
