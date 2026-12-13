"""視覺實驗室（實驗功能，``docs/38_視覺實驗室.md``）：把一張立繪或頭像做成會眨眼、開口的素材。

只讓模型重畫眼睛框與嘴巴框裡的像素，結果存成和立繪同尺寸的透明圖層；立繪本身不改。
呼吸是播放時的縮放，不需要圖。產出全在 ``works/<book_id>/lab/<asset_id>/``，不影響正式匯出。
"""
from __future__ import annotations

import hashlib
import io
import json
import random
import re
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import art_gen, art_prompts, schema_check
from .errors import JobStopped, T2vnError

LAB_DIR = "lab"
STATE_NAME = "lab.json"
PARTS = ("eyes", "mouth")
KINDS = ("sprite", "headshot")
# 頭像是填滿畫面的臉：預設框按臉佔滿全圖的比例猜（側臉、低頭要自己拖）
HEADSHOT_HEAD = [0.0, 0.0, 1.0, 1.0]
HEADSHOT_BOXES = {"eyes": [0.30, 0.38, 0.70, 0.46], "mouth": [0.41, 0.575, 0.59, 0.63]}
DEFAULT_STRENGTH = 0.7
WORK_SIZE = 1024          # 臉部裁切放大到這個邊長再重畫，框太小模型畫不出細節
CHANGE_MIN = 50           # 眼睛圖層：任一色版差超過這個值才算「模型真的改了」
_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_FILE_RE = re.compile(r"^[a-z][a-z0-9_]*/(base|eyes|mouth)\.png$")
_PART_PROMPT = {"eyes": "closed eyes", "mouth": "open mouth, talking"}
# 原本的提示詞裡和「臉部特寫＋指定狀態」衝突的標籤
_DROP_ALWAYS = {"full body", "standing", "transparent background", "green background", "simple background", "looking at viewer"}
_DROP_PART = {"eyes": ("open eyes", "wide-eyed", "wide eyes"), "mouth": ("closed mouth",)}


class LabError(T2vnError):
    """視覺實驗室的錯誤（訊息直接給人看）。"""


def lab_dir(work: Path, asset_id: str) -> Path:
    if not _ID_RE.match(asset_id or ""):
        raise LabError("素材 id 不合法：%r" % asset_id)
    return work / LAB_DIR / asset_id


def lab_file(work: Path, rel: str) -> Path:
    """網頁要顯示的圖層，只准 ``<asset_id>/{base,eyes,mouth}.png``。"""
    if not _FILE_RE.match(rel or "") or not (work / LAB_DIR / rel).is_file():
        raise LabError("image not found")
    return work / LAB_DIR / rel


def load_state(work: Path, asset_id: str) -> dict[str, Any] | None:
    path = lab_dir(work, asset_id) / STATE_NAME
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _save_state(config: Any, work: Path, state: dict[str, Any]) -> None:
    issues = schema_check.validate_data(state, "lab_sprite")
    if issues:
        raise LabError("lab.json 格式不符：%s" % "; ".join(str(i) for i in issues[:3]))
    folder = lab_dir(work, state["asset_id"])
    art_gen._write_json(config, folder / STATE_NAME, state)
    art_gen._write_bytes(config, folder / f"lab_{state['asset_id']}.rpy", renpy_snippet(state).encode("utf-8"))


def _lab_asset(work: Path, asset_id: str) -> dict[str, Any]:
    manifest = art_gen.load_manifest(work) or {}
    asset = next((a for a in manifest.get("assets", []) if a["asset_id"] == asset_id), None)
    if asset is None or asset["kind"] not in KINDS:
        raise LabError("%s 不是立繪或頭像素材" % asset_id)
    if asset["status"] not in ("processed", "final") or not (work / asset["file"]).is_file():
        raise LabError("%s 還沒有處理好的圖：先在素材清單出圖並挑一張" % asset_id)
    return asset


def overview(work: Path) -> dict[str, Any]:
    """可以送進實驗室的立繪與頭像，以及每一個目前的實驗狀態（鍵名沿用 ``sprites``）。"""
    rows = []
    for asset in (art_gen.load_manifest(work) or {}).get("assets", []):
        if asset["kind"] not in KINDS or asset["status"] not in ("processed", "final") or not (work / asset["file"]).is_file():
            continue
        state = load_state(work, asset["asset_id"])
        stale = bool(state) and state["source_sha1"] != hashlib.sha1((work / asset["file"]).read_bytes()).hexdigest()
        rows.append({"asset_id": asset["asset_id"], "kind": asset["kind"], "names": asset.get("names") or {}, "file": asset["file"],
                     "state": state, "stale": stale})
    return {"sprites": rows}


