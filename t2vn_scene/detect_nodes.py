"""ComfyUI 節點：動漫臉部偵測（臉、眼、口、臉頰的遮罩）。

用 YOLOv8 動漫臉框模型（deepghs/anime_face_detection，MIT）的 ONNX，純 onnxruntime，CPU 就跑得動。
眼、口、臉頰的位置由臉框按動漫臉的比例推算（不是另外偵測），所以是「大致位置」：夠給區域重繪、眨眼說話用，
位置不準時可以再接手塗遮罩修正。

模型放在 ComfyUI/models/anime_face/model.onnx（或同資料夾的其他 .onnx）；沒有的話勾「auto_download」會自動下載（約 45 MB）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import numpy as np

CATEGORY = "t2vn/scene"
MODEL_URL = "https://huggingface.co/deepghs/anime_face_detection/resolve/main/face_detect_v1.4_s/model.onnx"
DEFAULT_THRESHOLD = 0.307          # 模型卡上 v1.4_s 的 F1 最佳門檻
DEFAULT_IOU = 0.7
NO_MODEL = "（找不到模型：請勾 auto_download 或放到 models/anime_face/）"
WHICH = ["最大的臉", "分數最高的臉", "全部的臉"]

# 眼、口、臉頰占臉框的比例（x0, y0, x1, y1）。動漫臉的五官位置相當一致，所以可以用比例推算。
PARTS = {"eyes": (0.14, 0.34, 0.86, 0.56), "mouth": (0.32, 0.68, 0.68, 0.86), "cheeks": (0.16, 0.52, 0.84, 0.72)}

_SESSIONS: dict[str, Any] = {}


class FaceDetectError(RuntimeError):
    pass


def models_dirs() -> list[Path]:
    """可能放模型的資料夾（ComfyUI 的 models/anime_face、models/t2vn，加上環境變數 T2VN_FACE_MODEL_DIR）。"""
    out: list[Path] = []
    env = os.environ.get("T2VN_FACE_MODEL_DIR", "").strip()
    if env:
        out.append(Path(env))
    try:
        import folder_paths  # ComfyUI

        base = Path(folder_paths.models_dir)
    except Exception:  # noqa: BLE001 — 在 ComfyUI 之外（測試）
        base = Path.cwd() / "models"
    out += [base / "anime_face", base / "t2vn"]
    return out


def find_models() -> list[str]:
    names: list[str] = []
    for d in models_dirs():
        if d.is_dir():
            names += [p.relative_to(d).as_posix() for p in sorted(d.rglob("*.onnx"))]
    return names


def resolve_model(name: str) -> Path | None:
    for d in models_dirs():
        if (d / name).is_file():
            return d / name
    return None


def download_model() -> Path:
    import urllib.request

    dest = models_dirs()[-2] / "model.onnx" if len(models_dirs()) >= 2 else Path("models/anime_face/model.onnx")
    if dest.is_file():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    try:
        with urllib.request.urlopen(MODEL_URL) as resp, open(tmp, "wb") as fh:
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise FaceDetectError("下載模型失敗：%s（%s）。請自己下載後放到 %s" % (MODEL_URL, exc, dest)) from exc
    tmp.replace(dest)
    return dest


# ───────────── 偵測（YOLOv8 ONNX：輸出 (1, 5, N)＝cx, cy, w, h, 分數）─────────────
def letterbox(rgb: np.ndarray, size: int) -> tuple[np.ndarray, float]:
    """等比縮到 size×size 以內貼在左上角，其餘補灰（114）。"""
    from PIL import Image

    h, w = rgb.shape[:2]
    scale = min(size / w, size / h)
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    canvas = Image.new("RGB", (size, size), (114, 114, 114))
    canvas.paste(Image.fromarray(rgb).resize((nw, nh), Image.BILINEAR), (0, 0))
    return np.asarray(canvas, dtype=np.uint8), scale


def _nms(boxes: np.ndarray, scores: np.ndarray, iou: float) -> list[int]:
    order = scores.argsort()[::-1]
    keep: list[int] = []
    area = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    while order.size:
        i = order[0]
        keep.append(int(i))
        if order.size == 1:
            break
        rest = order[1:]
        xx0, yy0 = np.maximum(boxes[i, 0], boxes[rest, 0]), np.maximum(boxes[i, 1], boxes[rest, 1])
        xx1, yy1 = np.minimum(boxes[i, 2], boxes[rest, 2]), np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.clip(xx1 - xx0, 0, None) * np.clip(yy1 - yy0, 0, None)
        order = rest[inter / np.maximum(area[i] + area[rest] - inter, 1e-9) <= iou]
    return keep


def decode(output: Any, scale: float, width: int, height: int, threshold: float, iou: float) -> list[dict[str, Any]]:
    arr = np.asarray(output, dtype=np.float32)
    if arr.ndim == 3:
        arr = arr[0]
    if arr.ndim != 2 or 5 not in arr.shape:
        raise FaceDetectError("模型輸出的形狀不對：%r（要 (1, 5, N)，請確認是 YOLOv8 動漫臉框模型）" % (tuple(np.shape(output)),))
    if arr.shape[0] == 5 and arr.shape[1] != 5:
        arr = arr.T
    scores = arr[:, 4:].max(axis=1)
    keep = scores >= threshold
    arr, scores = arr[keep], scores[keep]
    if not len(arr):
        return []
    cx, cy, bw, bh = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
    boxes = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], axis=1) / scale
    hits = []
    for i in _nms(boxes, scores, iou):
        x0, y0, x1, y1 = boxes[i]
        box = [max(0.0, x0 / width), max(0.0, y0 / height), min(1.0, x1 / width), min(1.0, y1 / height)]
        if box[2] - box[0] > 0.002 and box[3] - box[1] > 0.002:
            hits.append({"box": [float(v) for v in box], "score": float(scores[i])})
    return hits


def _session(path: Path):
    key = str(path)
    if key not in _SESSIONS:
        try:
            import onnxruntime
        except ImportError as exc:
            raise FaceDetectError("缺少 onnxruntime：請在 ComfyUI 的 Python 執行 pip install onnxruntime") from exc
        try:
            _SESSIONS[key] = onnxruntime.InferenceSession(key, providers=["CPUExecutionProvider"])
        except Exception as exc:  # noqa: BLE001 — onnxruntime 的錯誤類別各版本不同
            raise FaceDetectError("載入模型失敗：%s（%s）" % (path, exc)) from exc
    return _SESSIONS[key]


def detect_faces(rgb: np.ndarray, model_path: Path, threshold: float = DEFAULT_THRESHOLD, iou: float = DEFAULT_IOU, session: Any = None) -> list[dict[str, Any]]:
    """rgb: HxWx3 uint8 → [{"box": 比例框, "score": 分數}]（分數高的在前）。session 可換成假的（測試用）。"""
    session = session or _session(model_path)
    inp = session.get_inputs()[0]
    shape = list(getattr(inp, "shape", []) or [])
    side = int(shape[-1]) if len(shape) == 4 and isinstance(shape[-1], int) and shape[-1] > 0 else 640
    h, w = rgb.shape[:2]
    arr, scale = letterbox(rgb, side)
    tensor = (arr.astype(np.float32) / 255.0).transpose(2, 0, 1)[None]
    out = session.run(None, {inp.name: tensor})[0]
    return sorted(decode(out, scale, w, h, threshold, iou), key=lambda x: -x["score"])


def pick_faces(hits: list[dict[str, Any]], which: str) -> list[dict[str, Any]]:
    if not hits:
        return []
    if which == WHICH[2]:
        return hits
    if which == WHICH[1]:
        return [hits[0]]
    return [max(hits, key=lambda h: (h["box"][2] - h["box"][0]) * (h["box"][3] - h["box"][1]))]


def part_box(face: list[float], part: str) -> list[float]:
    fx0, fy0, fx1, fy1 = face
    fw, fh = fx1 - fx0, fy1 - fy0
    a, b, c, d = PARTS[part]
    return [fx0 + fw * a, fy0 + fh * b, fx0 + fw * c, fy0 + fh * d]


def box_mask(size: tuple[int, int], boxes: list[list[float]], round_corners: bool = True, feather: float = 0.0) -> np.ndarray:
    """比例框 → 全圖尺寸的遮罩（float 0–1）。round_corners＝橢圓（眼、口、臉頰），否則矩形（臉）。"""
    from PIL import Image, ImageDraw, ImageFilter

    w, h = size
    im = Image.new("L", (w, h), 0)
    dr = ImageDraw.Draw(im)
    for x0, y0, x1, y1 in boxes:
        rect = (x0 * w, y0 * h, x1 * w, y1 * h)
        dr.ellipse(rect, fill=255) if round_corners else dr.rectangle(rect, fill=255)
    if feather > 0:
        im = im.filter(ImageFilter.GaussianBlur(max(0.5, feather * min(w, h))))
    return np.asarray(im, dtype=np.float32) / 255.0


def build_masks(size: tuple[int, int], faces: list[dict[str, Any]], feather: float = 0.0) -> dict[str, np.ndarray]:
    fb = [f["box"] for f in faces]
    return {"face": box_mask(size, fb, round_corners=False, feather=feather),
            **{p: box_mask(size, [part_box(b, p) for b in fb], feather=feather) for p in PARTS}}


class T2VNFaceDetect:
    """臉部偵測（動漫）：找出臉，輸出臉、眼、口、臉頰的遮罩（全圖尺寸，白＝該部位）。
    眼、口、臉頰是由臉框按動漫臉的比例推算的大致位置。可直接接「區域裁切」做眨眼／說話的局部重繪，或接「場景組裝」的眼口遮罩；
    位置不準就改用手塗遮罩（LoadImage 右鍵 Open in MaskEditor）。"""

    @classmethod
    def INPUT_TYPES(cls):
        models = find_models() or [NO_MODEL]
        return {"required": {
            "image": ("IMAGE",),
            "model": (models, {"default": models[0], "tooltip": "動漫臉框偵測模型（YOLOv8 ONNX），放在 ComfyUI/models/anime_face/"}),
            "which": (WHICH, {"default": WHICH[0], "tooltip": "圖裡有多張臉時用哪一張；選「全部」會把每張臉都做進遮罩"}),
            "threshold": ("FLOAT", {"default": DEFAULT_THRESHOLD, "min": 0.05, "max": 0.95, "step": 0.01, "tooltip": "偵測門檻：找不到臉就調低，抓到不是臉的東西就調高"}),
        }, "optional": {
            "feather": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 0.1, "step": 0.005, "tooltip": "遮罩邊緣羽化（占圖片短邊的比例）。0＝硬邊"}),
            "auto_download": ("BOOLEAN", {"default": False, "tooltip": "找不到模型時自動從 Hugging Face 下載（約 45 MB，需要連網）"}),
        }}

    RETURN_TYPES = ("MASK", "MASK", "MASK", "MASK", "STRING", "INT")
    RETURN_NAMES = ("face_mask", "eyes_mask", "mouth_mask", "cheeks_mask", "face_boxes", "face_count")
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, image, model, which, threshold, feather=0.0, auto_download=False):
        import torch

        a = image.detach().cpu().numpy() if hasattr(image, "detach") else np.asarray(image)
        a = a[0] if a.ndim == 4 else a
        rgb = np.clip(a[..., :3] * 255.0 + 0.5, 0, 255).astype(np.uint8)
        path = resolve_model(model) if model != NO_MODEL else None
        if path is None:
            if not auto_download:
                raise FaceDetectError("找不到臉框偵測模型。請把 YOLOv8 動漫臉框的 model.onnx 放到 ComfyUI/models/anime_face/，或勾選 auto_download（需要連網）。\n模型：%s" % MODEL_URL)
            path = download_model()
        faces = pick_faces(detect_faces(rgb, path, float(threshold)), which)
        h, w = rgb.shape[:2]
        masks = build_masks((w, h), faces, float(feather))
        t = lambda m: torch.from_numpy(m)[None, ...]
        boxes = json.dumps([[round(v, 4) for v in f["box"]] for f in faces])
        return (t(masks["face"]), t(masks["eyes"]), t(masks["mouth"]), t(masks["cheeks"]), boxes, len(faces))
