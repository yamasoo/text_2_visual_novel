"""動態場景的核心：地圖生成、組裝單檔 HTML、匯出 Wallpaper Engine 專案。

只依賴 Pillow 與 numpy（ComfyUI 與 VN 環境都有），可以當模組用，也可以直接執行：

    python scene_core.py build --bg bg.png --char base.png --eyes eyes.png --mouth mouth.png --out scene.html
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import re
import shutil
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "template.html"

PRESET_IDS = ["clear", "sakura", "leaf", "maple", "snow", "rain", "storm", "firefly", "ember", "window", "tea", "lamp", "candle", "none"]
PRESET_LABELS = {"clear": "晴·光塵", "sakura": "春·櫻吹雪", "leaf": "初夏·落葉", "maple": "秋·楓葉", "snow": "冬·雪",
                 "rain": "雨", "storm": "暴風雨", "firefly": "夏夜·螢火", "ember": "火星", "none": "無粒子",
                 "window": "室內·窗光塵", "tea": "室內·茶煙", "lamp": "室內·夜燈光斑", "candle": "室內·燭光"}
MOOD_IDS = ["neutral", "day", "dusk", "rain", "snow", "night", "indoor_day", "indoor_night", "candle"]
MOOD_LABELS = {"neutral": "原圖無濾鏡", "day": "晴", "dusk": "黃昏", "rain": "陰雨", "snow": "雪日", "night": "夜",
               "indoor_day": "室內·日光", "indoor_night": "室內·夜燈", "candle": "燭光"}

# ───────────────────────── 立繪清理（RGBA 出圖的底噪／影子／碎片） ─────────────────────────
POSITIONS = {"center": 0.50, "left": 0.24, "left_third": 0.34, "right_third": 0.66, "right": 0.76}
POSITION_LABELS = {"center": "中", "left": "左", "left_third": "左偏", "right_third": "右偏", "right": "右"}
ALPHA_FLOOR, ALPHA_SOLID = 96, 224
# 姿勢：站（腳底對齊地面）、坐（臀部對齊接觸面）、臥（上身撐起）、躺（平躺）。height 是角色高度占背景高度，
# width 是角色寬度占背景寬度（躺臥用寬度定大小）；feetY 是接觸面在畫面的高度（0 上 1 下）。
POSES = {"stand": {"height": 0.82, "feetY": 0.935}, "sit": {"height": 0.60, "feetY": 0.93},
         "recline": {"width": 0.44, "feetY": 0.90}, "lie": {"width": 0.56, "feetY": 0.88}}
POSE_LABELS = {"stand": "站", "sit": "坐", "recline": "臥", "lie": "躺"}



def _ramp(a):
    a = a.astype(np.float32)
    return np.clip((a - ALPHA_FLOOR) * 255.0 / (ALPHA_SOLID - ALPHA_FLOOR), 0, 255).astype(np.uint8)


def _shadow_remover():
    try:
        from t2vn import sprite_cutout  # 專案內的影子偵測
        return sprite_cutout.remove_ground_shadow
    except Exception:
        pass
    root = HERE.parent
    if (root / "t2vn" / "sprite_cutout.py").is_file():
        import sys
        sys.path.insert(0, str(root))
        try:
            from t2vn import sprite_cutout
            return sprite_cutout.remove_ground_shadow
        except Exception:
            return None
    return None


def clean_character(img, remove_shadow=True, pose="stand"):
    """回傳 (RGBA 影像, 報告 dict)。"""
    from scipy import ndimage
    im = img.convert("RGBA")
    rep = {"shadow_px": 0, "dropped": 0}
    a = _ramp(np.asarray(im.getchannel("A")))
    im.putalpha(Image.fromarray(a))
    standing = pose == "stand"
    if remove_shadow:        # 專案的影子偵測遇到不像影子的形狀會自己放棄，所以各姿勢都先跑；後面的腳窗、薄殘片等只限站姿
        fn = _shadow_remover()
        if fn is not None:
            im, rep["shadow_px"] = fn(im)
    rgba = np.asarray(im).copy()
    a = rgba[..., 3]
    lab, n = ndimage.label(a > 16, structure=np.ones((3, 3)))
    if n == 0:
        return im, rep
    areas = ndimage.sum(np.ones_like(a), lab, range(1, n + 1))
    main = int(np.argmax(areas)) + 1
    ys, xs = np.where(lab == main)
    top, bot, left, right = ys.min(), ys.max(), xs.min(), xs.max()
    H, W = a.shape
    bh = max(1, bot - top)
    objs = ndimage.find_objects(lab)
    for i, sl in enumerate(objs, start=1):
        if i == main:
            continue
        h = sl[0].stop - sl[0].start; w = sl[1].stop - sl[1].start
        area = areas[i - 1]
        touch = sl[0].start == 0 or sl[1].start == 0 or sl[0].stop == H or sl[1].stop == W
        low_flat = standing and sl[0].start > top + bh * 0.85 and w > 2.0 * h
        tiny = area < 0.0015 * areas[main - 1]
        if touch or low_flat or tiny:
            a[lab == i] = 0
            rep["dropped"] += 1
    if not standing:
        rgba[..., 3] = a
        return Image.fromarray(rgba, "RGBA"), rep
    # 腳邊：比腿細的影子殘片（和鞋子相連、整塊沒被認成影子）→ 只在腳底一段做開運算再回補
    r = max(3, int(round(W * 0.012)))
    band0 = int(bot - 0.10 * bh)
    solid = a > 16
    yy, xx = np.ogrid[-r:r + 1, -r:r + 1]
    disk = (xx * xx + yy * yy) <= r * r
    sub = solid[band0:bot + 1]
    opened = ndimage.binary_opening(np.pad(sub, r), structure=disk)[r:-r, r:-r]
    keep = ndimage.binary_dilation(opened, structure=disk[r - 3:r + 4, r - 3:r + 4] if r > 3 else disk, iterations=1)
    cut = sub & ~keep
    rep["thin_px"] = int(cut.sum())
    a[band0:bot + 1][cut] = 0
    # 平塗灰紫影子（漸層，專案偵測只抓得到一部分）：腳底一段裡「平塗＋低彩度＋中等亮度」又寬又扁的色塊
    band1 = int(bot - 0.14 * bh)
    rgb = rgba[band1:bot + 1, :, :3].astype(np.float32)
    mx, mn = rgb.max(2), rgb.min(2)
    sat = (mx - mn) / np.maximum(mx, 1)
    lum = rgb.mean(2)
    gl = ndimage.uniform_filter(lum, 5)
    var = ndimage.uniform_filter(lum * lum, 5) - gl * gl
    flat = (var < 40) & (sat < 0.30) & (lum > 60) & (lum < 215) & (a[band1:bot + 1] > 16)
    flat = ndimage.binary_opening(flat, structure=np.ones((3, 3)))
    lf, nf = ndimage.label(flat, structure=np.ones((3, 3)))
    killed = np.zeros_like(flat)
    for i, sl in enumerate(ndimage.find_objects(lf), start=1):
        h = sl[0].stop - sl[0].start; w = sl[1].stop - sl[1].start
        if w > 0.10 * W and w > 1.8 * h:
            killed |= lf == i
    # 第二道：離深色描線很遠（身體的鞋、腿、褲腳都有描線）、又平又寬的灰塊 = 影子
    dark = lum < 80
    near = ndimage.binary_dilation(dark, structure=np.ones((3, 3)), iterations=max(6, int(0.018 * W)))
    far = (var < 80) & (sat < 0.38) & (a[band1:bot + 1] > 16) & ~near
    far = ndimage.binary_opening(far, structure=np.ones((3, 3)))
    lf2, nf2 = ndimage.label(far, structure=np.ones((3, 3)))
    for i, sl in enumerate(ndimage.find_objects(lf2), start=1):
        h = sl[0].stop - sl[0].start; w = sl[1].stop - sl[1].start
        if w > 0.04 * W and w > 1.5 * h:
            killed |= lf2 == i
    killed = ndimage.binary_dilation(killed, iterations=3) & (a[band1:bot + 1] > 0)
    rep["flat_px"] = int(killed.sum())
    a[band1:bot + 1][killed] = 0
    # 腳窗：腳底一段只留「腿部位置」左右各 6% 寬以內的像素（環形、拖尾的影子殘片在窗外）
    ref0 = max(top, int(bot - 0.20 * bh))
    cut0 = max(ref0 + 1, int(bot - 0.17 * bh))
    row = (a[ref0:max(ref0 + 1, int(bot - 0.17 * bh))] > 16).any(axis=0)   # 比影子高的一段（小腿／褲腳）的左右範圍
    if row.any():
        xl, xr = np.where(row)[0].min(), np.where(row)[0].max()
        pad = int(0.008 * W)
        a[cut0:bot + 1, :max(0, xl - pad)] = 0
        a[cut0:bot + 1, min(W, xr + pad):] = 0
    lab2, n2 = ndimage.label(a > 16, structure=np.ones((3, 3)))
    if n2 > 1:
        ar2 = ndimage.sum(np.ones_like(a), lab2, range(1, n2 + 1))
        m2 = int(np.argmax(ar2)) + 1
        for i, sl in enumerate(ndimage.find_objects(lab2), start=1):
            if i == m2:
                continue
            in_feet = sl[0].start > top + 0.88 * bh
            if ar2[i - 1] < 0.0015 * ar2.max() or in_feet:
                a[lab2 == i] = 0
                rep["dropped"] += 1
    rgba[..., 3] = a
    out = Image.fromarray(rgba, "RGBA")
    return out, rep


# ───────────────────────── 地圖（深度／水面／天空） ─────────────────────────
def _blur(arr: np.ndarray, radius: float) -> np.ndarray:
    im = Image.fromarray(np.clip(arr * 255, 0, 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(radius))
    return np.asarray(im, dtype=np.float32) / 255.0


def make_maps(bg: Image.Image, depth: Image.Image | None = None, size: int = 960, guess_water: bool = False) -> Image.Image:
    """產生 R=深度(0 遠 → 1 近)、G=水面遮罩、B=天空／雲遮罩 的 RGB 圖。

    有外部深度圖（例如 Depth Anything）就直接用；沒有就用「越下面越近」的漸層。
    天空遮罩用顏色與平滑度猜（通常夠用）。水面靠顏色猜很不準（鋪石、建築都可能誤判），所以預設關閉；
    要水波就自己畫一張遮罩放進 G 通道（guess_water=True 只適合水面很大、很藍的圖）。
    """
    w = size
    h = max(2, round(size * bg.height / bg.width))
    small = bg.convert("RGB").resize((w, h), Image.LANCZOS)
    rgb = np.asarray(small, dtype=np.float32)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    yy = np.linspace(0, 1, h, dtype=np.float32)[:, None] * np.ones((1, w), np.float32)

    if depth is not None:
        d = np.asarray(depth.convert("L").resize((w, h), Image.BILINEAR), dtype=np.float32) / 255.0
        lo, hi = np.percentile(d, 1), np.percentile(d, 99)
        d = np.clip((d - lo) / max(hi - lo, 1e-3), 0, 1)
        d = _blur(d, 1.5)
    else:
        d = _blur(0.08 + 0.84 * yy ** 1.1, 4)

    lum = (r + g + b) / 3.0
    # 局部平滑度：和模糊版的差距小 = 平滑
    blurred = np.asarray(small.filter(ImageFilter.GaussianBlur(3)), dtype=np.float32)
    rough = np.abs(rgb - blurred).mean(axis=2) / 255.0
    smooth = np.clip(1.0 - rough * 14.0, 0, 1)

    bluish = np.clip(((b - r) + 8.0) / 30.0, 0, 1)
    low = np.clip((yy - 0.42) / 0.12, 0, 1)
    water = _blur(bluish * smooth ** 2 * low * (lum > 60), 3)

    skyish = np.clip(((b - r) + 10.0) / 40.0, 0, 1)
    bright = np.clip((lum - 150.0) / 60.0, 0, 1)
    top = np.clip((0.36 - yy) / 0.10, 0, 1)
    sky = _blur(np.maximum(skyish, bright) * smooth * top, 3)

    if not guess_water:
        water = np.zeros_like(water)
    out = np.stack([d, water, sky], axis=2)
    return Image.fromarray(np.clip(out * 255, 0, 255).astype(np.uint8), "RGB")


# ───────────────────────── 組裝 ─────────────────────────
def _data_uri(img: Image.Image, fmt: str, **kw) -> str:
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}[fmt]
    return f"data:{mime};base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _open(p) -> Image.Image:
    return p if isinstance(p, Image.Image) else Image.open(p)


def crop_layers(ch, eyes=None, mouth=None, pad=0.01):
    """把立繪和同尺寸的眼／嘴圖層一起裁到角色（alpha）範圍，讓「底邊中點」就是接觸點。"""
    box = ch.getchannel("A").point(lambda v: 255 if v > 16 else 0).getbbox()
    if box is None:
        return ch, eyes, mouth
    px, py = round(pad * ch.width), round(pad * ch.height)
    box = (max(0, box[0] - px), max(0, box[1] - py), min(ch.width, box[2] + px), min(ch.height, box[3]))
    out = [ch.crop(box)]
    for layer in (eyes, mouth):
        out.append(layer.crop(box) if layer is not None else None)
    return tuple(out)


def pose_stage(pose="stand", position="center", x_offset=0.0, size_scale=1.0, y_offset=0.0):
    """以姿勢為中心的簡易參數 → stage：位置（左…右）＋微調、相對姿勢預設大小的倍率、接觸高度微調（＋往下）。"""
    base = POSES.get(pose, POSES["stand"])
    clamp = lambda v, lo, hi: max(lo, min(hi, v))
    st = {"feetX": clamp(POSITIONS.get(position, 0.5) + float(x_offset), 0.0, 1.0),
          "feetY": clamp(base["feetY"] + float(y_offset), 0.3, 1.0)}
    for key in ("height", "width"):
        if key in base:
            st[key] = round(base[key] * clamp(float(size_scale), 0.2, 2.5), 4)
    return st


def whole_layers(image, mask=None, grow=8, feather=1.0, band=None, max_cover=0.95):
    """整張圖＋人物遮罩 → (背景板, 人物層)。人物層＝原圖套遮罩（同尺寸）；背景板＝原圖，只把人物邊緣內側一圈（寬 band）
    換成從人物外面補進來的像素，人物輕微位移（呼吸、髮絲）時不會在背後露出重影。人物內部不動（本來就被人物層蓋住）。
    沒有遮罩，或遮罩佔畫面超過 max_cover（多半是分割失敗）→ 回 (原圖, None)＝只做視差與粒子。"""
    import cv2
    img = _open(image).convert("RGB")
    rgb = np.asarray(img, dtype=np.uint8)
    if rgb.std() < 3:
        raise ValueError("輸入的整張圖幾乎是純色（平均 %.0f），請確認「場景組裝（整張圖）」的 image 接的是生成出來的圖" % rgb.mean())
    if mask is None:
        return img, None
    m = np.asarray(_open(mask).convert("L").resize(img.size, Image.LANCZOS), dtype=np.uint8)
    hard = (m > 127).astype(np.uint8) * 255
    if hard.mean() / 255 > max_cover or hard.max() == 0:
        print("[t2vn_scene] 人物遮罩佔畫面 %.0f%%，不像單一人物，已忽略（只做整張圖視差與粒子）" % (hard.mean() / 2.55))
        return img, None
    if feather > 0:
        m = cv2.GaussianBlur(m, (0, 0), feather)
    char = Image.fromarray(np.dstack([rgb, m]), "RGBA")
    core0 = hard                                                  # 人物原本的遮罩（往內補的那一圈從它的邊緣量起）
    if grow > 0:
        hard = cv2.dilate(hard, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1)))
    scale = 4 if max(img.size) > 1024 else 1                      # 大圖先縮小補洞再放回，邊緣環只需近似
    small = cv2.resize(rgb, None, fx=1 / scale, fy=1 / scale, interpolation=cv2.INTER_AREA) if scale > 1 else rgb
    msmall = cv2.resize(hard, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST) if scale > 1 else hard
    filled = cv2.inpaint(small, msmall, 3, cv2.INPAINT_TELEA)
    if scale > 1:
        filled = cv2.resize(filled, img.size, interpolation=cv2.INTER_CUBIC)
    bw = max(6, int(round((band if band is not None else 0.015) * img.size[0])))
    inner = cv2.erode(core0, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * bw + 1, 2 * bw + 1)))
    ring = cv2.GaussianBlur(((hard > 0) & (inner == 0)).astype(np.uint8) * 255, (0, 0), 1.5)[..., None].astype(np.float32) / 255
    plate = (filled * ring + rgb * (1 - ring)).astype(np.uint8)
    return Image.fromarray(plate, "RGB"), char


def stage_for(pose, position=None, stage=None):
    """姿勢預設的 stage（height 或 width → height 在 build_html 裡換算），再套上使用者給的值。"""
    base = dict(POSES.get(pose, POSES["stand"]))
    if position is not None:
        base["feetX"] = position
    base.update(stage or {})
    return base


def build_html(bg, *, maps=None, depth=None, guess_water=False, character=None, eyes=None, mouth=None, sun=(0.9, 0.05),
               stage=None, name="scene", title=None, defaults=None, max_bg=2560, seed=7, clean=False, pose="stand", crop=None, whole=False, motion=None, motion_amp=1.0) -> str:
    """回傳單檔 HTML 字串。bg/maps/depth/character/eyes/mouth 可以是路徑或 PIL 圖。

    character 是整張透明立繪；eyes/mouth 是和它同尺寸的透明圖層（視覺實驗室輸出），可省略。
    """
    bg_im = _open(bg).convert("RGB")
    bg_aspect = bg_im.width / bg_im.height
    if bg_im.width > max_bg:
        bg_im = bg_im.resize((max_bg, round(max_bg / bg_aspect)), Image.LANCZOS)
    maps_im = _open(maps).convert("RGB") if maps is not None else make_maps(bg_im, _open(depth) if depth is not None else None, guess_water=guess_water)

    assets = {"bg": _data_uri(bg_im, "JPEG", quality=88, optimize=True),
              "maps": _data_uri(maps_im, "PNG"), "base": None, "eyes": None, "mouth": None, "motion": None}
    st = stage_for(pose, stage=stage)
    st = dict({"feetX": 0.58, "depth": 0.55}, **st)
    st["pose"] = "whole" if whole else (pose if pose in POSES else "stand")
    cfg = {"name": name, "title": title or name, "bgAspect": round(bg_aspect, 5), "sun": [float(sun[0]), float(sun[1])],
           "stage": st, "defaults": defaults or {}, "seed": seed, "character": None}
    if character is not None:
        ch = _open(character).convert("RGBA")
        eyes_im = _open(eyes).convert("RGBA") if eyes is not None else None
        mouth_im = _open(mouth).convert("RGBA") if mouth is not None else None
        for key, layer in (("eyes", eyes_im), ("mouth", mouth_im)):
            if layer is not None and layer.size != ch.size:
                raise ValueError(f"{key} 圖層尺寸 {layer.size} 和立繪 {ch.size} 不一致")
        if whole:
            if ch.size != bg_im.size:
                ch = ch.resize(bg_im.size, Image.LANCZOS)
            eyes_im = eyes_im.resize(bg_im.size, Image.LANCZOS) if eyes_im is not None and eyes_im.size != bg_im.size else eyes_im
            mouth_im = mouth_im.resize(bg_im.size, Image.LANCZOS) if mouth_im is not None and mouth_im.size != bg_im.size else mouth_im
        elif clean:
            ch, _rep = clean_character(ch, pose=st["pose"])
        if not whole and ((clean or st["pose"] != "stand") if crop is None else crop):
            ch, eyes_im, mouth_im = crop_layers(ch, eyes_im, mouth_im)
        aspect = ch.width / ch.height
        if "width" in st:                          # 躺臥用寬度定大小：換算成 height（cw = ch * aspect / bgAspect）
            st["height"] = round(min(0.95, st.pop("width") * bg_aspect / aspect), 4)
        st.setdefault("height", 0.82)
        assets["base"] = _data_uri(ch, "WEBP", quality=94, method=4)
        cfg["character"] = {"aspect": round(aspect, 5), "w": ch.width, "h": ch.height, "eyes": False, "mouth": False}
        if whole and motion is not None:                  # 擺動遮罩（白＝頭髮／衣服可以動），同整張圖比例、縮到 960 寬
            mo = _open(motion).convert("L")
            mo = mo.resize((min(960, mo.width), max(1, round(min(960, mo.width) * ch.height / ch.width))), Image.LANCZOS)
            assets["motion"] = _data_uri(mo.convert("RGB"), "JPEG", quality=90)
            cfg["character"]["motion"] = True
            cfg["character"]["motionAmp"] = round(float(motion_amp), 3)
        for key, layer in (("eyes", eyes_im), ("mouth", mouth_im)):
            if layer is not None:
                assets[key] = _data_uri(layer, "WEBP", quality=94, method=4)
                cfg["character"][key] = True
    st.setdefault("height", 0.82)
    st.pop("width", None)
    if whole:
        st["height"] = 1.0

    html = TEMPLATE.read_text(encoding="utf-8")
    html = html.replace("/*__CONFIG__*/null", json.dumps(cfg, ensure_ascii=False))
    html = html.replace("/*__ASSETS__*/null", json.dumps(assets))
    return html


# ───────────────────────── Wallpaper Engine ─────────────────────────
def _slider(text, order, value, lo, hi, step):
    return {"order": order, "text": text, "type": "slider", "value": value, "min": lo, "max": hi, "step": step}


WE_INSTALL = """【繁體中文】
把「整個資料夾」複製到 Wallpaper Engine 的 projects\\myprojects\\ 底下（Steam 版通常是 C:\\Program Files (x86)\\Steam\\steamapps\\common\\wallpaper_engine\\projects\\myprojects\\），
再到 WE 的「已安裝」按重新整理。或在 WE 用「開啟桌布」→「從檔案開啟桌布」選 project.json。
不要把檔案或資料夾拖進「建立桌布」：WE 會把它當成素材，產生一份沒有設定選項的新專案。

