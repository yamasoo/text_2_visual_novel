"""視覺實驗室「建議安裝的模型清單」與「本機部位自動偵測（臉／眼／口／胸／下陰／臀）」。

純 onnxruntime + numpy + Pillow（零 PyTorch 依賴）：
- 臉部與眼／口／雙頰：使用本機既有 ``models/anime_face/model.onnx``
- 胸／下陰／臀／腹：選裝輕量 NudeNet v3 ONNX（``models/body_parts/320n.onnx``，約 12 MB），
  透過設定頁「建議安裝的模型」一鍵下載後即可自動定位，供單圖動態／圖文差分／短篇共用。
"""
from __future__ import annotations

import shutil
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .errors import T2vnError

RECOMMENDED_MODELS: list[dict[str, Any]] = [
    {
        "id": "anime_face",
        "name": "動漫臉部偵測（anime_face ONNX）",
        "category": "部位偵測",
        "rel_path": "models/anime_face/model.onnx",
        "size_hint": "約 6 MB",
        "desc": "自動偵測動漫角色臉部框，用來對準臉部特寫、臉紅位置與臉紅自動縮放、眼口區域推算。",
        "url": "",
        "adult": False,
    },
    {
        "id": "nudenet_320n",
        "name": "身體部位偵測（NudeNet v3 320n ONNX）",
        "category": "部位偵測（含 NSFW）",
        "rel_path": "models/body_parts/320n.onnx",
        "size_hint": "約 12 MB",
        "desc": "輕量 ONNX 偵測臉、胸、下陰、臀、腹位置，自動生成局部彈性遮罩（jiggle）、飛濺起點與放大鏡中心。",
        "url": "https://huggingface.co/zhangsongbo365/nudenet_onnx/resolve/main/320n.onnx",
        "adult": True,
    },
    {
        "id": "wd14_eva02_v3",
        "name": "圖片標籤反推（WD14 EVA02-Large v3 ONNX）",
        "category": "標籤反推（0 VRAM）",
        "rel_path": "models/wd14/wd-eva02-large-tagger-v3/model.onnx",
        "alt_rel_path": "../novel-studio/models/wd14/wd-eva02-large-tagger-v3/model.onnx",
        "size_hint": "約 1.2 GB",
        "desc": "無原圖 Prompt 時自動從圖片反推 Danbooru 標籤（體位、服裝、視角、表情），供單圖動態循環編排與圖文差分使用。",
        "url": "https://huggingface.co/SmilingWolf/wd-eva02-large-tagger-v3/resolve/main/model.onnx",
        "extra_files": [
            {
                "rel_path": "models/wd14/wd-eva02-large-tagger-v3/selected_tags.csv",
                "url": "https://huggingface.co/SmilingWolf/wd-eva02-large-tagger-v3/resolve/main/selected_tags.csv",
            }
        ],
        "adult": False,
    },
]

# NudeNet v3 標準 18 類標籤順序
_NUDENET_LABELS = [
    "FEMALE_GENITALIA_COVERED",
    "FACE_FEMALE",
    "BUTTOCKS_EXPOSED",
    "FEMALE_BREAST_EXPOSED",
    "FEMALE_GENITALIA_EXPOSED",
    "MALE_BREAST_EXPOSED",
    "ANUS_EXPOSED",
    "FEET_EXPOSED",
    "BELLY_COVERED",
    "FEET_COVERED",
    "ARMPITS_COVERED",
    "ARMPITS_EXPOSED",
    "FACE_MALE",
    "BELLY_EXPOSED",
    "MALE_GENITALIA_EXPOSED",
    "WARM_AREA",
    "FEMALE_BREAST_COVERED",
    "BUTTOCKS_COVERED",
]

_GROUP_MAP = {
    "FEMALE_BREAST_EXPOSED": "breast",
    "FEMALE_BREAST_COVERED": "breast",
    "FEMALE_GENITALIA_EXPOSED": "genitalia",
    "FEMALE_GENITALIA_COVERED": "genitalia",
    "MALE_GENITALIA_EXPOSED": "genitalia",
    "ANUS_EXPOSED": "genitalia",
    "BUTTOCKS_EXPOSED": "buttocks",
    "BUTTOCKS_COVERED": "buttocks",
    "BELLY_EXPOSED": "belly",
    "FACE_FEMALE": "face",
    "FACE_MALE": "face",
}

_NUDENET_SESS: dict[str, Any] = {"path": "", "sess": None}
_WD14_SESS: dict[str, Any] = {"path": "", "sess": None, "tags": None}