def default_boxes(image: Image.Image, kind: str = "sprite") -> tuple[list[float], dict[str, list[float]]]:
    """依人形輪廓猜頭部範圍與眼、嘴框（全身立繪的常見比例；頭像用固定比例）。猜不準由使用者拖動。"""
    if kind == "headshot":
        return list(HEADSHOT_HEAD), {part: list(box) for part, box in HEADSHOT_BOXES.items()}
    width, height = image.size
    alpha = image.getchannel("A").point(lambda v: 255 if v > 128 else 0)
    left, top, right, bottom = alpha.getbbox() or (0, 0, width, height)
    figure = bottom - top
    band = alpha.crop((0, top, width, top + max(1, int(figure * 0.12)))).getbbox()
    cx = (band[0] + band[2]) / 2 if band else (left + right) / 2

    def box(y: float, w: float, h: float) -> list[float]:
        x0, x1 = cx - w * figure / 2, cx + w * figure / 2
        y0, y1 = top + (y - h / 2) * figure, top + (y + h / 2) * figure
        return [round(min(1.0, max(0.0, v)), 4) for v in (x0 / width, y0 / height, x1 / width, y1 / height)]

    return box(0.11, 0.24, 0.22), {"eyes": box(0.087, 0.09, 0.028), "mouth": box(0.12, 0.036, 0.018)}


def send(config: Any, work: Path, asset_id: str) -> dict[str, Any]:
    """把立繪或頭像送進實驗室。圖沒變就沿用原本的框與圖層；換過圖就重來。"""
    asset = _lab_asset(work, asset_id)
    data = (work / asset["file"]).read_bytes()
    digest = hashlib.sha1(data).hexdigest()
    old = load_state(work, asset_id)
    if old and old["source_sha1"] == digest:
        return old
    with Image.open(io.BytesIO(data)) as opened:
        image = opened.convert("RGBA")
    head, boxes = default_boxes(image, asset["kind"])
    folder = lab_dir(work, asset_id)
    for part in PARTS:
        path = folder / f"{part}.png"
        if path.is_file():
            config.assert_writable(path)
            path.unlink()
    art_gen._write_bytes(config, folder / "base.png", data)
    state = {"schema_version": 1, "asset_id": asset_id, "kind": asset["kind"], "source_sha1": digest, "size": list(image.size),
             "head": head, "boxes": boxes, "strength": DEFAULT_STRENGTH, "parts": {}}
    _save_state(config, work, state)
    return state


def _check_box(value: Any) -> list[float]:
    try:
        x0, y0, x1, y1 = (round(float(v), 4) for v in value)
    except (TypeError, ValueError):
        raise LabError("框要是 [x0, y0, x1, y1]")
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise LabError("框超出畫面或左右上下顛倒")
    return [x0, y0, x1, y1]


def update(config: Any, work: Path, asset_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """存使用者調的框與重繪強度。"""
    state = load_state(work, asset_id)
    if state is None:
        raise LabError("這張圖還沒送進實驗室")
    for part, value in (data.get("boxes") or {}).items():
        if part not in PARTS:
            raise LabError("沒有這種框：%s" % part)
        state["boxes"][part] = _check_box(value)
    if "strength" in data:
        value = float(data["strength"])
        if not 0.2 <= value <= 1:
            raise LabError("重繪強度要在 0.2–1 之間")
        state["strength"] = round(value, 2)
    _save_state(config, work, state)
    return state


def face_crop(boxes: dict[str, list[float]], size: tuple[int, int]) -> tuple[int, int, int, int]:
    """包住眼和嘴的正方形（像素），留周圍讓模型知道這是臉。可能超出畫布，裁切時補透明。"""
    width, height = size
    x0 = min(b[0] for b in boxes.values()) * width
    y0 = min(b[1] for b in boxes.values()) * height
    x1 = max(b[2] for b in boxes.values()) * width
    y1 = max(b[3] for b in boxes.values()) * height
    side = int(round(max(x1 - x0, y1 - y0) * 2.0))
    left, top = int(round((x0 + x1) / 2 - side / 2)), int(round((y0 + y1) / 2 - side / 2))
    return left, top, left + side, top + side


def part_mask(box: list[float], size: tuple[int, int], crop: tuple[int, int, int, int]) -> Image.Image:
    """裁切範圍內的遮罩（裁切像素大小）：框內白色、邊緣羽化。"""
    width, height = size
    side = crop[2] - crop[0]
    x0, y0, x1, y1 = box[0] * width - crop[0], box[1] * height - crop[1], box[2] * width - crop[0], box[3] * height - crop[1]
    mask = Image.new("L", (side, side), 0)
    radius = max(1, int(min(x1 - x0, y1 - y0) * 0.35))
    ImageDraw.Draw(mask).rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=255)
    return mask.filter(ImageFilter.GaussianBlur(max(1.0, min(x1 - x0, y1 - y0) * 0.08)))


