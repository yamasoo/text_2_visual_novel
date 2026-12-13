"""t2vn_cg 核心：差分圖自動裁切（Patch BBox）、資料夾／JSON 打包成單檔互動 AVG HTML。

只依賴 Pillow 與 numpy（標準 T2VN 環境即有），不改動現有 t2vn_scene。

CLI 用法：
    python -m t2vn_cg init <folder>                # 掃描資料夾產生 scene.json 範本
    python -m t2vn_cg pack <folder> --out cg.html  # 打包成單檔互動 AVG HTML
    python -m t2vn_cg demo --out demo_cg.html      # 產生內建合成範例 HTML 立即預覽
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import re
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "template_cg.html"
DEFAULT_MANIFEST_NAME = "scene.json"

IMAGE_EXTS = (".png", ".webp", ".jpg", ".jpeg")

MOOD_IDS = ["neutral", "day", "dusk", "night", "indoor_day", "indoor_night", "candle", "dreamy",
            "battle_day", "battle_dusk", "battle_night", "hangar", "explosion", "rain_night"]
MOOD_LABELS = {
    "neutral": "原圖無濾鏡",
    "day": "日光",
    "dusk": "黃昏",
    "night": "夜色",
    "indoor_day": "室內·日光",
    "indoor_night": "室內·夜燈",
    "candle": "燭光",
    "dreamy": "夢幻柔光",
    "battle_day": "戰鬥·晴空",
    "battle_dusk": "戰鬥·夕燒",
    "battle_night": "戰鬥·夜襲",
    "hangar": "機庫冷光",
    "explosion": "爆炎",
    "rain_night": "雨夜",
}

PARTICLE_IDS = ["none", "dust", "sakura", "steam", "bokeh", "hearts",
                "sparks", "embers", "rain", "smoke", "debris", "snow"]
PARTICLE_LABELS = {
    "none": "無粒子",
    "dust": "光塵",
    "sakura": "櫻花",
    "steam": "熱氣",
    "bokeh": "柔光斑",
    "hearts": "愛心光點",
    "sparks": "火花",
    "embers": "餘燼",
    "rain": "雨",
    "smoke": "硝煙",
    "debris": "碎石",
    "snow": "雪",
}

ACTION_FX_IDS = ["slash", "muzzle", "impact", "explosion", "speedlines", "lockon", "beam", "glow", "flare", "tint",
                 # 方向性斬擊
                 "wave", "delayed_cut", "multislash", "pierce",
                 # 命中與節奏
                 "impactframe", "hitstop", "zoompunch", "shockwave", "crack", "chain",
                 # 速度與鏡頭後處理
                 "motionblur", "radialblur", "chroma", "vignette", "letterbox", "focus", "mono", "tilt",
                 # 遠程、護盾、屬性
                 "tracer", "shield", "lightning", "flame",
                 # 文字
                 "onomato", "banner",
                 # 狀態（區域，要指到光效區域）
                 "aura", "snuff", "frost", "burn",
                 # 日常／親密程序化演出（免 AI 重繪）
                 "blush", "emote", "heartbeat", "splash", "loupe"]

RHYTHM_NAMES = ["停", "慢", "中", "快", "衝刺"]


def safe_id(raw: str, fallback: str = "item") -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", raw.strip().lower()).strip("_")
    if not s or not s[0].isalpha():
        s = f"{fallback}_{s}" if s else fallback
    return s


def _open_img(src: Path | str | Image.Image) -> Image.Image:
    if isinstance(src, Image.Image):
        return src
    return Image.open(src)


def _data_uri(img: Image.Image, fmt: str = "WEBP", **kw: Any) -> str:
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}[fmt]
    return f"data:{mime};base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _clean_binary_mask(mask: np.ndarray, dilate_radius: int = 2) -> np.ndarray:
    """純 Pillow 形態學去雜訊與微幅擴張（不強制依賴 OpenCV／scipy）。"""
    im = Image.fromarray((mask.astype(np.uint8)) * 255, "L")
    # 3x3 開運算去孤立噪點：先 MinFilter(3) 再 MaxFilter(3)
    im = im.filter(ImageFilter.MinFilter(3))
    im = im.filter(ImageFilter.MaxFilter(3))
    if dilate_radius > 0:
        size = max(3, dilate_radius * 2 + 1)
        if size % 2 == 0:
            size += 1
        im = im.filter(ImageFilter.MaxFilter(size))
    return np.asarray(im, dtype=np.uint8)


def extract_diff_patch(
    base_img: Image.Image,
    variant_img: Image.Image,
    *,
    mask_img: Image.Image | None = None,
    diff_mode: str = "auto",
    diff_threshold: int = 14,
    pad: int = 8,
    feather: float = 2.0,
) -> tuple[Image.Image, list[float]] | None:
    """從差分圖萃取最小有效矩形（RGBA Patch）與歸一化座標 [x, y, w, h]。

    支援四種模式：
    - auto：若 variant 自帶透明區域（alpha 最小值 < 250）且無 mask_img，視為 alpha 疊層；
            若有 mask_img，用 mask；否則用像素差異（diff）自動裁切。
    - alpha：直接裁切 variant 的非透明區域。
    - mask：以 mask_img（白＝顯示）作為 alpha，裁切有效區域。
    - diff：比對 variant 與 base 的 RGB 像素差，去噪＋羽化後只保留變動區塊。
    - full：保留整張圖（不裁切）。
    """
    base_rgb = base_img.convert("RGB")
    bw, bh = base_rgb.size
    var = variant_img
    if var.size != (bw, bh):
        var = var.resize((bw, bh), Image.LANCZOS)

    mode = diff_mode
    if mode == "auto":
        if mask_img is not None:
            mode = "mask"
        elif var.mode in ("RGBA", "LA") and np.asarray(var.getchannel("A")).min() < 250:
            mode = "alpha"
        else:
            mode = "diff"

    if mode == "full":
        rgba = var.convert("RGBA")
        return rgba, [0.0, 0.0, 1.0, 1.0]

    if mode == "alpha":
        rgba = var.convert("RGBA")
        alpha = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
    elif mode == "mask":
        if mask_img is None:
            raise ValueError("diff_mode='mask' 需要提供 mask_img")
        m_im = mask_img.convert("L")
        if m_im.size != (bw, bh):
            m_im = m_im.resize((bw, bh), Image.LANCZOS)
        if feather > 0:
            m_im = m_im.filter(ImageFilter.GaussianBlur(feather))
        alpha = np.asarray(m_im, dtype=np.uint8)
        rgba = var.convert("RGBA")
        rgba.putalpha(m_im)
    elif mode == "diff":
        b_arr = np.asarray(base_rgb, dtype=np.int16)
        v_rgb = var.convert("RGB")
        v_arr = np.asarray(v_rgb, dtype=np.int16)
        diff = np.max(np.abs(v_arr - b_arr), axis=2)
        raw_mask = diff > int(diff_threshold)
        if not raw_mask.any():
            return None
        cleaned = _clean_binary_mask(raw_mask, dilate_radius=max(1, pad // 3))
        if cleaned.max() == 0:
            return None
        m_im = Image.fromarray(cleaned, "L")
        if feather > 0:
            m_im = m_im.filter(ImageFilter.GaussianBlur(feather))
        alpha = np.asarray(m_im, dtype=np.uint8)
        rgba = v_rgb.convert("RGBA")
        rgba.putalpha(m_im)
    else:
        raise ValueError(f"不支援的 diff_mode：{diff_mode}")

    ys, xs = np.where(alpha > 6)
    if len(xs) == 0:
        return None
    x0 = max(0, int(xs.min()) - pad)
    y0 = max(0, int(ys.min()) - pad)
    x1 = min(bw, int(xs.max()) + 1 + pad)
    y1 = min(bh, int(ys.max()) + 1 + pad)
    patch = rgba.crop((x0, y0, x1, y1))
    rect = [
        round(x0 / bw, 6),
        round(y0 / bh, 6),
        round((x1 - x0) / bw, 6),
        round((y1 - y0) / bh, 6),
    ]
    return patch, rect


def _find_first(folder: Path, stems: tuple[str, ...]) -> str | None:
    for stem in stems:
        for ext in IMAGE_EXTS:
            p = folder / f"{stem}{ext}"
            if p.is_file():
                return p.name
    return None


def init_manifest(folder: str | Path, *, title: str | None = None, write: bool = True, overwrite: bool = False) -> dict[str, Any]:
    """掃描資料夾中的圖片，自動產生 scene.json 範本。"""
    root = Path(folder)
    if not root.is_dir():
        raise FileNotFoundError(f"找不到資料夾：{root}")

    base_file = _find_first(root, ("base", "cg_base", "main"))
    if not base_file:
        imgs = sorted(p.name for p in root.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
        if not imgs:
            raise FileNotFoundError(f"資料夾內沒有圖片檔：{root}")
        base_file = imgs[0]

    manifest: dict[str, Any] = {
        "format_version": 1,
        "id": safe_id(root.name, "cg"),
        "title": title or root.name,
        "base": base_file,
    }

    for key, stems in (
        ("character_mask", ("character_mask", "char_mask", "person_mask")),
        ("motion_mask", ("motion_mask", "motion", "hair_mask")),
        ("jiggle_mask", ("jiggle_mask", "jiggle", "soft_mask")),
        ("depth_map", ("depth_map", "depth")),
    ):
        found = _find_first(root, stems)
        if found:
            manifest[key] = found

    face: dict[str, str] = {}
    eyes_f = _find_first(root, ("eyes_closed", "eyes", "blink"))
    mouth_f = _find_first(root, ("mouth_open", "mouth", "talk"))
    if eyes_f:
        face["eyes"] = eyes_f
    if mouth_f:
        face["mouth"] = mouth_f
    if face:
        manifest["face"] = face

    reserved = {base_file, *face.values()}
    for k in ("character_mask", "motion_mask", "jiggle_mask", "depth_map"):
        if k in manifest:
            reserved.add(manifest[k])

    prefix_defs = [
        (("stage_", "pose_"), "stage", "階段", "single", 10),
        (("outfit_", "cloth_"), "outfit", "服裝", "single", 15),
        (("expr_", "face_"), "expression", "表情", "single", 20),
        (("fx_", "overlay_"), "overlays", "疊層特效", "multi", 30),
    ]
    groups: list[dict[str, Any]] = []
    all_imgs = sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS and p.name not in reserved)
    used: set[str] = set()

    for prefixes, gid, glabel, gmode, gz in prefix_defs:
        matched = [p for p in all_imgs if any(p.stem.lower().startswith(px) for px in prefixes)]
        if not matched:
            continue
        items: list[dict[str, Any]] = []
        if gmode == "single":
            items.append({"id": "default", "label": "預設", "file": None})
        for p in matched:
            used.add(p.name)
            stem = p.stem
            for px in prefixes:
                if stem.lower().startswith(px):
                    stem = stem[len(px):]
                    break
            item_id = safe_id(stem, "v")
            item: dict[str, Any] = {"id": item_id, "label": stem or item_id, "file": p.name}
            if gmode == "multi":
                item["default"] = False
                item["opacity"] = 1.0
            items.append(item)
        grp: dict[str, Any] = {"id": gid, "label": glabel, "mode": gmode, "z_index": gz, "items": items}
        if gmode == "single":
            grp["default"] = "default"
        groups.append(grp)

    # 未歸類的其他圖放入 extra 疊層組，方便使用者馬上試切換
    leftovers = [p for p in all_imgs if p.name not in used]
    if leftovers:
        groups.append({
            "id": "extra",
            "label": "其他差分",
            "mode": "multi",
            "z_index": 40,
            "items": [{"id": safe_id(p.stem, "ex"), "label": p.stem, "file": p.name, "default": False, "opacity": 1.0} for p in leftovers],
        })

    manifest["groups"] = groups
    manifest["cameras"] = [
        {"id": "full", "label": "全景", "x": 0.5, "y": 0.5, "zoom": 1.0},
        {"id": "face", "label": "臉部特寫", "x": 0.5, "y": 0.30, "zoom": 1.8},
    ]
    manifest["defaults"] = {
        "mood": "indoor_night",
        "particle": "dust",
        "breathe": True,
        "breath_rate": 1.0,
        "blink": True,
        "rhythm": 0,
        "rhythm_angle": 90,
        "rhythm_amp": 0.015,
        "jiggle": 0.6,
        "mode": "gallery" if not manifest.get("script") else "avg",
    }
    manifest["script"] = []

    if write:
        out_path = root / DEFAULT_MANIFEST_NAME
        if out_path.exists() and not overwrite:
            raise FileExistsError(f"{out_path} 已存在（若要覆寫請加 --overwrite）")
        out_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def load_manifest(path_or_dir: str | Path) -> tuple[dict[str, Any], Path]:
    p = Path(path_or_dir)
    if p.is_dir():
        mpath = p / DEFAULT_MANIFEST_NAME
        if not mpath.is_file():
            return init_manifest(p, write=False), p
        data = json.loads(mpath.read_text(encoding="utf-8"))
        return data, p
    if not p.is_file():
        raise FileNotFoundError(f"找不到清單檔：{p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    return data, p.parent


def _resolve_file(asset_dir: Path, rel: str | None) -> Path | None:
    if not rel:
        return None
    p = Path(rel)
    if not p.is_absolute():
        p = asset_dir / p
    if not p.is_file():
        raise FileNotFoundError(f"找不到素材檔案：{p}")
    return p


def _pack_ctrl_map(
    base_size: tuple[int, int],
    motion_path: Path | None,
    jiggle_path: Path | None,
    depth_path: Path | None,
) -> tuple[Image.Image | None, dict[str, bool]]:
    """把 motion_mask (R)、jiggle_mask (G)、depth_map (B) 打包成單張控制貼圖（寬 ≤ 960）。"""
    flags = {
        "motion": motion_path is not None,
        "jiggle": jiggle_path is not None,
        "depth": depth_path is not None,
    }
    if not any(flags.values()):
        return None, flags
    bw, bh = base_size
    w = min(960, bw)
    h = max(2, round(w * bh / bw))

    def load_ch(p: Path | None, default_val: int) -> np.ndarray:
        if p is None:
            return np.full((h, w), default_val, dtype=np.uint8)
        im = _open_img(p).convert("L").resize((w, h), Image.LANCZOS)
        return np.asarray(im, dtype=np.uint8)

    r = load_ch(motion_path, 0)
    g = load_ch(jiggle_path, 0)
    if depth_path is not None:
        b = load_ch(depth_path, 128)
    else:
        # 預設簡易縱向深度漸層（上方遠 → 下方近）
        yy = np.linspace(25, 230, h, dtype=np.uint8)[:, None]
        b = np.repeat(yy, w, axis=1)

    ctrl = Image.fromarray(np.stack([r, g, b], axis=2), "RGB")
    return ctrl, flags


def build_cg_html(
    manifest: dict[str, Any],
    asset_dir: str | Path,
    *,
    max_width: int = 2560,
    base_quality: int = 90,
    patch_quality: int = 92,
) -> str:
    """根據 manifest 與素材資料夾，封裝成獨立可執行的單檔 WebGL2 AVG HTML。"""
    root = Path(asset_dir)
    base_path = _resolve_file(root, manifest.get("base"))
    if base_path is None:
        raise ValueError("manifest 缺少 base 圖片欄位")

    subject_cfg = manifest.get("subject") or None
    plate_path = _resolve_file(root, subject_cfg.get("plate")) if subject_cfg else None
    base_im = _open_img(plate_path or base_path).convert("RGB")
    if base_im.width > max_width:
        nh = max(2, round(max_width * base_im.height / base_im.width))
        base_im = base_im.resize((max_width, nh), Image.LANCZOS)
    bw, bh = base_im.size
    aspect = bw / bh

    assets: dict[str, str] = {
        "base": _data_uri(base_im, "JPEG", quality=base_quality, optimize=True),
    }

    # 表情特寫小分鏡：每個特寫一張獨立的圖（不需要和底圖對齊）
    closeups_out = []
    for ci, cu in enumerate(manifest.get("closeups") or []):
        cpath = _resolve_file(root, cu.get("file"))
        if cpath is None:
            continue
        cid = safe_id(str(cu.get("id", f"closeup_{ci}")), "closeup")
        cim = _open_img(cpath).convert("RGB")
        if max(cim.size) > 1024:
            cim.thumbnail((1024, 1024), Image.LANCZOS)
        assets[f"closeup_{cid}"] = _data_uri(cim, "JPEG", quality=88, optimize=True)
        closeups_out.append({"id": cid, "key": f"closeup_{cid}", "style": cu.get("style") if cu.get("style") in ("corner", "slant", "round", "band", "full") else "corner",
                             "x": float(cu.get("x", 0.8)), "y": float(cu.get("y", 0.25)), "size": float(cu.get("size", 0.34)),
                             "tilt": float(cu.get("tilt", 0.0)), "shake": bool(cu.get("shake"))})

    # 主體位移：每個姿勢一張和底圖同尺寸的去背圖，背景用補好的 plate
    subject_out = None
    if subject_cfg:
        actors_out = []
        for ai, actor in enumerate(subject_cfg.get("actors") or []):
            aid = safe_id(str(actor.get("id", f"actor_{ai}")), "actor")
            poses_out = []
            for pi, pz in enumerate(actor.get("poses") or []):
                ppath = _resolve_file(root, pz.get("file"))
                if ppath is None:
                    continue
                pid = safe_id(str(pz.get("id", f"pose_{pi}")), "pose")
                cut = _open_img(ppath).convert("RGBA")
                if cut.size != (bw, bh):
                    cut = cut.resize((bw, bh), Image.LANCZOS)
                assets[f"subj_{aid}_{pid}"] = _data_uri(cut, "WEBP", quality=92, method=4)
                poses_out.append({"id": pid, "key": f"subj_{aid}_{pid}"})
            if poses_out:
                entry = {"id": aid, "poses": poses_out, "default": poses_out[0]["id"],
                         "pivot": [float(v) for v in (actor.get("pivot") or [0.5, 0.7])[:2]], "z": int(actor.get("z", 0))}
                if actor.get("parent"):
                    entry["parent"] = safe_id(str(actor["parent"]), "actor")
                actors_out.append(entry)
        if actors_out:
            subject_out = {"actors": actors_out}

    # 控制圖（motion / jiggle / depth）
    motion_p = _resolve_file(root, manifest.get("motion_mask"))
    jiggle_p = _resolve_file(root, manifest.get("jiggle_mask"))
    depth_p = _resolve_file(root, manifest.get("depth_map"))
    ctrl_im, ctrl_flags = _pack_ctrl_map((bw, bh), motion_p, jiggle_p, depth_p)
    if ctrl_im is not None:
        assets["ctrl"] = _data_uri(ctrl_im, "PNG")

    # 差分群組與局部裁切
    raw_groups = manifest.get("groups") or []
    groups_cfg: list[dict[str, Any]] = []
    layers_cfg: list[dict[str, Any]] = []

    for gi, grp in enumerate(raw_groups):
        gid = safe_id(str(grp.get("id", f"group_{gi}")), "grp")
        gmode = "multi" if grp.get("mode") == "multi" else "single"
        glabel = str(grp.get("label") or gid)
        gz = int(grp.get("z_index", (gi + 1) * 10))
        items_out: list[dict[str, Any]] = []

        for ii, it in enumerate(grp.get("items") or []):
            iid = safe_id(str(it.get("id", f"item_{ii}")), "it")
            ilabel = str(it.get("label") or iid)
            fpath = _resolve_file(root, it.get("file"))
            mpath = _resolve_file(root, it.get("mask"))
            asset_key = None
            rect = None
            if fpath is not None:
                res = extract_diff_patch(
                    base_im,
                    _open_img(fpath),
                    mask_img=_open_img(mpath) if mpath else None,
                    diff_mode=str(it.get("diff_mode", "auto")),
                    diff_threshold=int(it.get("diff_threshold", 14)),
                    pad=int(it.get("pad", 8)),
                    feather=float(it.get("feather", 2.0)),
                )
                if res is not None:
                    patch_im, rect = res
                    asset_key = f"l_{gid}_{iid}"
                    assets[asset_key] = _data_uri(patch_im, "WEBP", quality=patch_quality, method=4)
                    layers_cfg.append({
                        "key": asset_key,
                        "group": gid,
                        "item": iid,
                        "z": int(it.get("z_index", gz)),
                        "rect": rect,
                        "opacity": float(it.get("opacity", 1.0)),
                    })

            item_cfg: dict[str, Any] = {
                "id": iid,
                "label": ilabel,
                "layer": asset_key,
                "disable_blink": bool(it.get("disable_blink", False)),
            }
            if gmode == "multi":
                item_cfg["default"] = bool(it.get("default", False))
            items_out.append(item_cfg)

        gcfg: dict[str, Any] = {
            "id": gid,
            "label": glabel,
            "mode": gmode,
            "z_index": gz,
            "items": items_out,
        }
        if gmode == "single":
            default_id = grp.get("default")
            if not default_id and items_out:
                default_id = items_out[0]["id"]
            gcfg["default"] = safe_id(str(default_id), "it") if default_id else None
        groups_cfg.append(gcfg)

    layers_cfg.sort(key=lambda x: x["z"])

    # 眼口自動裁切
    face_cfg: dict[str, Any] = {"eyes": None, "mouth": None}
    raw_face = manifest.get("face") or {}
    for fk in ("eyes", "mouth"):
        fp = _resolve_file(root, raw_face.get(fk))
        if fp is not None:
            res = extract_diff_patch(
                base_im,
                _open_img(fp),
                diff_mode=str(raw_face.get(f"{fk}_diff_mode", "auto")),
                diff_threshold=int(raw_face.get("diff_threshold", 12)),
                pad=6,
                feather=1.5,
            )
            if res is not None:
                patch_im, rect = res
                akey = f"face_{fk}"
                assets[akey] = _data_uri(patch_im, "WEBP", quality=patch_quality, method=4)
                face_cfg[fk] = {"key": akey, "rect": rect}

    # 鏡頭預設
    cameras = manifest.get("cameras") or [
        {"id": "full", "label": "全景", "x": 0.5, "y": 0.5, "zoom": 1.0},
    ]
    cameras_cfg = [
        {
            "id": safe_id(str(c.get("id", f"cam_{i}")), "cam"),
            "label": str(c.get("label") or c.get("id") or f"鏡頭 {i + 1}"),
            "x": float(c.get("x", 0.5)),
            "y": float(c.get("y", 0.5)),
            "zoom": max(1.0, float(c.get("zoom", 1.0))),
        }
        for i, c in enumerate(cameras)
    ]

    script_raw = manifest.get("script") or []
    defaults = dict(manifest.get("defaults") or {})
    defaults.setdefault("mode", "avg" if script_raw else "gallery")

    cfg = {
        "format_version": 1,
        "id": safe_id(str(manifest.get("id", "cg_scene")), "cg"),
        "title": str(manifest.get("title") or manifest.get("id") or "差分 CG 場景"),
        "track": str(manifest.get("track") or ("adult" if manifest.get("adult_mode") else "action")),
        "adult_mode": bool(manifest.get("adult_mode", False)),
        "width": bw,
        "height": bh,
        "aspect": round(aspect, 6),
        "ctrl": ctrl_flags,
        "groups": groups_cfg,
        "layers": layers_cfg,
        "face": face_cfg,
        "cameras": cameras_cfg,
        "defaults": defaults,
        "script": script_raw,
        "subject": subject_out,
        "closeups": closeups_out,
        "seed": int(manifest.get("seed", 7)),
    }

    html = TEMPLATE.read_text(encoding="utf-8")
    html = html.replace("/*__CG_CONFIG__*/null", json.dumps(cfg, ensure_ascii=False))
    html = html.replace("/*__CG_ASSETS__*/null", json.dumps(assets))
    return html


def pack_folder(
    folder_or_manifest: str | Path,
    out_html: str | Path,
    *,
    max_width: int = 2560,
    base_quality: int = 90,
    patch_quality: int = 92,
) -> Path:
    manifest, asset_dir = load_manifest(folder_or_manifest)
    html = build_cg_html(
        manifest,
        asset_dir,
        max_width=max_width,
        base_quality=base_quality,
        patch_quality=patch_quality,
    )
    out = Path(out_html)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


def build_story_html(
    *,
    title: str,
    story_id: str,
    scenes: list[dict[str, Any]],
    adult_mode: bool = False,
    track: str = "drama",
    cutins: dict[str, str] | None = None,
    max_width: int = 1920,
    base_quality: int = 88,
) -> str:
    """將多幕場景（每幕各自帶底圖、鏡頭、劇本與預設氣氛）封裝成單檔連播互動電子小說 HTML。"""
    if not scenes:
        raise ValueError("scenes 至少需要 1 幕")
    assets: dict[str, str] = {}
    scenes_cfg: list[dict[str, Any]] = []
    first_im: Image.Image | None = None

    for idx, sc in enumerate(scenes):
        im = _open_img(sc["image"]).convert("RGB")
        if im.width > max_width:
            nh = max(2, round(max_width * im.height / im.width))
            im = im.resize((max_width, nh), Image.LANCZOS)
        if first_im is None:
            first_im = im
        bkey = f"scene_base_{idx}"
        assets[bkey] = _data_uri(im, "JPEG", quality=base_quality, optimize=True)
        cams = sc.get("cameras") or [{"id": "full", "label": "全景", "x": 0.5, "y": 0.5, "zoom": 1.0}]
        scenes_cfg.append({
            "id": safe_id(str(sc.get("id") or f"sc{idx + 1:02d}"), "sc"),
            "title": str(sc.get("title") or f"第 {idx + 1} 幕"),
            "base_key": bkey,
            "width": im.width,
            "height": im.height,
            "aspect": round(im.width / im.height, 6),
            "cameras": [
                {"id": safe_id(str(c.get("id", f"cam_{i}")), "cam"), "label": str(c.get("label") or c.get("id") or f"鏡頭 {i + 1}"),
                 "x": float(c.get("x", 0.5)), "y": float(c.get("y", 0.5)), "zoom": max(1.0, float(c.get("zoom", 1.0)))}
                for i, c in enumerate(cams)
            ],
            "defaults": dict(sc.get("defaults") or {}),
            "script": list(sc.get("script") or []),
        })

    assert first_im is not None
    assets["base"] = assets[scenes_cfg[0]["base_key"]]
    first = scenes_cfg[0]
    cfg = {
        "format_version": 1,
        "id": safe_id(story_id, "story"),
        "title": title,
        "track": track,
        "adult_mode": bool(adult_mode),
        "width": first["width"],
        "height": first["height"],
        "aspect": first["aspect"],
        "ctrl": {"motion": False, "jiggle": False, "depth": False},
        "groups": [],
        "layers": [],
        "face": {"eyes": None, "mouth": None},
        "cameras": first["cameras"],
        "defaults": {**first["defaults"], "mode": "avg"},
        "script": first["script"],
        "scenes": scenes_cfg,
        "subject": None,
        "closeups": [],
        "cutins": dict(cutins or {}),
        "seed": 7,
    }
    html = TEMPLATE.read_text(encoding="utf-8")
    html = html.replace("/*__CG_CONFIG__*/null", json.dumps(cfg, ensure_ascii=False))
    html = html.replace("/*__CG_ASSETS__*/null", json.dumps(assets))
    return html


# ───────────────────────── 內建合成範例（驗證與預覽用） ─────────────────────────
def _draw_demo_scene(out_dir: Path) -> Path:
    """用 Pillow 繪製一套完整的差分範例（底圖、服裝差分、表情差分、汗水／紅暈疊層、眼口、遮罩與 AVG 劇本）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    W, H = 960, 540

    # 1. 背景＋角色底圖
    base = Image.new("RGB", (W, H), (28, 22, 36))
    d = ImageDraw.Draw(base)
    # 室內夜燈暖光漸層背景
    for y in range(H):
        t = y / H
        r = int(42 + 48 * (1 - t) + 18 * np.sin(t * 3.14))
        g = int(28 + 30 * (1 - t))
        b = int(52 + 26 * (1 - t))
        d.line([(0, y), (W, y)], fill=(r, g, b))
    # 窗框與柔光
    d.rectangle([60, 40, 260, 320], fill=(72, 58, 92), outline=(45, 34, 58), width=6)
    d.ellipse([680, 60, 860, 240], fill=(120, 82, 58))
    base = base.filter(ImageFilter.GaussianBlur(4))
    d = ImageDraw.Draw(base)

    cx, cy = W // 2, 235
    # 後髮
    d.ellipse([cx - 125, cy - 130, cx + 125, cy + 250], fill=(56, 44, 78))
    # 身體與肩膀
    d.pieslice([cx - 165, cy + 95, cx + 165, cy + 430], 180, 360, fill=(248, 220, 206))
    d.rectangle([cx - 135, cy + 215, cx + 135, H], fill=(248, 220, 206))
    # 頸部
    d.rectangle([cx - 28, cy + 55, cx + 28, cy + 135], fill=(244, 212, 196))
    # 上衣（完整狀態）
    d.polygon([(cx - 145, cy + 150), (cx + 145, cy + 150), (cx + 160, H), (cx - 160, H)], fill=(235, 230, 242))
    d.polygon([(cx - 58, cy + 148), (cx, cy + 215), (cx + 58, cy + 148)], fill=(248, 220, 206))
    # 領結
    d.polygon([(cx - 38, cy + 195), (cx, cy + 215), (cx - 32, cy + 238)], fill=(196, 62, 92))
    d.polygon([(cx + 38, cy + 195), (cx, cy + 215), (cx + 32, cy + 238)], fill=(196, 62, 92))
    d.ellipse([cx - 12, cy + 205, cx + 12, cy + 225], fill=(220, 78, 108))
    # 臉部
    d.ellipse([cx - 88, cy - 102, cx + 88, cy + 84], fill=(252, 228, 214), outline=(180, 140, 130), width=2)
    # 瀏海
    d.pieslice([cx - 102, cy - 122, cx + 102, cy + 45], 190, 350, fill=(64, 50, 88))
    d.polygon([(cx - 88, cy - 42), (cx - 52, cy - 10), (cx - 26, cy - 52), (cx + 8, cy - 8), (cx + 42, cy - 48), (cx + 88, cy - 38), (cx + 88, cy - 90), (cx - 88, cy - 90)], fill=(64, 50, 88))
    # 眼睛（平靜）
    for sx in (-1, 1):
        ex = cx + sx * 36
        ey = cy - 4
        d.ellipse([ex - 20, ey - 14, ex + 20, ey + 14], fill=(255, 255, 255), outline=(55, 38, 52), width=3)
        d.ellipse([ex - 11, ey - 10, ex + 11, ey + 11], fill=(108, 72, 148))
        d.ellipse([ex - 5, ey - 5, ex + 5, ey + 5], fill=(38, 24, 56))
        d.ellipse([ex - 7, ey - 8, ex - 1, ey - 2], fill=(255, 255, 255))
        # 眉毛
        d.arc([ex - 22, ey - 32, ex + 22, ey - 10], 200, 340, fill=(64, 48, 84), width=3)
    # 鼻子與嘴（平靜）
    d.line([(cx, cy + 16), (cx - 2, cy + 24)], fill=(205, 165, 152), width=2)
    d.arc([cx - 14, cy + 36, cx + 14, cy + 52], 15, 165, fill=(182, 94, 102), width=3)

    base.save(out_dir / "base.png")

    # 2. 服裝差分（半脫：直接改整張圖，驗證 diff 自動裁切）
    outfit_half = base.copy()
    do = ImageDraw.Draw(outfit_half)
    do.polygon([(cx - 148, cy + 145), (cx + 148, cy + 145), (cx + 160, H), (cx - 160, H)], fill=(248, 220, 206))
    do.polygon([(cx - 155, cy + 250), (cx - 95, cy + 225), (cx - 110, H), (cx - 165, H)], fill=(235, 230, 242))
    do.polygon([(cx + 155, cy + 250), (cx + 95, cy + 225), (cx + 110, H), (cx + 165, H)], fill=(235, 230, 242))
    # 鎖骨與胸線陰影
    do.arc([cx - 65, cy + 148, cx - 10, cy + 178], 10, 150, fill=(214, 174, 158), width=2)
    do.arc([cx + 10, cy + 148, cx + 65, cy + 178], 30, 170, fill=(214, 174, 158), width=2)
    do.arc([cx - 92, cy + 225, cx - 2, cy + 325], 15, 165, fill=(212, 168, 154), width=3)
    do.arc([cx + 2, cy + 225, cx + 92, cy + 325], 15, 165, fill=(212, 168, 154), width=3)
    outfit_half.save(out_dir / "outfit_half.png")

    # 3. 表情差分：害羞（整張圖 diff）
    expr_blush = base.copy()
    db = ImageDraw.Draw(expr_blush)
    for sx in (-1, 1):
        ex = cx + sx * 36
        ey = cy - 4
        # 困擾眉
        db.rectangle([ex - 24, ey - 34, ex + 24, ey - 16], fill=(252, 228, 214))
        if sx < 0:
            db.line([(ex - 20, ey - 20), (ex + 18, ey - 28)], fill=(64, 48, 84), width=3)
        else:
            db.line([(ex - 18, ey - 28), (ex + 20, ey - 20)], fill=(64, 48, 84), width=3)
        # 臉紅
        db.ellipse([ex - 24, ey + 18, ex + 20, ey + 36], fill=(244, 150, 162))
    # 小嘴微張
    db.rectangle([cx - 18, cy + 32, cx + 18, cy + 56], fill=(252, 228, 214))
    db.ellipse([cx - 9, cy + 38, cx + 9, cy + 52], fill=(208, 98, 114), outline=(148, 66, 78), width=2)
    expr_blush.save(out_dir / "expr_blush.png")

    # 4. 表情差分：陶醉／高潮（半瞇眼＋愛心瞳＋張嘴）
    expr_ecstatic = base.copy()
    de = ImageDraw.Draw(expr_ecstatic)
    for sx in (-1, 1):
        ex = cx + sx * 36
        ey = cy - 4
        de.ellipse([ex - 24, ey - 22, ex + 24, ey + 20], fill=(252, 228, 214))
        de.ellipse([ex - 19, ey - 6, ex + 19, ey + 13], fill=(255, 255, 255), outline=(55, 38, 52), width=3)
        de.ellipse([ex - 9, ey - 6, ex + 9, ey + 9], fill=(186, 82, 148))
        de.ellipse([ex - 3, ey - 4, ex + 3, ey + 2], fill=(255, 225, 240))
        de.line([(ex - 22, ey - 7), (ex + 22, ey - 5)], fill=(55, 38, 52), width=4)
        de.ellipse([ex - 28, ey + 16, ex + 22, ey + 38], fill=(242, 128, 148))
    de.rectangle([cx - 22, cy + 30, cx + 22, cy + 62], fill=(252, 228, 214))
    de.ellipse([cx - 14, cy + 34, cx + 14, cy + 58], fill=(198, 76, 98), outline=(136, 52, 68), width=2)
    de.ellipse([cx - 8, cy + 46, cx + 8, cy + 56], fill=(238, 134, 152))
    expr_ecstatic.save(out_dir / "expr_ecstatic.png")

    # 5. 透明疊層：汗水（RGBA）
    fx_sweat = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ds = ImageDraw.Draw(fx_sweat)
    for sx, sy, sr in ((cx - 64, cy - 18, 6), (cx + 58, cy + 12, 5), (cx - 18, cy + 125, 5), (cx + 42, cy + 175, 6), (cx - 52, cy + 210, 5)):
        ds.polygon([(sx, sy - sr * 2), (sx - sr, sy), (sx + sr, sy)], fill=(220, 244, 255, 210))
        ds.ellipse([sx - sr, sy - sr // 2, sx + sr, sy + sr], fill=(220, 244, 255, 215))
        ds.ellipse([sx - sr // 2, sy - sr // 3, sx, sy + sr // 4], fill=(255, 255, 255, 240))
    fx_sweat.save(out_dir / "fx_sweat.png")

    # 6. 透明疊層：紅暈加強（RGBA）
    fx_blush = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dfb = ImageDraw.Draw(fx_blush)
    dfb.ellipse([cx - 72, cy + 10, cx - 18, cy + 38], fill=(248, 110, 135, 130))
    dfb.ellipse([cx + 18, cy + 10, cx + 72, cy + 38], fill=(248, 110, 135, 130))
    fx_blush = fx_blush.filter(ImageFilter.GaussianBlur(7))
    fx_blush.save(out_dir / "fx_blush.png")

    # 7. 閉眼與開口（整張圖 diff）
    eyes_closed = base.copy()
    dec = ImageDraw.Draw(eyes_closed)
    for sx in (-1, 1):
        ex = cx + sx * 36
        ey = cy - 4
        dec.ellipse([ex - 22, ey - 16, ex + 22, ey + 16], fill=(252, 228, 214))
        dec.arc([ex - 20, ey - 4, ex + 20, ey + 12], 10, 170, fill=(55, 38, 52), width=4)
    eyes_closed.save(out_dir / "eyes_closed.png")

    mouth_open = base.copy()
    dmo = ImageDraw.Draw(mouth_open)
    dmo.rectangle([cx - 18, cy + 32, cx + 18, cy + 56], fill=(252, 228, 214))
    dmo.ellipse([cx - 11, cy + 36, cx + 11, cy + 54], fill=(195, 86, 102), outline=(140, 58, 72), width=2)
    mouth_open.save(out_dir / "mouth_open.png")

    # 8. 擺動遮罩（頭髮）與彈性遮罩（胸前）
    motion_mask = Image.new("L", (W, H), 0)
    dm = ImageDraw.Draw(motion_mask)
    dm.ellipse([cx - 130, cy - 110, cx - 65, cy + 230], fill=255)
    dm.ellipse([cx + 65, cy - 110, cx + 130, cy + 230], fill=255)
    motion_mask = motion_mask.filter(ImageFilter.GaussianBlur(10))
    motion_mask.save(out_dir / "motion_mask.png")

    jiggle_mask = Image.new("L", (W, H), 0)
    dj = ImageDraw.Draw(jiggle_mask)
    dj.ellipse([cx - 98, cy + 210, cx + 98, cy + 345], fill=255)
    jiggle_mask = jiggle_mask.filter(ImageFilter.GaussianBlur(16))
    jiggle_mask.save(out_dir / "jiggle_mask.png")

    # 9. scene.json 清單（含 AVG 劇本）
    manifest = {
        "format_version": 1,
        "id": "demo_avg_cg",
        "title": "差分 CG 互動 AVG 範例",
        "base": "base.png",
        "motion_mask": "motion_mask.png",
        "jiggle_mask": "jiggle_mask.png",
        "face": {
            "eyes": "eyes_closed.png",
            "mouth": "mouth_open.png",
        },
        "groups": [
            {
                "id": "outfit",
                "label": "服裝階段",
                "mode": "single",
                "z_index": 10,
                "default": "dressed",
                "items": [
                    {"id": "dressed", "label": "完整", "file": None},
                    {"id": "half", "label": "半脫", "file": "outfit_half.png"},
                ],
            },
            {
                "id": "expression",
                "label": "表情",
                "mode": "single",
                "z_index": 20,
                "default": "neutral",
                "items": [
                    {"id": "neutral", "label": "平靜", "file": None},
                    {"id": "blush", "label": "害羞", "file": "expr_blush.png"},
                    {"id": "ecstatic", "label": "陶醉", "file": "expr_ecstatic.png", "disable_blink": True},
                ],
            },
            {
                "id": "overlays",
                "label": "疊層特效",
                "mode": "multi",
                "z_index": 30,
                "items": [
                    {"id": "blush_fx", "label": "紅暈加深", "file": "fx_blush.png", "default": False, "opacity": 0.9},
                    {"id": "sweat", "label": "汗水", "file": "fx_sweat.png", "default": False, "opacity": 0.95},
                ],
            },
        ],
        "cameras": [
            {"id": "full", "label": "全景", "x": 0.5, "y": 0.5, "zoom": 1.0},
            {"id": "face", "label": "臉部特寫", "x": 0.5, "y": 0.36, "zoom": 1.85},
            {"id": "chest", "label": "焦點特寫", "x": 0.5, "y": 0.68, "zoom": 1.65},
        ],
        "defaults": {
            "mood": "indoor_night",
            "particle": "bokeh",
            "breathe": True,
            "breath_rate": 1.0,
            "blink": True,
            "rhythm": 0,
            "rhythm_angle": 90,
            "rhythm_amp": 0.016,
            "jiggle": 0.75,
            "mode": "avg",
        },
        "script": [
            {
                "speaker": "範例角色",
                "text": "這是封裝在單檔 HTML 裡的差分 AVG 場景。所有表情與服裝差分都會自動裁切為局部圖層，和呼吸、律動完全同步。",
                "set": {"outfit": "dressed", "expression": "neutral", "overlays": []},
                "camera": "full",
                "rhythm": 0,
                "breath_rate": 1.0,
                "mood": "indoor_night",
                "talk": True,
            },
            {
                "speaker": "範例角色",
                "text": "點一下畫面或按空白鍵，就會切換到下一個表情差分與紅暈疊層……畫面會用平滑淡入淡出銜接。",
                "set": {"outfit": "dressed", "expression": "blush", "overlays": ["blush_fx"]},
                "camera": "face",
                "rhythm": 0,
                "breath_rate": 1.25,
                "talk": True,
            },
            {
                "speaker": "範例角色",
                "text": "接著切換服裝階段、疊上汗水，並啟動律動與局部彈性晃動（jiggle_mask）。",
                "set": {"outfit": "half", "expression": "blush", "overlays": ["blush_fx", "sweat"]},
                "camera": "chest",
                "rhythm": 2,
                "breath_rate": 1.6,
                "mood": "candle",
                "talk": True,
            },
            {
                "speaker": "範例角色",
                "text": "……！高潮演出會觸發閃白、畫面震動、喘息加速，並自動切到陶醉表情。",
                "set": {"outfit": "half", "expression": "ecstatic", "overlays": ["blush_fx", "sweat"]},
                "camera": "face",
                "rhythm": 4,
                "breath_rate": 2.2,
                "mood": "dreamy",
                "fx": "climax",
                "talk": False,
            },
            {
                "speaker": "系統",
                "text": "你可以點擊右下角切換「自由鑑賞模式」，手動自由組合所有差分、調整律動速度與鏡頭特寫，或按 H 隱藏全部介面。",
                "set": {"outfit": "half", "expression": "blush", "overlays": ["sweat"]},
                "camera": "full",
                "rhythm": 1,
                "breath_rate": 1.3,
                "mood": "indoor_night",
                "talk": False,
            },
        ],
    }
    mpath = out_dir / DEFAULT_MANIFEST_NAME
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return mpath


def build_demo(out_html: str | Path, *, work_dir: str | Path | None = None) -> Path:
    if work_dir is not None:
        mpath = _draw_demo_scene(Path(work_dir))
        return pack_folder(mpath, out_html)
    with tempfile.TemporaryDirectory(prefix="t2vn_cg_demo_") as td:
        mpath = _draw_demo_scene(Path(td))
        return pack_folder(mpath, out_html)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="t2vn_cg：差分圖 AVG 場景單檔 HTML 打包器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="掃描資料夾並產生 scene.json 範本")
    p_init.add_argument("folder", help="素材資料夾")
    p_init.add_argument("--title", help="場景顯示標題")
    p_init.add_argument("--overwrite", action="store_true", help="覆寫已存在的 scene.json")

    p_pack = sub.add_parser("pack", help="將資料夾或 scene.json 打包成單檔 HTML")
    p_pack.add_argument("source", help="素材資料夾或 scene.json 路徑")
    p_pack.add_argument("--out", required=True, help="輸出 .html 路徑")
    p_pack.add_argument("--max-width", type=int, default=2560, help="底圖最大寬度（預設 2560）")
    p_pack.add_argument("--quality", type=int, default=90, help="底圖 JPEG 品質（預設 90）")
    p_pack.add_argument("--patch-quality", type=int, default=92, help="差分 WebP 品質（預設 92）")

    p_demo = sub.add_parser("demo", help="產生內建合成範例 HTML")
    p_demo.add_argument("--out", required=True, help="輸出 .html 路徑")
    p_demo.add_argument("--keep-dir", help="選填：保留範例原始素材與 scene.json 到指定資料夾")

    a = ap.parse_args(argv)
    if a.cmd == "init":
        init_manifest(a.folder, title=a.title, write=True, overwrite=a.overwrite)
        print("已產生清單：", Path(a.folder) / DEFAULT_MANIFEST_NAME)
    elif a.cmd == "pack":
        out = pack_folder(a.source, a.out, max_width=a.max_width, base_quality=a.quality, patch_quality=a.patch_quality)
        print(f"HTML：{out} ({out.stat().st_size // 1024} KB)")
    elif a.cmd == "demo":
        out = build_demo(a.out, work_dir=a.keep_dir)
        print(f"範例 HTML：{out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