class DetectError(T2vnError):
    """模型下載或部位偵測失敗。"""


def _resolve_model_file(project_root: Path, item: dict[str, Any]) -> Path:
    fp = project_root / item["rel_path"]
    if fp.is_file() and fp.stat().st_size > 100_000:
        return fp
    alt = item.get("alt_rel_path")
    if alt:
        cand = (project_root / alt).resolve()
        if cand.is_file() and cand.stat().st_size > 100_000:
            return cand
    return fp


def recommended_status(project_root: Path, *, adult_mode: bool = False) -> list[dict[str, Any]]:
    """回傳建議安裝的模型清單與目前安裝狀態。"""
    has_ort = True
    try:
        import onnxruntime  # noqa: F401
    except Exception:
        has_ort = False
    out: list[dict[str, Any]] = []
    for item in RECOMMENDED_MODELS:
        if item.get("adult") and not adult_mode:
            continue
        fp = _resolve_model_file(project_root, item)
        installed = fp.is_file() and fp.stat().st_size > 100_000
        out.append({
            **item,
            "installed": installed,
            "path": str(fp),
            "size_mb": round(fp.stat().st_size / (1024 * 1024), 1) if installed else 0.0,
            "onnxruntime_ok": has_ort,
            "can_download": bool(item.get("url")),
        })
    return out


def _download_file(url: str, dest: Path, min_bytes: int = 10_000) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "T2VN/1.0"})
        with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as out_fp:
            shutil.copyfileobj(resp, out_fp)
        if tmp.stat().st_size < min_bytes:
            raise DetectError("下載檔案過小，可能連結異常")
        tmp.replace(dest)
    except Exception as exc:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise DetectError(f"下載失敗：{exc}") from exc


def download_recommended(config: Any, project_root: Path, model_id: str) -> dict[str, Any]:
    """一鍵下載建議安裝的 ONNX 模型到專案 models/ 目錄。"""
    item = next((m for m in RECOMMENDED_MODELS if m["id"] == model_id), None)
    if item is None:
        raise DetectError(f"未知的建議模型：{model_id}")
    url = str(item.get("url") or "").strip()
    if not url:
        raise DetectError(f"{item['name']} 沒有提供線上自動下載連結")
    dest = project_root / item["rel_path"]
    config.assert_writable(dest)
    _download_file(url, dest, min_bytes=100_000)
    for ef in item.get("extra_files") or []:
        edest = project_root / ef["rel_path"]
        config.assert_writable(edest)
        _download_file(ef["url"], edest, min_bytes=1000)
    return {"ok": True, "id": model_id, "path": str(dest), "size_mb": round(dest.stat().st_size / (1024 * 1024), 1)}


def _nms(boxes: list[tuple[float, float, float, float, float, str]], iou_th: float = 0.45) -> list[dict[str, Any]]:
    boxes = sorted(boxes, key=lambda b: b[4], reverse=True)
    kept: list[tuple[float, float, float, float, float, str]] = []
    for b in boxes:
        dup = False
        for k in kept:
            if k[5] != b[5]:
                continue
            ix0, iy0 = max(b[0], k[0]), max(b[1], k[1])
            ix1, iy1 = min(b[2], k[2]), min(b[3], k[3])
            inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
            a1 = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
            a2 = max(1e-6, (k[2] - k[0]) * (k[3] - k[1]))
            if inter / (a1 + a2 - inter + 1e-6) > iou_th:
                dup = True
                break
        if not dup:
            kept.append(b)
    return [
        {"group": g, "score": round(sc, 3), "box": [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]}
        for (x0, y0, x1, y1, sc, g) in kept
    ]


