"""單張圖／文字描述 → 動作類 AVG 單檔 HTML（第一版：規則式，不需要 LLM；之後可接 NS 的 LLM 產生對白與差分計畫）。

流程：讀圖片內嵌的 prompt（A1111／Forge 的 ``parameters`` 文字塊或同名 .txt）→ 判斷題材（刀劍／槍擊／機器人／宇宙戰…）
→ 選氣氛、粒子、鏡頭與演出特效 → 產生 scene.json 劇本 → 交給 t2vn_cg 封裝。

    python -m t2vn_cg.auto_scene <圖片> --out out.html [--title 標題] [--text "補充描述"]
"""
from __future__ import annotations

import argparse
import re
import tempfile
import shutil
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .cg_core import DEFAULT_MANIFEST_NAME, pack_folder, safe_id

# ───────────────────────── 讀 prompt ─────────────────────────


def split_parameters(raw: str) -> dict[str, str]:
    """把 A1111 風格的 parameters 文字拆成 positive / negative / settings。"""
    raw = (raw or "").replace("\r\n", "\n").strip()
    neg_i = raw.find("\nNegative prompt:")
    set_m = re.search(r"\n(Steps: \d+.*)$", raw, re.S)
    positive = raw[: neg_i if neg_i >= 0 else (set_m.start() if set_m else len(raw))].strip()
    negative = ""
    if neg_i >= 0:
        end = set_m.start() if set_m else len(raw)
        negative = raw[neg_i + len("\nNegative prompt:"): end].strip()
    return {"positive": positive, "negative": negative, "settings": set_m.group(1).strip() if set_m else ""}


def read_prompt(image_path: str | Path) -> dict[str, str]:
    """先讀 PNG 內嵌 parameters，沒有就讀同名 .txt。找不到回傳空字串。"""
    p = Path(image_path)
    raw = ""
    try:
        with Image.open(p) as im:
            raw = str(im.info.get("parameters") or "")
    except Exception:
        raw = ""
    if not raw.strip():
        side = p.with_suffix(".txt")
        if side.is_file():
            raw = side.read_text(encoding="utf-8", errors="ignore")
    out = split_parameters(raw)
    out["raw"] = raw
    return out


def tag_set(positive: str) -> set[str]:
    """把提示詞拆成小寫 tag 集合（逗號分隔，去掉權重括號與底線差異）。"""
    tags: set[str] = set()
    for t in re.split(r"[,\n]", positive):
        t = re.sub(r"[()\[\]{}<>]|:[\d.]+", " ", t).replace("\\", "").strip().lower().replace("_", " ")
        t = re.sub(r"\s+", " ", t)
        if t:
            tags.add(t)
    return tags


# ───────────────────────── 題材判斷 ─────────────────────────

GENRES: dict[str, dict[str, Any]] = {
    "space": {
        "keys": ["spacecraft", "space battleship", "spacebattleship", "starry sky", "space", "energy cannon", "planet", "spaceship"],
        "label": "宇宙戰", "track": "action", "mood": "battle_night", "particle": "none", "fx": ["beam", "explosion"],
    },
    "mecha": {
        "keys": ["mecha", "robot", "votoms", "exoskeleton", "mechanical arms", "machinery", "power armor"],
        "label": "機器人", "track": "action", "mood": "battle_dusk", "particle": "smoke", "fx": ["lockon", "impact"],
    },
    "gun": {
        "keys": ["gun", "handgun", "rifle", "pistol", "bullet", "firing", "shooting", "aiming", "muzzle flash", "machine gun"],
        "label": "槍擊", "track": "action", "mood": "battle_dusk", "particle": "sparks", "fx": ["muzzle", "impact"],
    },
    "sword": {
        "keys": ["sword", "katana", "sheath", "scabbard", "unsheathing", "blade", "holding sword", "holding hilt of katana", "holding helt of sword"],
        "label": "刀劍", "track": "action", "mood": "battle_day", "particle": "embers", "fx": ["slash", "speedlines"],
    },
    "drama": {
        "keys": ["classroom", "bedroom", "cafe", "smiling", "blush", "tears", "crying", "talking", "sitting", "window", "school uniform", "portrait"],
        "label": "日常劇情", "track": "drama", "mood": "indoor_day", "particle": "dust", "fx": ["blush", "heartbeat"],
    },
    "adult": {
        "keys": ["nsfw", "sex", "nude", "naked", "fellatio", "oral", "paizuri", "ahegao", "cum", "ejaculation", "nipples",
                 "pussy", "penis", "erection", "uncensored", "r18", "deepthroat", "buttjob", "clothed sex", "rough sex", "saliva on penis"],
        "label": "成人向", "track": "adult", "mood": "indoor_night", "particle": "bokeh", "fx": ["blush", "splash"],
    },
}
GENRE_ORDER = ["space", "mecha", "gun", "sword"]