def changed_area(original: Image.Image, painted: Image.Image, sprite_width: int) -> Image.Image | None:
    """重畫後差很多的地方（去掉零星小點、往外擴一圈、羽化）；完全沒有就回 ``None``。

    模型重畫眼睛框時常順手改膚色陰影、加高光，眨眼時看起來像臉在閃。這些變化比眼睛本身淡，用差值濾掉。
    """
    red, green, blue = ImageChops.difference(original, painted).split()
    core = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda v: 255 if v > CHANGE_MIN else 0)
    core = core.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    if core.getbbox() is None:
        return None
    grow = max(3, round(sprite_width / 90)) | 1
    return core.filter(ImageFilter.MaxFilter(grow)).filter(ImageFilter.GaussianBlur(grow / 4))


def part_layer(base: Image.Image, painted: Image.Image, mask: Image.Image, crop: tuple[int, int, int, int],
               only_changes: bool = False) -> Image.Image:
    """和立繪同尺寸的透明圖層：只有遮罩內是重畫的像素，透明度不超過原立繪。
    ``only_changes`` 再限制在明顯改過的地方（眼睛用）。"""
    side = crop[2] - crop[0]
    face = base.crop(crop)
    resized = painted.convert("RGB").resize((side, side), Image.LANCZOS)
    if only_changes:
        original = Image.new("RGB", face.size, (255, 255, 255))
        original.paste(face, (0, 0), face)
        area = changed_area(original, resized, base.width)
        if area is not None:
            inside = ImageChops.multiply(mask, area)
            # 框內一點明顯變化都沒有就照舊用整個框，不交出空圖層
            mask = inside if inside.getbbox() else mask
    patch = resized.convert("RGBA")
    patch.putalpha(ImageChops.darker(mask, face.getchannel("A")))
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    layer.paste(patch, crop[:2])
    return layer


def part_prompt(prompt_en: str, part: str) -> str:
    drop = _DROP_ALWAYS | set(_DROP_PART[part])
    tags = [t.strip().rstrip(".") for t in prompt_en.split(",")]
    kept = [t for t in tags if t and t.lower() not in drop]
    return ", ".join(kept + ["close-up", "face", _PART_PROMPT[part]])