def _run_nudenet(img: Image.Image, model_path: Path, conf: float = 0.28) -> list[dict[str, Any]]:
    if not model_path.is_file():
        return []
    try:
        import onnxruntime as ort
    except Exception:
        return []
    if _NUDENET_SESS["path"] != str(model_path) or _NUDENET_SESS["sess"] is None:
        _NUDENET_SESS["sess"] = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        _NUDENET_SESS["path"] = str(model_path)
    sess = _NUDENET_SESS["sess"]
    inp_name = sess.get_inputs()[0].name
    iw, ih = img.size
    size = 320
    scale = min(size / iw, size / ih)
    nw, nh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
    resized = img.convert("RGB").resize((nw, nh), Image.BILINEAR)
    canvas = Image.new("RGB", (size, size), (0, 0, 0))
    px_off, py_off = (size - nw) // 2, (size - nh) // 2
    canvas.paste(resized, (px_off, py_off))
    arr = np.asarray(canvas, dtype=np.float32) / 255.0
    arr = np.transpose(arr, (2, 0, 1))[None, ...]  # (1, 3, 320, 320)
    preds = sess.run(None, {inp_name: arr})[0]
    if preds.ndim == 3:
        preds = np.transpose(preds[0], (1, 0))  # (N, 4+C)
    raw: list[tuple[float, float, float, float, float, str]] = []
    for row in preds:
        scores = row[4:]
        if len(scores) == 0:
            continue
        cls_id = int(np.argmax(scores))
        sc = float(scores[cls_id])
        if sc < conf or cls_id >= len(_NUDENET_LABELS):
            continue
        group = _GROUP_MAP.get(_NUDENET_LABELS[cls_id])
        if not group:
            continue
        cx, cy, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
        x0 = max(0.0, min(1.0, ((cx - bw / 2) - px_off) / nw))
        y0 = max(0.0, min(1.0, ((cy - bh / 2) - py_off) / nh))
        x1 = max(0.0, min(1.0, ((cx + bw / 2) - px_off) / nw))
        y1 = max(0.0, min(1.0, ((cy + bh / 2) - py_off) / nh))
        if x1 - x0 > 0.01 and y1 - y0 > 0.01:
            raw.append((x0, y0, x1, y1, sc, group))
    return _nms(raw)


def detect_parts(img: Image.Image, project_root: Path, *, adult_mode: bool = False) -> dict[str, Any]:
    """對圖片執行臉部＋眼口推算＋（若有安裝 320n.onnx）胸／下陰／臀部位偵測，回傳標準化框與建議 fx_anchors。"""
    from t2vn_cg import auto_scene

    parts: dict[str, list[list[float]]] = {}
    face_box = auto_scene.detect_face(img)
    if face_box:
        fx0, fy0, fx1, fy1 = [round(float(v), 4) for v in face_box]
        fw, fh = fx1 - fx0, fy1 - fy0
        parts["face"] = [[fx0, fy0, fx1, fy1]]
        # 由動漫臉部比例推算眼、口、雙頰框
        parts["eyes"] = [[round(fx0 + fw * 0.14, 4), round(fy0 + fh * 0.34, 4), round(fx1 - fw * 0.14, 4), round(fy0 + fh * 0.56, 4)]]
        parts["mouth"] = [[round(fx0 + fw * 0.32, 4), round(fy0 + fh * 0.68, 4), round(fx1 - fw * 0.32, 4), round(fy0 + fh * 0.86, 4)]]
        parts["cheeks"] = [[round(fx0 + fw * 0.16, 4), round(fy0 + fh * 0.52, 4), round(fx1 - fw * 0.16, 4), round(fy0 + fh * 0.72, 4)]]

    nude_path = project_root / "models" / "body_parts" / "320n.onnx"
    body_model_ready = nude_path.is_file()
    if adult_mode and body_model_ready:
        for det in _run_nudenet(img, nude_path):
            parts.setdefault(det["group"], []).append(det["box"])

    # 自動推算推薦的特效錨點（blush / splash / loupe）
    anchors: dict[str, list[float]] = {}
    if parts.get("cheeks"):
        b = parts["cheeks"][0]
        anchors["blush"] = [round((b[0] + b[2]) / 2, 3), round((b[1] + b[3]) / 2, 3)]
    elif parts.get("face"):
        b = parts["face"][0]
        anchors["blush"] = [round((b[0] + b[2]) / 2, 3), round(b[1] + (b[3] - b[1]) * 0.6, 3)]

    if parts.get("genitalia"):
        b = parts["genitalia"][0]
        anchors["loupe"] = [round((b[0] + b[2]) / 2, 3), round((b[1] + b[3]) / 2, 3)]
        anchors["splash"] = [round((b[0] + b[2]) / 2, 3), round(max(0.05, b[1]), 3)]
    elif parts.get("breast"):
        b = parts["breast"][0]
        anchors["loupe"] = [round((b[0] + b[2]) / 2, 3), round((b[1] + b[3]) / 2, 3)]
        anchors["splash"] = [round((b[0] + b[2]) / 2, 3), round((b[1] + b[3]) / 2, 3)]
    elif parts.get("mouth"):
        b = parts["mouth"][0]
        anchors["splash"] = [round((b[0] + b[2]) / 2, 3), round((b[1] + b[3]) / 2, 3)]
        anchors["loupe"] = [round((b[0] + b[2]) / 2, 3), round((b[1] + b[3]) / 2, 3)]

    return {
        "parts": parts,
        "fx_anchors": anchors,
        "face_box": parts["face"][0] if parts.get("face") else None,
        "body_model_ready": body_model_ready,
    }