[English]
Copy this WHOLE folder into Wallpaper Engine's projects\\myprojects\\ folder (Steam default: C:\\Program Files (x86)\\Steam\\steamapps\\common\\wallpaper_engine\\projects\\myprojects\\), then refresh "Installed" in Wallpaper Engine.
Or use "Open Wallpaper" -> "Open from file" and pick project.json.
Do NOT drag the files into "Create Wallpaper": it treats them as raw media and creates a new project without the settings panel.

【日本語】
フォルダ「ごと」Wallpaper Engine の projects\\myprojects\\ にコピーし（Steam 版の既定: C:\\Program Files (x86)\\Steam\\steamapps\\common\\wallpaper_engine\\projects\\myprojects\\）、「インストール済み」を更新してください。
または「壁紙を開く」→「ファイルから開く」で project.json を選びます。
「壁紙を作成」にドラッグしないでください。素材として扱われ、設定パネルのない新規プロジェクトになります。
"""


def export_wallpaper_engine(html: str, out_dir, *, title="動態場景", preview: Image.Image | None = None,
                            defaults: dict | None = None) -> Path:
    """寫出 Wallpaper Engine 的 Web 桌布專案資料夾（index.html + project.json [+ preview.jpg]）。"""
    d = defaults or {}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(html, encoding="utf-8")
    props = {
        "preset": {"order": 0, "text": "預設", "type": "combo", "value": d.get("preset", "clear"),
                   "options": [{"label": PRESET_LABELS[k], "value": k} for k in PRESET_IDS]},
        "mood": {"order": 1, "text": "氣氛", "type": "combo", "value": d.get("mood", "day"),
                 "options": [{"label": MOOD_LABELS[k], "value": k} for k in MOOD_IDS]},
        "wind": _slider("風力 (0 無風 – 5 暴風)", 2, d.get("wind", 1), 0, 5, 1),
        "density": _slider("粒子量", 3, 1.0, 0, 2, 0.05),
        "parallax": _slider("視差", 4, 1.0, 0, 2, 0.05),
        "bloom": _slider("泛光", 5, 0.5, 0, 1.5, 0.05),
        "rays": _slider("光線", 6, 0.7, 0, 1.5, 0.05),
        "mist": _slider("霧", 7, 0.9, 0, 1.5, 0.05),
        "autocam": {"order": 8, "text": "自動鏡頭", "type": "bool", "value": True},
    }
    project = {"title": title, "type": "web", "file": "index.html", "description": "t2vn_scene 輸出的動態場景",
               "tags": ["Anime"], "visibility": "private", "general": {"properties": props}}
    if preview is not None:
        pv = preview.convert("RGB")
        pv.thumbnail((640, 360))
        pv.save(out / "preview.jpg", quality=88)
        project["preview"] = "preview.jpg"
    (out / "project.json").write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "INSTALL.txt").write_text(WE_INSTALL, encoding="utf-8")
    return out


def safe_name(s: str) -> str:
    s = re.sub(r"[^\w .\-]", "_", s, flags=re.UNICODE).strip()
    return s or "scene"


def main(argv=None):
    ap = argparse.ArgumentParser(description="組裝動態場景 HTML")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--bg", required=True)
    b.add_argument("--maps", help="自備地圖（R 深度 G 水面 B 天空）；不給就自動生成")
    b.add_argument("--depth", help="外部深度圖（灰階，白＝近）；給了就取代預設的漸層深度")
    b.add_argument("--guess-water", action="store_true", help="用顏色猜水面（不準，預設關）")
    b.add_argument("--char"); b.add_argument("--eyes"); b.add_argument("--mouth")
    b.add_argument("--sun", default="0.9,0.05", help="光源在背景圖的位置 x,y（0–1）")
    b.add_argument("--feet", default=None, help="角色接觸點位置 x,y（不給就用姿勢預設）")
    b.add_argument("--position", choices=sorted(POSITIONS), help="角色左右位置（覆蓋 --feet 的 x）")
    b.add_argument("--width", type=float, default=None, help="角色寬度占背景寬度（躺臥最直覺；給了就不用 --height）")
    b.add_argument("--pose", choices=sorted(POSES), default="stand", help="姿勢：stand 站／sit 坐／recline 臥／lie 躺")
    b.add_argument("--clean", action="store_true", help="清掉立繪的淡霧底噪、腳底影子與碎片")
    b.add_argument("--height", type=float, default=None, help="角色高度占背景高度（不給就用姿勢預設；躺臥用寬度）")
    b.add_argument("--preset", default="clear", choices=PRESET_IDS)
    b.add_argument("--mood", choices=MOOD_IDS)
    b.add_argument("--wind", type=int)
    b.add_argument("--name", default="scene")
    b.add_argument("--out", required=True, help="輸出 .html 路徑")
    b.add_argument("--wallpaper-engine", metavar="DIR", help="另外匯出 Wallpaper Engine 專案到這個資料夾")
    a = ap.parse_args(argv)

    sun = [float(v) for v in a.sun.split(",")]
    stage = {}
    if a.feet:
        stage["feetX"], stage["feetY"] = [float(v) for v in a.feet.split(",")]
    if a.position:
        stage["feetX"] = POSITIONS[a.position]
    if a.height is not None:
        stage["height"] = a.height
    if a.width is not None:
        stage["width"] = a.width
        stage.pop("height", None)
    defaults = {"preset": a.preset}
    if a.mood: defaults["mood"] = a.mood
    if a.wind is not None: defaults["wind"] = a.wind
    html = build_html(a.bg, maps=a.maps, depth=a.depth, character=a.char, eyes=a.eyes, guess_water=a.guess_water, mouth=a.mouth, sun=sun,
                      stage=stage, name=a.name, defaults=defaults, clean=a.clean, pose=a.pose)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print("HTML:", out, f"({len(html) // 1024} KB)")
    if a.wallpaper_engine:
        p = export_wallpaper_engine(html, a.wallpaper_engine, title=a.name, preview=_open(a.bg), defaults=defaults)
        print("Wallpaper Engine:", p)


if __name__ == "__main__":
    main()