def inpaint_graph(wf: dict[str, Any], image_name: str, mask_name: str, denoise: float) -> dict[str, Any]:
    """把出圖 workflow 改成「只重畫遮罩內」：空白 latent 換成原圖編碼＋噪聲遮罩。"""
    samplers = [n for n in wf.values() if "latent_image" in n["inputs"] and "denoise" in n["inputs"]]
    decode = next((n for n in wf.values() if n["class_type"].startswith("VAEDecode")), None)
    if len(samplers) != 1 or decode is None:
        raise LabError("這個出圖 profile 的 workflow 不支援局部重繪（要剛好一個 KSampler＋VAEDecode）；請改用內建 workflow。")
    old = samplers[0]["inputs"]["latent_image"][0]
    wf["lab_image"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
    wf["lab_encode"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["lab_image", 0], "vae": decode["inputs"]["vae"]}}
    wf["lab_mask"] = {"class_type": "LoadImageMask", "inputs": {"image": mask_name, "channel": "red"}}
    wf["lab_latent"] = {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["lab_encode", 0], "mask": ["lab_mask", 0]}}
    samplers[0]["inputs"]["latent_image"] = ["lab_latent", 0]
    samplers[0]["inputs"]["denoise"] = float(denoise)
    if not any(isinstance(v, list) and v and v[0] == old for n in wf.values() for v in n["inputs"].values()):
        wf.pop(old, None)
    return wf


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def generate(config: Any, work: Path, backend: Any, asset_id: str, parts: list[str], *,
             should_stop: Callable[[], bool] = lambda: False,
             progress: Callable[[int, int, str], None] | None = None, seed: int | None = None) -> dict[str, Any]:
    """為指定部位各畫一張圖層。回傳 ``{"generated": [...], "skipped": [], "failed": {}, "stopped": bool}``。"""
    state = load_state(work, asset_id)
    if state is None:
        raise LabError("這張圖還沒送進實驗室")
    if not parts or any(p not in PARTS for p in parts):
        raise LabError("要生成的部位只能是 eyes、mouth")
    art = art_gen.load_art(work)
    profile = art_gen.resolve_profile(backend, art, config)
    if profile["kind"] not in ("anima", "moss"):
        raise LabError("視覺實驗室目前支援 Anima 與 MOSS-Image 的出圖 profile")
    asset = _lab_asset(work, asset_id)
    prompt_en, negative = asset.get("prompt_en") or "", asset.get("negative_prompt") or ""
    if not prompt_en:
        built = art_prompts.prompt_for_asset(asset, {}, art)
        prompt_en, negative = built["prompt_en"], built["negative_prompt"]
    folder = lab_dir(work, asset_id)
    with Image.open(folder / "base.png") as opened:
        base = opened.convert("RGBA")
    crop = face_crop(state["boxes"], base.size)
    face = base.crop(crop)
    flat = Image.new("RGB", face.size, (255, 255, 255))
    flat.paste(face, (0, 0), face)
    source = _png(flat.resize((WORK_SIZE, WORK_SIZE), Image.LANCZOS))
    result: dict[str, Any] = {"generated": [], "skipped": [], "failed": {}, "stopped": False}
    for index, part in enumerate(parts, 1):
        if should_stop():
            result["stopped"] = True
            break
        if progress:
            progress(index, len(parts), part)
        used = random.randrange(2**31) if seed is None else seed
        mask = part_mask(state["boxes"][part], base.size, crop)
        image_name = backend.upload(source, f"lab_{asset_id}_face.png")
        mask_name = backend.upload(_png(mask.resize((WORK_SIZE, WORK_SIZE), Image.LANCZOS).convert("RGB")),
                                   f"lab_{asset_id}_{part}_mask.png")
        wf, out_id = backend.prepare(profile, part_prompt(prompt_en, part), negative, used, WORK_SIZE, WORK_SIZE)
        try:
            images = backend.run((inpaint_graph(wf, image_name, mask_name, state["strength"]), out_id), should_stop)
        except JobStopped:
            result["stopped"] = True
            break
        except art_gen.ImageFailure as exc:
            result["failed"][part] = str(exc)
            continue
        if not images:
            result["failed"][part] = "ComfyUI 沒有回傳圖片"
            continue
        with Image.open(io.BytesIO(images[0])) as painted:
            layer = part_layer(base, painted, mask, crop, only_changes=part == "eyes")
        art_gen._write_bytes(config, folder / f"{part}.png", _png(layer))
        state["parts"][part] = {"box": state["boxes"][part], "seed": used, "strength": state["strength"]}
        _save_state(config, work, state)
        result["generated"].append(part)
    return result


def renpy_snippet(state: dict[str, Any]) -> str:
    """給人試用的 Ren'Py 片段（把圖層放到 game/images/lab/<asset_id>/，這個檔放到 game/）。"""
    name, parts = state["asset_id"], state["parts"]
    width, height = state["size"]
    path = f"images/lab/{name}"
    headshot = state.get("kind") == "headshot"
    lines = [f"# 視覺實驗室輸出（實驗）：{name}",
             f"# 圖片放到 game/images/lab/{name}/，本檔放到 game/。用法：show lab_{name}"
             + ("" if headshot else " at lab_breathe"), ""]
    if not headshot:   # 頭像不呼吸
        lines += ["transform lab_breathe:", "    yanchor 1.0", "    ypos 1.0", "    ease 2.0 yzoom 1.008",
                  "    ease 2.0 yzoom 1.0", "    repeat", ""]
    layers = [f'(0, 0), "{path}/base.png"']
    if "eyes" in parts:
        lines += [f"image lab_{name}_blink:", "    Null()", "    choice:", "        2.5", "    choice:", "        3.5",
                  "    choice:", "        5.0", f'    "{path}/eyes.png"', "    0.12", "    repeat", ""]
        layers.append(f'(0, 0), "lab_{name}_blink"')
    lines += [f"image lab_{name} = Composite(({width}, {height}), {', '.join(layers)})", ""]
    if "mouth" in parts:
        lines += [f"image lab_{name}_mouth:", f'    "{path}/mouth.png"', "    0.17", "    Null()", "    0.15", "    repeat", "",
                  "# 說話中（嘴巴持續開合；要跟台詞同步需另外接角色 callback）",
                  f"image lab_{name}_talk = Composite(({width}, {height}), {', '.join(layers)}, (0, 0), \"lab_{name}_mouth\")", ""]
    return "\n".join(lines)
