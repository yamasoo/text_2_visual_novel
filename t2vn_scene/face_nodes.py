"""遮罩與眼口節點：擺動遮罩整理、臉部轉正裁切與貼回（給重繪眨眼／開口用，臥姿、側臉也適用）。

純 numpy／OpenCV，不依賴 ComfyUI；節點在 nodes.py 註冊。
"""
from __future__ import annotations

import math

import numpy as np


def _m(t):
    a = t.detach().cpu().numpy() if hasattr(t, "detach") else np.asarray(t)
    a = a.astype(np.float32)
    return a[0] if a.ndim == 3 else a


def _img(t):
    a = t.detach().cpu().numpy() if hasattr(t, "detach") else np.asarray(t)
    return a[0] if a.ndim == 4 else a


def _out_mask(a):
    import torch

    return torch.from_numpy(np.clip(a, 0, 1).astype(np.float32))[None, ...]


def _out_img(a):
    import torch

    return torch.from_numpy(np.clip(a, 0, 1).astype(np.float32))[None, ...]


MODES = ["手塗∩自動（推薦）", "只用手塗", "只用自動"]


def motion_mask(auto=None, paint=None, skin=None, protect=None, mode=MODES[0], min_area=0.1, shrink=0, feather=0, person=None, edge_band=0.0, extra=None):
    """整理擺動遮罩。auto＝自動的頭髮＋衣服；paint＝MaskEditor 手塗（白＝允許動）；skin、protect 會被扣掉。"""
    import cv2

    ref = next((x for x in (auto, paint, skin, protect) if x is not None), None)
    if ref is None:
        raise ValueError("至少要接一個遮罩")
    h, w = _m(ref).shape
    rs = lambda x: cv2.resize(_m(x), (w, h), interpolation=cv2.INTER_LINEAR) if x is not None else None
    a, p, s, q = rs(auto), rs(paint), rs(skin), rs(protect)
    if mode == "只用手塗":
        base = p
    elif mode == "只用自動":
        base = a
    else:
        base = a if p is None else (p if a is None else np.minimum(a, p))
    e = rs(extra)
    if e is not None:                                  # 額外加進去的遮罩（例如手塗的衣服）：聯集
        base = e if base is None else np.maximum(base, e)
    if base is None:
        raise ValueError("模式「%s」需要接對應的遮罩" % mode)
    if not (base > 0.1).any():
        info = ", ".join("%s最大值 %.2f" % (k, float(_m(v).max())) for k, v in (("自動／頭髮", auto), ("手塗", paint), ("額外／衣服", extra)) if v is not None)
        raise ValueError("擺動遮罩是空的（%s）。代表塗的遮罩沒有傳進來：確認該 LoadImage 已在 MaskEditor 塗過並按 Save（影像欄是 clipspace/…painted-masked…），"
                         "且筆刷不透明度是 100%%；若只是想完全不擺動，請直接不要接擺動遮罩" % (info or "沒有輸入"))
    m = (base > 0.1).astype(np.uint8)
    for sub in (s, q):
        if sub is not None:
            m[sub > 0.5] = 0
    if min_area > 0 and m.any():
        n, lab, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
        keep = np.zeros(n, np.uint8)
        keep[1:] = (stats[1:, cv2.CC_STAT_AREA] >= (min_area / 100.0) * w * h).astype(np.uint8)
        m = keep[lab]
    if shrink > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * int(shrink) + 1,) * 2)
        m = cv2.erode(m, k)
    out = m.astype(np.float32)
    if person is not None and edge_band > 0:
        # 只讓「輪廓附近」會動：離人物輪廓越遠（越在身體內部）權重越低。自由擺動的髮絲、裙擺、緞帶都在輪廓帶裡，躯幹內部則靜止。
        pm = (rs(person) > 0.5).astype(np.uint8)
        dist = cv2.distanceTransform(pm, cv2.DIST_L2, 5)
        band = max(2.0, edge_band / 100.0 * w)
        out *= np.clip(1.0 - dist / band, 0.0, 1.0)
    if feather > 0:
        out = cv2.GaussianBlur(out, (0, 0), float(feather))
    return out


REFINE_MODES = ["顏色相近（擴張＋收緊）", "只收緊（不超出塗的範圍）", "只擴張（保留塗的範圍）"]