def make_jiggle_mask_from_parts(size: tuple[int, int], parts: dict[str, list[list[float]]]) -> Image.Image | None:
    """由偵測到的胸部／臀部框自動產生羽化後的局部彈性遮罩（L 模式）。"""
    boxes = (parts.get("breast") or []) + (parts.get("buttocks") or [])
    if not boxes:
        return None
    w, h = size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    for b in boxes:
        x0, y0, x1, y1 = int(b[0] * w), int(b[1] * h), int(b[2] * w), int(b[3] * h)
        draw.ellipse((x0, y0, x1, y1), fill=255)
    blur = max(6.0, min(w, h) * 0.025)
    return mask.filter(ImageFilter.GaussianBlur(blur))


def _find_wd14_files(project_root: Path) -> tuple[Path | None, Path | None]:
    """自動尋找 WD14 ONNX 與 selected_tags.csv（同時檢查專案 models/wd14 與同層 novel-studio/models/wd14）。"""
    roots = [project_root / "models" / "wd14", project_root.parent / "novel-studio" / "models" / "wd14"]
    for base in roots:
        if not base.is_dir():
            continue
        for cand in [base / "wd-eva02-large-tagger-v3", *sorted(base.iterdir())]:
            if not cand.is_dir():
                continue
            onnx_p = cand / "model.onnx"
            csv_p = cand / "selected_tags.csv"
            if onnx_p.is_file() and onnx_p.stat().st_size > 10_000_000 and csv_p.is_file():
                return onnx_p, csv_p
    return None, None


def wd14_tag_image(img: Image.Image, project_root: Path, *, threshold: float = 0.35, max_tags: int = 36) -> dict[str, Any]:
    """使用本機 WD14 ONNX（0 VRAM）從圖片反推 Danbooru 標籤。"""
    import csv

    onnx_p, csv_p = _find_wd14_files(project_root)
    if not onnx_p or not csv_p:
        raise DetectError("尚未安裝 WD14 模型（model.onnx）；請到「設定 → 一般與路徑 → 建議安裝的模型」一鍵下載。")
    try:
        import onnxruntime as ort
    except Exception as exc:
        raise DetectError("環境缺少 onnxruntime，無法執行 WD14 反推") from exc

    if _WD14_SESS["path"] != str(onnx_p) or _WD14_SESS["sess"] is None:
        _WD14_SESS["sess"] = ort.InferenceSession(str(onnx_p), providers=["CPUExecutionProvider"])
        _WD14_SESS["path"] = str(onnx_p)
        tags_meta: list[tuple[str, int]] = []
        with open(csv_p, "r", encoding="utf-8") as fp:
            reader = csv.reader(fp)
            next(reader, None)  # skip header
            for row in reader:
                if len(row) >= 3:
                    tags_meta.append((row[1].strip().replace("_", " "), int(row[2])))
        _WD14_SESS["tags"] = tags_meta

    sess = _WD14_SESS["sess"]
    tags_meta = _WD14_SESS["tags"]
    inp = sess.get_inputs()[0]
    side = int(inp.shape[1]) if len(inp.shape) >= 3 and isinstance(inp.shape[1], int) else 448

    # WD14 標準前處理：白底置中縮放 + RGB→BGR 浮點 0..255
    rgb = img.convert("RGB")
    scale = min(side / rgb.width, side / rgb.height)
    nw, nh = max(1, int(round(rgb.width * scale))), max(1, int(round(rgb.height * scale)))
    resized = rgb.resize((nw, nh), Image.BICUBIC)
    canvas = Image.new("RGB", (side, side), (255, 255, 255))
    canvas.paste(resized, ((side - nw) // 2, (side - nh) // 2))
    arr = np.asarray(canvas, dtype=np.float32)[:, :, ::-1]  # RGB -> BGR
    probs = sess.run(None, {inp.name: arr[None, ...]})[0][0]

    picked: list[tuple[float, str]] = []
    for idx, (tname, cat) in enumerate(tags_meta):
        if idx >= len(probs):
            break
        if cat == 0 and float(probs[idx]) >= threshold:
            picked.append((float(probs[idx]), tname))
    picked.sort(reverse=True)
    tags = [t for _, t in picked[:max_tags]]
    return {"tags": tags, "prompt": ", ".join(tags), "model": onnx_p.parent.name}