MODIFIERS: list[tuple[str, list[str], dict[str, Any]]] = [
    ("rain", ["rain", "raining"], {"particle": "rain", "mood": "rain_night"}),
    ("snow", ["snow", "snowing"], {"particle": "snow"}),
    ("night", ["night", "midnight", "starry sky", "moon"], {"mood": "battle_night"}),
    ("sunset", ["sunset", "evening", "dusk", "orange sky"], {"mood": "battle_dusk"}),
    ("smoke", ["smoke", "gun smoke", "cigarette", "steam"], {"particle": "smoke"}),
    ("fire", ["fire", "flame", "burning", "embers"], {"particle": "embers", "mood": "explosion"}),
    ("sparks", ["sparks", "spark"], {"particle": "sparks"}),
    ("explosion", ["explosion", "explosions", "explosion"], {"fx_add": ["explosion"]}),
    ("laser", ["laser", "beam", "energy cannon"], {"fx_add": ["beam"]}),
    ("speed", ["motion lines", "speed lines", "dynamic pose", "dynamic angle", "jeepjumping"], {"fx_add": ["speedlines"]}),
]


def _has(key: str, tag: str) -> bool:
    """key 要是 tag 內的完整單字（避免 'confined spaces' 命中 'space'）。長句型 tag（>6 個字）不比對，那是敘述不是標籤。"""
    if len(tag.split()) > 6:
        return False
    return re.search(r"(?<![a-z])" + re.escape(key) + r"s?(?![a-z])", tag) is not None


def classify(positive: str, extra_text: str = "", *, allow_adult: bool = False) -> dict[str, Any]:
    tags = tag_set(positive + "," + extra_text)
    blob = " | ".join(sorted(tags))
    scores = {g: sum(1 for k in d["keys"] if any(_has(k, t) for t in tags)) for g, d in GENRES.items()}
    if allow_adult and scores["adult"] > 0:
        genre = "adult"
    else:
        genre = next((g for g in GENRE_ORDER if scores[g] > 0), "drama")
    track = GENRES[genre]["track"]
    # 機器人與槍同時出現：以機器人為主，並保留射擊演出
    plan = {k: GENRES[genre][k] for k in ("label", "mood", "particle")}
    fx = list(GENRES[genre]["fx"])
    if genre == "mecha" and scores["gun"]:
        fx = ["lockon", "muzzle"]
    mods: list[str] = []
    for mid, keys, eff in MODIFIERS:
        if any(any(_has(k, t) for t in tags) for k in keys):
            mods.append(mid)
            for k in ("mood", "particle"):
                if k in eff and not (genre in ("space", "adult") and k == "particle"):
                    plan[k] = eff[k]
            if track == "action":
                for f in eff.get("fx_add", []):
                    if f not in fx:
                        fx.append(f)
    return {"genre": genre, "track": track, "label": plan["label"], "mood": plan["mood"], "particle": plan["particle"], "fx": fx[:3],
            "mods": mods, "scores": scores, "tags": sorted(tags), "blob": blob}


# ───────────────────────── 找特效落點與臉部偵測 ─────────────────────────

_FACE_DETECTOR: Any = False   # False＝尚未載入；None＝無模型或無法載入