def mask_refine(image, rough, mode=REFINE_MODES[0], tol=24.0, grow=24, smooth=2):
    """色彩選取：粗略塗一下，取出塗抹區的主要顏色（Lab 色彩空間 k-means），在附近找出顏色相近的像素當作精確遮罩。"""
    import cv2

    img = (np.clip(_img(image)[..., :3], 0, 1) * 255).astype(np.uint8)
    h, w = img.shape[:2]
    rm = (cv2.resize(_m(rough), (w, h), interpolation=cv2.INTER_LINEAR) > 0.1).astype(np.uint8)
    if not rm.any():
        raise ValueError("粗略遮罩是空的：請先在 LoadImage 用 MaskEditor 大致塗過該部位並按 Save")
    lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB).astype(np.float32)
    core = cv2.erode(rm, np.ones((5, 5), np.uint8)) if rm.sum() > 400 else rm
    px = lab[core > 0]
    if len(px) > 20000:
        px = px[np.random.RandomState(0).choice(len(px), 20000, replace=False)]
    k = int(min(3, len(px)))
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, _, centers = cv2.kmeans(np.ascontiguousarray(px), k, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    dist = np.min([np.linalg.norm(lab - c, axis=2) for c in centers], axis=0)
    match = (dist < float(tol)).astype(np.uint8)
    r = max(0, int(grow))
    dil = cv2.dilate(rm, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2)) if r else rm
    if mode == REFINE_MODES[1]:
        out = match & rm
    else:
        out = match & dil
        if mode == REFINE_MODES[2]:
            out = out | rm
    n, lab_, stats, _ = cv2.connectedComponentsWithStats(out, connectivity=8)       # 只留下和塗抹區相連的色塊
    touch = np.unique(lab_[(rm > 0) & (out > 0)])
    keep = np.zeros(n, np.uint8)
    keep[touch[touch > 0]] = 1
    out = keep[lab_]
    out = cv2.morphologyEx(out, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    out = out.astype(np.float32)
    if smooth > 0:
        out = cv2.GaussianBlur(out, (0, 0), float(smooth))
    return out


def root_weight(motion, person, ramp_px):
    """髮根固定：離「人物裡不動的部分（身體、臉）」越遠擺動越大。motion、person 為 0..1 的 float 陣列（同尺寸）。
    不動的部分＝人物遮罩扣掉擺動遮罩；擺動遮罩內的像素依到不動部分的距離乘上 0→1 的平滑權重。"""
    import cv2

    mo = np.asarray(motion, np.float32)
    pe = np.asarray(person, np.float32)
    static = ((pe > 0.5) & (mo < 0.3)).astype(np.uint8)
    if ramp_px <= 0 or not static.any():
        return mo
    d = cv2.distanceTransform((1 - static).astype(np.uint8), cv2.DIST_L2, 5)
    t = np.clip(d / float(ramp_px), 0.0, 1.0)
    return mo * (t * t * (3.0 - 2.0 * t))


def _centroid(m):
    ys, xs = np.nonzero(m > 0.5)
    if len(xs) == 0:
        return None
    return float(xs.mean()), float(ys.mean())


def face_crop(image, eye_mask, mouth_mask=None, target="眼睛", pad=0.5, out_size=512, angle=None):
    """依「眼睛中心→嘴中心」的連線把臉轉正（嘴在下），裁出 out_size 方塊。回傳 (crop, crop_mask, info)。
    target 決定裁哪個區域；angle 不為 None 時手動指定（度，順時針為正）。"""
    import cv2

    img = _img(image)
    H, W = img.shape[:2]
    em = cv2.resize(_m(eye_mask), (W, H)) if eye_mask is not None else None
    mm = cv2.resize(_m(mouth_mask), (W, H)) if mouth_mask is not None else None
    choices = ("眼睛", "嘴", "眼睛＋嘴")                 # 對應 T2VNFaceCrop 的 target COMBO 選項順序
    sel = ([em], [mm], [em, mm])[choices.index(target)]
    sel = [x for x in sel if x is not None and (x > 0.5).any()]
    if not sel:
        shapes = {k: tuple(x.shape) for k, x in (("眼睛遮罩", _m(eye_mask) if eye_mask is not None else None), ("嘴遮罩", _m(mouth_mask) if mouth_mask is not None else None)) if x is not None}
        hint = "；收到的遮罩尺寸 %s——64×64 全空代表 LoadImage 還是沒有遮罩的圖（例如 example.png）" % shapes if shapes else ""
        raise ValueError("所選的遮罩是空的%s。請在 LoadImage 選好圖後，右鍵 Open in MaskEditor 塗出「%s」，按右下角 Save，確認影像欄變成 clipspace/…painted-masked… 再執行" % (hint, target))
    region = np.maximum.reduce(sel)
    ce, cm = (_centroid(em) if em is not None else None), (_centroid(mm) if mm is not None else None)
    if angle is None:
        if ce and cm and math.hypot(cm[0] - ce[0], cm[1] - ce[1]) > 2:
            ang = math.degrees(math.atan2(cm[1] - ce[1], cm[0] - ce[0])) - 90.0     # 讓「眼→嘴」朝下
        else:
            ang = 0.0
    else:
        ang = -float(angle)
    ang = (ang + 180.0) % 360.0 - 180.0
    c = _centroid(region)
    M0 = cv2.getRotationMatrix2D(c, ang, 1.0)
    ys, xs = np.nonzero(region > 0.5)
    pts = np.stack([xs, ys, np.ones_like(xs)], 1).astype(np.float64) @ M0.T
    ext = pts.max(0) - pts.min(0)
    mid = (pts.max(0) + pts.min(0)) / 2.0
    side = max(float(max(ext)) * (1.0 + 2.0 * pad), 32.0)
    s = out_size / side
    M = M0.copy() * s
    M[:, 2] = (M0[:, 2] - mid) * s + out_size / 2.0
    flags = cv2.INTER_CUBIC
    crop = cv2.warpAffine(img.astype(np.float32), M, (out_size, out_size), flags=flags, borderMode=cv2.BORDER_REPLICATE)
    cmask = cv2.warpAffine(region.astype(np.float32), M, (out_size, out_size), flags=cv2.INTER_LINEAR, borderValue=0)
    info = {"M": M.tolist(), "out": int(out_size), "src": (int(W), int(H)), "angle": float(ang)}
    return np.clip(crop, 0, 1), np.clip(cmask, 0, 1), info


def face_paste(original, edited, info, paste_mask=None, feather=3.0, grow=2):
    """把重繪好的轉正小圖貼回原圖。paste_mask（轉正座標，白＝要換的地方）；沒給就用整塊。回傳 (結果圖, 全圖尺寸的混合遮罩)。"""
    import cv2

    img = _img(original).astype(np.float32)
    H, W = img.shape[:2]
    ed = _img(edited).astype(np.float32)
    out = info["out"]
    if ed.shape[0] != out or ed.shape[1] != out:
        ed = cv2.resize(ed, (out, out), interpolation=cv2.INTER_CUBIC)
    M = np.array(info["M"], dtype=np.float64)
    pm = np.ones((out, out), np.float32) if paste_mask is None else cv2.resize(_m(paste_mask), (out, out))
    pm = (pm > 0.5).astype(np.float32)
    if grow > 0:
        pm = cv2.dilate(pm, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * int(grow) + 1,) * 2))
    back = cv2.warpAffine(ed[..., :3], M, (W, H), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    alpha = cv2.warpAffine(pm, M, (W, H), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderValue=0)
    if feather > 0:
        alpha = cv2.GaussianBlur(alpha, (0, 0), float(feather))
    alpha = np.clip(alpha, 0, 1)
    res = img[..., :3] * (1 - alpha[..., None]) + back * alpha[..., None]
    return np.clip(res, 0, 1), alpha


# ───────────── 任意形狀區域重繪（不轉正，用外接正方形）：給 AVG 差分、單圖眼口用 ─────────────
def _flat_rgb(image):
    a = _img(image)
    return np.clip(a[..., :3], 0, 1).astype(np.float32)


def region_crop(image, mask, pad_scale=2.6, out_size=1024, min_side=256, feather=0.06):
    """把遮罩區域的外接正方形（放大 pad_scale 倍，給模型看周圍）裁出來縮成 out_size。

    回傳 (crop[H,W,3], crop_mask[H,W]（區域，邊緣羽化，給 SetLatentNoiseMask）, info)。超出畫面的地方補灰色。"""
    import cv2

    rgb = _flat_rgb(image)
    h, w = rgb.shape[:2]
    m = _m(mask)
    if m.shape != (h, w):
        m = cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)
    hard = (m > 0.5).astype(np.uint8)
    ys, xs = np.nonzero(hard)
    if len(xs) == 0:
        raise ValueError("區域遮罩是空的（白色＝要重繪的地方）。確認 LoadImage 已在 MaskEditor 塗過並按 Save，筆刷不透明度 100%。")
    left, right, top, bottom = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    side = max(int(min_side), int(round(max(right - left, bottom - top) * float(pad_scale))))
    x0, y0 = (left + right) // 2 - side // 2, (top + bottom) // 2 - side // 2
    canvas = np.full((side, side, 3), 0.5, np.float32)
    sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(w, x0 + side), min(h, y0 + side)
    canvas[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = rgb[sy0:sy1, sx0:sx1]
    soft_full = cv2.dilate(hard, np.ones((3, 3), np.uint8)).astype(np.float32)
    sigma = max(1.0, min(right - left, bottom - top) * float(feather))
    soft_full = np.clip(cv2.GaussianBlur(soft_full, (0, 0), sigma), 0, 1)
    cmask = np.zeros((side, side), np.float32)
    cmask[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = soft_full[sy0:sy1, sx0:sx1]
    out = cv2.resize(canvas, (int(out_size), int(out_size)), interpolation=cv2.INTER_AREA if side > out_size else cv2.INTER_CUBIC)
    mout = cv2.resize(cmask, (int(out_size), int(out_size)), interpolation=cv2.INTER_LINEAR)
    info = {"x0": x0, "y0": y0, "side": side, "w": w, "h": h, "soft": soft_full, "box": (left, top, right, bottom)}
    return np.clip(out, 0, 1), mout, info


def region_paste(original, painted, info, only_changes=False, threshold=0.1, grow=3):
    """把重繪好的小圖貼回原圖的區域。回傳 (image 全圖，只有區域內被換掉＝差分圖, blend_mask 全圖尺寸)。

    only_changes：只留下和原圖差很多的地方（閉眼時眼睛以外的膚色、陰影不跟著變，避免臉在閃）。"""
    import cv2

    rgb = _flat_rgb(original)
    h, w, side, x0, y0 = info["h"], info["w"], info["side"], info["x0"], info["y0"]
    if rgb.shape[:2] != (h, w):
        raise ValueError("原圖尺寸和裁切時不一致（%dx%d ≠ %dx%d）" % (rgb.shape[1], rgb.shape[0], w, h))
    patch_small = _flat_rgb(painted)
    patch = cv2.resize(patch_small, (side, side), interpolation=cv2.INTER_AREA if patch_small.shape[0] > side else cv2.INTER_CUBIC)
    full = np.zeros_like(rgb)
    sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(w, x0 + side), min(h, y0 + side)
    full[sy0:sy1, sx0:sx1] = patch[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0]
    alpha = info["soft"].copy()
    if only_changes:
        diff = np.abs(full - rgb).max(axis=2) * (alpha > 0.05)
        core = (diff > float(threshold)).astype(np.uint8)
        core = cv2.dilate(cv2.erode(core, np.ones((3, 3), np.uint8)), np.ones((3, 3), np.uint8))
        if core.any():
            k = max(3, int(round(w / 90))) | 1
            area = cv2.GaussianBlur(cv2.dilate(core, np.ones((k, k), np.uint8)).astype(np.float32), (0, 0), k / 4.0)
            narrowed = alpha * np.clip(area, 0, 1)
            if narrowed.max() > 0.05:                  # 一點明顯變化都沒有就照舊用整個區域，不交出空遮罩
                alpha = narrowed
    out = rgb * (1 - alpha[..., None]) + full * alpha[..., None]
    return np.clip(out, 0, 1), np.clip(alpha, 0, 1)


def subject_cutout(image, main, weapon=None, foe=None, inpaint_grow=0.0066):
    """動作戲用：把主體、武器、對手各切成去背圖（RGBA），原本的位置補成背景。

    武器會從主體裡扣掉（武器是獨立一層）；回傳 (plate[H,W,3], main[H,W,4], weapon[H,W,4]|透明, foe[H,W,4]|透明, pivot 文字「x,y」＝握把位置 0..1)。"""
    import cv2

    rgb = _flat_rgb(image)
    h, w = rgb.shape[:2]
    fit = lambda x: None if x is None else (cv2.resize(_m(x), (w, h), interpolation=cv2.INTER_LINEAR) > 0.5).astype(np.uint8)
    mm, wm, fm = fit(main), fit(weapon), fit(foe)
    if mm is None or not mm.any():
        raise ValueError("主體遮罩是空的（白色＝主體）")
    union = mm.copy()
    pivot = "0.5,0.5"
    if wm is not None and wm.any():
        union = np.maximum(union, wm)
        grip = (cv2.dilate(mm, np.ones((9, 9), np.uint8)) > 0) & (wm > 0)
        ys, xs = np.nonzero(grip if grip.any() else wm)
        pivot = "%.4f,%.4f" % (xs.mean() / w, (ys.mean() if grip.any() else ys.max()) / h)
        mm = (mm & (1 - wm)).astype(np.uint8)
    if fm is not None and fm.any():
        union = np.maximum(union, fm)

    def cut(mask):
        if mask is None or not mask.any():
            return np.zeros((h, w, 4), np.float32)
        soft = cv2.GaussianBlur(cv2.erode(mask, np.ones((3, 3), np.uint8)).astype(np.float32), (0, 0), 1.2)
        return np.concatenate([rgb, np.clip(soft, 0, 1)[..., None]], axis=2)

    grow = max(5, int(round(w * float(inpaint_grow)))) | 1
    wide = cv2.dilate(union.astype(np.uint8), np.ones((grow * 2 + 1, grow * 2 + 1), np.uint8)) * 255
    bgr = cv2.cvtColor((rgb * 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    filled = cv2.cvtColor(cv2.inpaint(bgr, wide, 5, cv2.INPAINT_TELEA), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    return filled, cut(mm), cut(wm), cut(fm), pivot