def detect_face(img: Image.Image) -> list[float] | None:
    """用專案內建的動漫臉框模型（models/anime_face/model.onnx）偵測主要臉部 [x0, y0, x1, y1]（0..1）。
    找不到模型或沒有 onnxruntime 時安全回傳 None。"""
    global _FACE_DETECTOR
    if _FACE_DETECTOR is False:
        _FACE_DETECTOR = None
        try:
            root = Path(__file__).resolve().parent.parent
            model_path = root / "models" / "anime_face" / "model.onnx"
            if model_path.is_file():
                from vendor.t2c.extra import face_detect
                if face_detect.available():
                    _FACE_DETECTOR = face_detect.FaceDetector(model_path)
        except Exception:
            _FACE_DETECTOR = None
    if _FACE_DETECTOR is None:
        return None
    try:
        hits = _FACE_DETECTOR.detect(img)
    except Exception:
        return None
    if not hits:
        return None
    best = max(hits, key=lambda h: float(h.get("score", 0.0)))
    return [round(float(v), 4) for v in best["box"]]


def hot_spot(img: Image.Image) -> tuple[float, float]:
    """找最像火光／爆炸的暖亮區塊（粗略），回傳 0..1 座標；找不到回中心。"""
    a = np.asarray(img.convert("RGB").resize((64, 36), Image.BILINEAR), dtype=np.float32)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    score = np.clip((r - 200) / 55, 0, 1) * np.clip((g - 110) / 90, 0, 1) * np.clip((150 - b) / 90, 0, 1)
    if score.max() < 0.25:
        return 0.5, 0.45
    # 取分數最高的 3×3 鄰域中心
    best, pos = -1.0, (0, 0)
    for y in range(1, 35):
        for x in range(1, 63):
            v = score[y - 1:y + 2, x - 1:x + 2].sum()
            if v > best:
                best, pos = v, (x, y)
    return (pos[0] + 0.5) / 64, (pos[1] + 0.5) / 36


# ───────────────────────── 劇本模板（繁中，無 LLM） ─────────────────────────

NARRATION = {
    "sword": [
        "刀鋒出鞘的聲音劃破寂靜，空氣像被繃緊的弦。",
        "{who}穩住呼吸，雙眼鎖定前方，所有的聲音都退到很遠的地方。",
        "下一瞬間，刀光閃過。",
        "餘波散去，只剩刀鋒上殘留的光。",
    ],
    "gun": [
        "槍口微微下壓，{who}的視線沒有離開目標。",
        "扳機扣下，火光與槍聲同時炸開。",
        "彈殼在空中翻轉，硝煙慢慢散開。",
        "{who}再次換位，繼續逼近。",
    ],
    "mecha": [
        "金屬關節發出低沉的聲響，機體緩緩舉起武器。",
        "瞄準系統鎖定目標，鎖定框在畫面中收緊。",
        "火線掃過街道，碎石與硝煙翻湧。",
        "戰況還沒有結束，機體重新調整了姿態。",
    ],
    "space": [
        "艦隊在星空下排開陣列，艦首的能量砲開始充能。",
        "主砲齊射，光束劃過黑暗的真空。",
        "命中。爆炸的光在艦體另一側亮起。",
        "戰場重新歸於寂靜，只剩殘骸在漂流。",
    ],
    "drama": [
        "室內安靜下來，窗外的光線緩緩移動。",
        "{who}微微抬起視線，空氣裡多了幾分說不出口的悸動。",
        "短暫的沉默拉長了距離，只聽得見彼此的呼吸聲。",
        "那一瞬間的神情，靜靜停留在畫面裡。",
    ],
    "adult": [
        "室內的燈光柔和地垂落，距離在呼吸之間一點點拉近。",
        "{who}的臉頰染上微紅，吐息逐漸變得急促。",
        "節奏加快，視野在貼近與顫動之中慢慢失焦。",
        "在一陣耀眼的白光與餘韻裡，呼吸久久未能平復。",
    ],
}


def _cameras(w: int, h: int, face_box: list[float] | None = None) -> list[dict[str, Any]]:
    cams = [{"id": "full", "label": "全景", "x": 0.5, "y": 0.5, "zoom": 1.0}]
    if face_box:
        fx = round((face_box[0] + face_box[2]) / 2, 3)
        fy = round((face_box[1] + face_box[3]) / 2, 3)
        fw = max(0.08, face_box[2] - face_box[0])
        fzoom = round(max(1.45, min(2.4, 0.65 / fw)), 2)
        cams.append({"id": "face", "label": "臉部特寫", "x": fx, "y": fy, "zoom": fzoom})
    if h >= w:  # 直幅：上半身／下半身特寫
        cams += [{"id": "upper", "label": "上半身", "x": 0.5, "y": 0.28, "zoom": 1.7},
                 {"id": "lower", "label": "下半身", "x": 0.5, "y": 0.72, "zoom": 1.7}]
    else:       # 橫幅：左右焦點
        cams += [{"id": "left", "label": "左側", "x": 0.25, "y": 0.5, "zoom": 1.6},
                 {"id": "right", "label": "右側", "x": 0.75, "y": 0.5, "zoom": 1.6}]
    return cams


def build_script(info: dict[str, Any], spot: tuple[float, float], size: tuple[int, int], who: str = "她",
                 face_box: list[float] | None = None) -> list[dict[str, Any]]:
    genre = info["genre"]
    track = info.get("track") or GENRES.get(genre, {}).get("track", "drama")
    lines = [t.format(who=who) for t in NARRATION[genre]]
    w, h = size
    portrait = h >= w
    cams = ["full", "face" if face_box else ("upper" if portrait else "left"), "lower" if portrait else "right", "full"]
    if face_box:
        fx = round((face_box[0] + face_box[2]) / 2, 3)
        fy = round((face_box[1] + face_box[3]) / 2, 3)
        by = round(face_box[1] + (face_box[3] - face_box[1]) * 0.56, 3)
        brad = round(max(0.032, min(0.11, (face_box[2] - face_box[0]) * 0.22)), 4)
    else:
        fx, fy, by, brad = 0.5, 0.30, 0.30, 0.055
    if track == "drama":
        return [
            {"speaker": "旁白", "text": lines[0], "camera": "full", "mood": info["mood"], "particle": info["particle"], "talk": False},
            {"speaker": "旁白", "text": lines[1], "camera": cams[1], "mood": info["mood"], "particle": info["particle"],
             "fx": [{"type": "blush", "ax": fx, "ay": by, "radius": brad, "level": 1}, {"type": "onomato", "text": "噗通…", "x": 0.72, "y": 0.28}], "talk": False},
            {"speaker": "旁白", "text": lines[2], "camera": cams[1], "mood": "dreamy", "particle": "bokeh",
             "fx": {"type": "heartbeat"}, "talk": False},
            {"speaker": "旁白", "text": lines[3], "camera": "full", "mood": info["mood"], "particle": info["particle"], "talk": False},
        ]
    if track == "adult":
        # 局部放大鏡預設避開臉部（若臉在下半部則放上半部焦點，否則放中下焦點）
        loupe_y = 0.34 if fy > 0.55 else 0.62
        splash_y = round(min(0.88, max(0.18, fy + 0.04)), 3)
        return [
            {"speaker": "旁白", "text": lines[0], "camera": "full", "mood": "indoor_night", "particle": "bokeh",
             "rhythm": 1, "breath_rate": 1.15, "talk": False},
            {"speaker": "旁白", "text": lines[1], "camera": cams[1], "mood": "candle", "particle": "hearts",
             "rhythm": 2, "breath_rate": 1.5,
             "fx": [{"type": "blush", "ax": fx, "ay": by, "radius": brad, "level": 2}, {"type": "onomato", "text": "嗯…♡", "x": 0.74, "y": 0.26}], "talk": False},
            {"speaker": "旁白", "text": lines[2], "camera": "full", "mood": "dreamy", "particle": "steam",
             "rhythm": 3, "breath_rate": 1.9,
             "loupe": {"x": fx, "y": fy if face_box else loupe_y, "zoom": 2.1, "shape": "circle"},
             "fx": [{"type": "blush", "ax": fx, "ay": by, "radius": brad, "level": 3}, {"type": "onomato", "text": "咕啾…", "x": 0.28, "y": 0.58}], "talk": False},
            {"speaker": "旁白", "text": lines[3], "camera": "full", "mood": "dreamy", "particle": "hearts",
             "rhythm": 4, "breath_rate": 2.2,
             "fx": ["climax", {"type": "splash", "ax": fx, "ay": splash_y, "angle": -1.2}], "talk": False},
        ]
    fx_seq: list[Any] = [None, None, None, None]
    sx, sy = spot
    for i, f in enumerate(info["fx"]):
        slot = min(i + 1, 3) if len(info["fx"]) < 3 else i + 1
        if f in ("muzzle", "explosion", "impact", "lockon"):
            fx_seq[slot] = {"type": f, "x": round(sx, 3), "y": round(sy, 3)}
        elif f == "slash":
            fx_seq[slot] = {"type": "slash", "x": 0.5, "y": 0.45, "angle": -0.55}
        elif f == "beam":
            fx_seq[slot] = {"type": "beam", "x": round(max(0.05, sx - 0.45), 3), "y": round(sy, 3), "angle": 0.0}
        else:
            fx_seq[slot] = f
    moods = [info["mood"]] * 4
    if genre in ("sword", "gun", "mecha") and "explosion" in info["fx"]:
        moods[2] = "explosion"
    script = []
    for i in range(4):
        step: dict[str, Any] = {"speaker": "旁白", "text": lines[i], "camera": cams[i], "mood": moods[i],
                                "particle": info["particle"], "talk": False}
        if fx_seq[i]:
            step["fx"] = fx_seq[i]
        script.append(step)
    return script


# ───────────────────────── 對外入口 ─────────────────────────


def make_manifest(image: Image.Image, info: dict[str, Any], title: str, base_name: str, who: str = "她") -> dict[str, Any]:
    spot = hot_spot(image)
    face_box = detect_face(image)
    track = info.get("track") or GENRES.get(info["genre"], {}).get("track", "drama")
    is_adult = track == "adult"
    return {
        "format_version": 1, "id": safe_id(title, "scene"), "title": title, "base": base_name,
        "track": track,
        "adult_mode": is_adult,
        "groups": [],
        "cameras": _cameras(*image.size, face_box=face_box),
        "defaults": {"mood": info["mood"], "particle": info["particle"], "breathe": True, "breath_rate": 1.1 if is_adult else 0.9, "blink": False,
                     "rhythm": 1 if is_adult else 0, "jiggle": 0.65 if is_adult else 0.0, "mode": "avg"},
        "script": build_script(info, spot, image.size, who, face_box=face_box),
        "auto": {"genre": info["genre"], "track": track, "mods": info["mods"], "hot_spot": [round(spot[0], 3), round(spot[1], 3)], "face_box": face_box},
    }


def build_from_image(image_path: str | Path, out_html: str | Path, *, title: str | None = None, extra_text: str = "", allow_adult: bool = False) -> dict[str, Any]:
    src = Path(image_path)
    meta = read_prompt(src)
    info = classify(meta["positive"], extra_text, allow_adult=allow_adult)
    with tempfile.TemporaryDirectory(prefix="t2vn_auto_") as td:
        td_p = Path(td)
        with Image.open(src) as im:
            im = im.convert("RGB")
            im.save(td_p / "base.png")
            manifest = make_manifest(im, info, title or src.stem, "base.png")
        import json
        (td_p / DEFAULT_MANIFEST_NAME).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        out = pack_folder(td_p / DEFAULT_MANIFEST_NAME, out_html)
    return {"out": str(out), "genre": info["genre"], "label": info["label"], "mods": info["mods"], "mood": info["mood"],
            "particle": info["particle"], "fx": info["fx"], "hot_spot": manifest["auto"]["hot_spot"], "has_prompt": bool(meta["positive"])}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="單張圖 → 動作類 AVG HTML（規則式）")
    ap.add_argument("image")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default=None)
    ap.add_argument("--text", default="", help="補充文字描述（沒有內嵌 prompt 時用）")
    ap.add_argument("--adult", action="store_true", help="允許識別並套用成人向（NSFW）演出軌道")
    a = ap.parse_args(argv)
    print(build_from_image(a.image, a.out, title=a.title, extra_text=a.text, allow_adult=a.adult))


if __name__ == "__main__":
    main()
