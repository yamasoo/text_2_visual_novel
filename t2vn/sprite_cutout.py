"""立繪去背：單色背景變透明、裁切並放進固定畫布（S6）。

角色立繪由文生圖產生。來源圖本身已有透明背景（RGBA 出圖）時只做淡霧清除；否則
提示詞要求單色簡單背景，這個模組把「與影像邊緣相連」的單色
背景變透明（角色身上被圍住的同色區域，例如眼白，要保留），裁到角色範圍，等比縮放後
貼進 800×1600 的透明畫布（腳貼底、水平置中），存成 PNG 給 Ren'Py 用。

用法::

    python -m t2vn.sprite_cutout --src in.png --dst out.png [--tolerance 40]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

CANVAS = (800, 1600)
FILLED = 128
DEFAULT_TOLERANCE = 40
DEFAULT_MARGIN = 40
DEFAULT_FEATHER = 1
QUANTIZE_STEP = 8
ALPHA_CUTOFF = 16
CHROMA_MIN_SPREAD = 30
ENCLOSED_TOLERANCE = 7
FRINGE_SIZE = 5
GROW_SIZE = 3
MODE_EDGE = "edge"
MODE_CHROMA = "chroma"
MODE_ALPHA = "alpha"
MODES = ("auto", MODE_EDGE, MODE_CHROMA, MODE_ALPHA)
# RGBA 出圖的背景常留一層淡淡的半透明（實測約 17–64／255）：這個值以下當全透明、
# ALPHA_SOLID 以上當全不透明，中間線性拉伸保留柔邊。
ALPHA_FLOOR = 96
ALPHA_SOLID = 224
ALPHA_MIN_CLEAR = 0.05   # 透明（≤ ALPHA_FLOOR）像素至少占 5% 才算「已經去背的圖」
# 腳下影子（只用在 alpha 模式）：模型有時會畫一塊不透明的平塗色。
SHADOW_BAND = 0.12       # 只看角色最下面這個高度比例
SHADOW_TOLERANCE = 14
SHADOW_RIM_TOLERANCE = 34
SHADOW_STEP = 6          # 漸層影子：相鄰像素差在這個值內就繼續往外找
SHADOW_DRIFT = 48        # 但和主色最多差這麼多
EDGE_HAZE_MAX = 0.05     # 貼著圖邊、面積小於角色這個比例的色塊當成殘霧
SHADOW_MIN_WIDTH = 0.35  # 相對角色寬：夠寬
SHADOW_MAX_HEIGHT = 0.11  # 相對角色高：夠扁
SHADOW_MIN_OPEN = 0.3    # 輪廓直接貼著透明的比例；衣襬滾邊外面有描線，會低於這個值
MAX_CHANNEL = 255
PNG_SUFFIX = ".png"
UTF8 = "utf-8"


def border_color(image: Image.Image) -> tuple[int, int, int]:
    """最外圈一格像素裡出現最多的顏色。

    每個通道先除以 8 分組再還原成組的中心值（``組 * 8 + 4``），容許輕微雜訊。
    """
    rgb = image.convert("RGB")
    width, height = rgb.size
    pixels = rgb.load()
    counts: dict[tuple[int, int, int], int] = {}

    def visit(x: int, y: int) -> None:
        red, green, blue = pixels[x, y][:3]
        key = (red // QUANTIZE_STEP, green // QUANTIZE_STEP, blue // QUANTIZE_STEP)
        counts[key] = counts.get(key, 0) + 1

    for x in range(width):
        visit(x, 0)
        visit(x, height - 1)
    for y in range(1, height - 1):
        visit(0, y)
        visit(width - 1, y)

    if not counts:
        return (0, 0, 0)
    best = max(counts.items(), key=lambda item: item[1])[0]
    return (
        best[0] * QUANTIZE_STEP + QUANTIZE_STEP // 2,
        best[1] * QUANTIZE_STEP + QUANTIZE_STEP // 2,
        best[2] * QUANTIZE_STEP + QUANTIZE_STEP // 2,
    )


def background_mask(
    image: Image.Image, color: tuple[int, int, int], tolerance: int
) -> Image.Image:
    """模式 ``L``：與 ``color`` 每個通道差都 ≤ ``tolerance`` 的像素是 255，其餘 0。"""
    rgb = image.convert("RGB")
    reference = Image.new("RGB", rgb.size, tuple(color[:3]))
    difference = ImageChops.difference(rgb, reference)
    red, green, blue = difference.split()
    maximum = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    return maximum.point(lambda value: MAX_CHANNEL if value <= tolerance else 0)


def connected_background(mask: Image.Image) -> Image.Image:
    """只留下「與影像邊緣相連」的背景。

    回傳模式 ``L``：相連的背景是 255，其餘（含被角色圍住的同色區域，如眼白）是 0。
    """
    work = mask.convert("L").copy()
    width, height = work.size

    def fill(x: int, y: int) -> None:
        if work.getpixel((x, y)) == MAX_CHANNEL:
            ImageDraw.floodfill(work, (x, y), FILLED)

    for x in range(width):
        fill(x, 0)
        fill(x, height - 1)
    for y in range(1, height - 1):
        fill(0, y)
        fill(width - 1, y)

    return work.point(lambda value: MAX_CHANNEL if value == FILLED else 0)


def is_chroma(color: tuple[int, int, int]) -> bool:
    """顏色有色調（最大與最小通道差 ≥ 30）→ True。白、灰、淺色都是 False。"""
    return max(color[:3]) - min(color[:3]) >= CHROMA_MIN_SPREAD


def despill(image: Image.Image, color: tuple[int, int, int], zone: Image.Image) -> Image.Image:
    """去除背景色在邊緣的溢色，只處理 ``zone``（模式 ``L``，255 = 要處理）內的像素。

    ``color`` 的最大通道 k：把每個像素的 k 通道壓到不超過另外兩個通道的最大值。
    回傳 RGB 影像。
    """
    rgb = image.convert("RGB")
    channels = list(rgb.split())
    k = max(range(3), key=lambda i: color[i])
    others = [channels[i] for i in range(3) if i != k]
    limit = ImageChops.lighter(others[0], others[1])
    fixed = list(channels)
    fixed[k] = ImageChops.darker(channels[k], limit)
    corrected = Image.merge("RGB", fixed)
    return Image.composite(corrected, rgb, zone)


def has_transparency(image: Image.Image) -> bool:
    """影像是否本身就帶透明背景（有 alpha 通道，且透明像素至少占 5%）。"""
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return False
    histogram = image.convert("RGBA").getchannel("A").histogram()
    return sum(histogram[: ALPHA_FLOOR + 1]) >= ALPHA_MIN_CLEAR * sum(histogram)


def clean_alpha(alpha: Image.Image) -> Image.Image:
    """清掉透明背景上的淡霧：≤96 → 0、≥224 → 255、中間線性。"""
    span = ALPHA_SOLID - ALPHA_FLOOR
    return alpha.point(
        lambda value: 0 if value <= ALPHA_FLOOR
        else MAX_CHANNEL if value >= ALPHA_SOLID
        else round((value - ALPHA_FLOOR) * MAX_CHANNEL / span)
    )


def _components(mask: Image.Image):
    """逐一回傳 ``mask``（0／255）裡的連通區塊（0／255 的 ``L`` 影像）。"""
    work = mask.copy()
    while True:
        box = work.getbbox()
        if box is None:
            return
        row = work.crop((box[0], box[1], box[2], box[1] + 1)).tobytes()
        ImageDraw.floodfill(work, (box[0] + row.index(MAX_CHANNEL), box[1]), FILLED)
        part = work.point(lambda value: MAX_CHANNEL if value == FILLED else 0)
        work = ImageChops.subtract(work, part.point(lambda value: FILLED if value else 0))
        yield part


def _count(mask: Image.Image) -> int:
    return mask.histogram()[MAX_CHANNEL]


def remove_edge_haze(alpha: Image.Image) -> Image.Image:
    """清掉貼在圖邊、和角色不相連的小塊殘霧（RGBA 出圖偶爾在角落留一團）。"""
    work = alpha.point(lambda value: MAX_CHANNEL if value > ALPHA_CUTOFF else 0)
    total = _count(work)
    width, height = work.size
    drop = Image.new("L", work.size, 0)
    border = [(x, y) for x in range(width) for y in (0, height - 1)]
    border += [(x, y) for y in range(height) for x in (0, width - 1)]
    for point in border:
        if work.getpixel(point) != MAX_CHANNEL:
            continue
        ImageDraw.floodfill(work, point, FILLED)
        part = work.point(lambda value: MAX_CHANNEL if value == FILLED else 0)
        if _count(part) < EDGE_HAZE_MAX * total:
            drop = ImageChops.lighter(drop, part)
        work = ImageChops.subtract(work, part.point(lambda value: FILLED if value else 0))
    return ImageChops.subtract(alpha, drop)


def _follow_gradient(
    rgb: Image.Image, body: Image.Image, found: Image.Image, color: tuple[int, ...]
) -> Image.Image:
    """從 ``found`` 沿著顏色緩變的鄰居往外長（影子由淺到深時只靠一個主色抓不全）。"""
    width, height = rgb.size
    pixels, inside, out = rgb.load(), body.load(), found.copy()
    mark = out.load()
    stack = [(x, y) for y in range(height) for x in range(width) if mark[x, y]]
    while stack:
        x, y = stack.pop()
        here = pixels[x, y]
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if not (0 <= nx < width and 0 <= ny < height) or mark[nx, ny] or not inside[nx, ny]:
                continue
            there = pixels[nx, ny]
            if all(abs(a - b) <= SHADOW_STEP and abs(a - c) <= SHADOW_DRIFT
                   for a, b, c in zip(there, here, color)):
                mark[nx, ny] = MAX_CHANNEL
                stack.append((nx, ny))
    return out


def remove_ground_shadow(rgba: Image.Image) -> tuple[Image.Image, int]:
    """去掉透明背景立繪腳下的平塗影子，回傳 ``(影像, 清掉的像素數)``。

    取角色最下面一段裡「貼著透明區最多的顏色」，同色且碰到透明區的區塊合起來夠寬又夠扁、
    輪廓大多直接貼著透明，才當成影子；否則原圖不動、像素數 0。
    """
    alpha = rgba.getchannel("A")
    solid = alpha.point(lambda value: MAX_CHANNEL if value > ALPHA_CUTOFF else 0)
    box = solid.getbbox()
    if box is None:
        return rgba, 0
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    band = (left, bottom - max(1, round(height * SHADOW_BAND)), right, bottom)

    rgb = rgba.crop(band).convert("RGB")
    body = solid.crop(band)
    clear = ImageChops.invert(body)
    near_clear = clear.filter(ImageFilter.MaxFilter(9))
    counts: dict[tuple[int, int, int], int] = {}
    edge = ImageChops.multiply(body, near_clear)
    pixels = rgb.load()
    for index, on_edge in enumerate(edge.tobytes()):
        if on_edge:
            y, x = divmod(index, rgb.width)
            key = tuple(channel // QUANTIZE_STEP for channel in pixels[x, y])
            counts[key] = counts.get(key, 0) + 1
    if not counts:
        return rgba, 0
    color = tuple(
        value * QUANTIZE_STEP + QUANTIZE_STEP // 2 for value in max(counts, key=counts.get)
    )

    same = ImageChops.multiply(background_mask(rgb, color, SHADOW_TOLERANCE), body)
    found = Image.new("L", same.size, 0)
    for part in _components(same):
        if _count(part) >= 0.0001 * width * height and ImageChops.multiply(part, near_clear).getbbox():
            found = ImageChops.lighter(found, part)
    if found.getbbox() is None:
        return rgba, 0
    found = _follow_gradient(rgb, body, found, color)
    shape = found.getbbox()
    if (shape[2] - shape[0] < SHADOW_MIN_WIDTH * width
            or shape[3] - shape[1] > SHADOW_MAX_HEIGHT * height):
        return rgba, 0
    outline = ImageChops.subtract(found, found.filter(ImageFilter.MinFilter(3)))
    exposed = ImageChops.multiply(outline, clear.filter(ImageFilter.MaxFilter(5)))
    if _count(exposed) < SHADOW_MIN_OPEN * _count(outline):
        return rgba, 0

    # 影子邊緣的反鋸齒像素（容差放寬，但不吃鞋子的深色描線）
    rim = ImageChops.multiply(background_mask(rgb, color, SHADOW_RIM_TOLERANCE), body)
    for _ in range(2):
        found = ImageChops.lighter(
            found, ImageChops.multiply(found.filter(ImageFilter.MaxFilter(3)), rim))

    new_alpha = alpha.copy()
    new_alpha.paste(ImageChops.subtract(alpha.crop(band), found), band)
    # 淡色外圈會剩下一段段飄著的碎屑：和身體不相連的小塊一起清掉
    rest = new_alpha.crop(band)
    drop = rest.point(lambda value: MAX_CHANNEL if 0 < value <= ALPHA_CUTOFF else 0)
    for part in _components(rest.point(lambda value: MAX_CHANNEL if value > ALPHA_CUTOFF else 0)):
        if _count(part) < 0.002 * width * height and part.getbbox()[1] > 0:
            drop = ImageChops.lighter(drop, part)
    new_alpha.paste(ImageChops.subtract(rest, drop), band)

    removed = sum(alpha.histogram()[1:]) - sum(new_alpha.histogram()[1:])
    result = rgba.copy()
    result.putalpha(new_alpha)
    return result, removed


def _check_options(
    tolerance: Any, canvas: Any, margin: Any, feather: Any
) -> tuple[int, int, int]:
    """檢查數值參數，回傳 (canvas 寬, canvas 高, margin)。"""
    if isinstance(tolerance, bool) or not isinstance(tolerance, int):
        raise ValueError(f"tolerance 必須是 0–255 的整數：{tolerance!r}")
    if not 0 <= tolerance <= MAX_CHANNEL:
        raise ValueError(f"tolerance 必須是 0–255 的整數：{tolerance!r}")

    if not isinstance(canvas, (tuple, list)) or len(canvas) != 2:
        raise ValueError(f"canvas 必須是 (寬, 高)：{canvas!r}")
    width, height = canvas
    if (
        isinstance(width, bool)
        or isinstance(height, bool)
        or not isinstance(width, int)
        or not isinstance(height, int)
        or width <= 0
        or height <= 0
    ):
        raise ValueError(f"canvas 必須是兩個正整數：{canvas!r}")

    if isinstance(margin, bool) or not isinstance(margin, int) or margin < 0:
        raise ValueError(f"margin 必須是 0 或正整數：{margin!r}")
    if width - 2 * margin <= 0 or height - margin <= 0:
        raise ValueError(
            f"canvas {canvas!r} 減掉 margin {margin} 後沒有空間放角色"
        )

    if isinstance(feather, bool) or not isinstance(feather, int) or feather < 0:
        raise ValueError(f"feather 必須是 0 或正整數：{feather!r}")
    return width, height, margin


def cutout(
    image: Image.Image,
    tolerance: int = DEFAULT_TOLERANCE,
    canvas: tuple[int, int] = CANVAS,
    margin: int = DEFAULT_MARGIN,
    feather: int = DEFAULT_FEATHER,
    mode: str = "auto",
) -> tuple[Image.Image, dict[str, Any]]:
    """去背、裁切、縮放並貼進畫布，回傳 ``(RGBA 影像, 報告)``。

    步驟：取邊框主色當背景色 → 只把「與邊緣相連、顏色在 tolerance 內」的像素變透明
    （被角色圍住的同色區域保留）→ alpha 做 ``GaussianBlur(feather)`` 柔邊 → 裁到
    alpha > 16 的範圍 → 等比縮放到放得進 ``(canvas 寬 − 2×margin, canvas 高 − margin)``
    （可以放大）→ 貼在畫布底邊、水平置中。找不到角色（全部都是背景）→ ``ValueError``。

    ``mode``：``auto``（已有透明背景 → ``alpha``；背景色鮮明 → ``chroma``，否則 ``edge``）、
    ``edge``、``chroma``、``alpha``。
    ``alpha`` 模式：用 :func:`clean_alpha` 清淡霧、:func:`remove_ground_shadow` 清腳下影子（``tolerance``、``feather``
    不使用，報告的 ``background`` 是 ``(0, 0, 0)``）；來源沒有透明背景 → ``ValueError``。
    ``chroma`` 模式：與邊緣相連的背景（容差 tolerance）加上整張圖「非常接近背景色」（容差 7）的像素都去掉（包含被角色圍住的區塊），
    背景區多長 1 px，並對邊緣 5 px 內做去溢色（:func:`despill`）。

    報告：``{"background", "removed_ratio", "subject_box", "size", "mode", "shadow_pixels"}``。
    """
    canvas_width, canvas_height, margin = _check_options(
        tolerance, canvas, margin, feather
    )
    if mode not in MODES:
        raise ValueError(f"mode 必須是 {', '.join(MODES)} 之一：{mode!r}")

    transparent = mode in ("auto", MODE_ALPHA) and has_transparency(image)
    if mode == MODE_ALPHA and not transparent:
        raise ValueError("alpha mode needs an image with a transparent background")
    if transparent:
        used_mode = MODE_ALPHA
        color = (0, 0, 0)
        rgba = image.convert("RGBA")
        alpha = remove_edge_haze(clean_alpha(rgba.getchannel("A")))
        rgba.putalpha(alpha)
        rgba, shadow_pixels = remove_ground_shadow(rgba)
        alpha = rgba.getchannel("A")
        removed_ratio = alpha.histogram()[0] / float(alpha.size[0] * alpha.size[1])
    else:
        shadow_pixels = 0
        color = border_color(image)
        used_mode = mode if mode != "auto" else (MODE_CHROMA if is_chroma(color) else MODE_EDGE)
        mask = background_mask(image, color, tolerance)
        if used_mode == MODE_CHROMA:
            # 與邊緣相連的用 tolerance；被圍住的區塊只收「非常接近背景色」的像素（容差 7），
            # 避免把衣服上偏背景色的陰影也吃掉。
            tight = background_mask(image, color, min(tolerance, ENCLOSED_TOLERANCE))
            merged = ImageChops.lighter(connected_background(mask), tight)
            background = merged.filter(ImageFilter.MaxFilter(GROW_SIZE))
        else:
            background = connected_background(mask)
        removed_ratio = background.histogram()[MAX_CHANNEL] / float(
            background.size[0] * background.size[1]
        )

        rgba = image.convert("RGBA")
        if used_mode == MODE_CHROMA:
            zone = background.filter(ImageFilter.MaxFilter(FRINGE_SIZE))
            rgba = despill(rgba, color, zone).convert("RGBA")
        alpha = ImageChops.invert(background)
        if feather:
            alpha = alpha.filter(ImageFilter.GaussianBlur(feather))
        rgba.putalpha(alpha)

    subject = alpha.point(lambda value: MAX_CHANNEL if value > ALPHA_CUTOFF else 0)
    subject_box = subject.getbbox()
    if subject_box is None:
        raise ValueError("no subject found: the image is all background")

    cropped = rgba.crop(subject_box)
    crop_width, crop_height = cropped.size
    available_width = canvas_width - 2 * margin
    available_height = canvas_height - margin
    scale = min(available_width / crop_width, available_height / crop_height)
    new_width = max(1, min(available_width, round(crop_width * scale)))
    new_height = max(1, min(available_height, round(crop_height * scale)))
    resized = cropped.resize((new_width, new_height), Image.LANCZOS)

    output = Image.new("RGBA", (canvas_width, canvas_height), (0, 0, 0, 0))
    left = (canvas_width - new_width) // 2
    top = canvas_height - new_height
    # alpha 模式直接貼（用自己當遮罩會把柔邊的透明度再乘一次）
    output.paste(resized, (left, top), None if used_mode == MODE_ALPHA else resized)

    report = {
        "background": tuple(color),
        "removed_ratio": removed_ratio,
        "subject_box": subject_box,
        "size": output.size,
        "mode": used_mode,
        "shadow_pixels": shadow_pixels,
    }
    return output, report


def cutout_file(src: Path, dst: Path, **options: Any) -> dict[str, Any]:
    """讀 ``src``（PNG／JPG／WEBP）→ :func:`cutout` → 存成 PNG ``dst``（自動建資料夾）。

    ``src`` 不存在 → ``FileNotFoundError``；``dst`` 與 ``src`` 相同、或副檔名不是
    ``.png`` → ``ValueError``。回傳 cutout 的報告。
    """
    src_path = Path(src)
    dst_path = Path(dst)
    if not src_path.is_file():
        raise FileNotFoundError(f"找不到來源圖：{src_path}")
    if dst_path.suffix.lower() != PNG_SUFFIX:
        raise ValueError(f"輸出必須是 .png：{dst_path.name}")
    try:
        same_file = src_path.resolve() == dst_path.resolve()
    except OSError as exc:
        raise ValueError(f"無法解析路徑：{exc}") from exc
    if same_file:
        raise ValueError(f"輸出不可覆蓋來源圖：{dst_path}")

    with Image.open(src_path) as image:
        output, report = cutout(image, **options)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    output.save(dst_path, format="PNG")
    return report


def main(argv: list[str] | None = None) -> int:
    """``python -m t2vn.sprite_cutout --src in.png --dst out.png [--tolerance 40]``。"""
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError, OSError):
        pass

    parser = argparse.ArgumentParser(
        prog="sprite_cutout.py",
        description="把立繪的單色背景變透明，裁切後貼進 800×1600 畫布。",
    )
    parser.add_argument("--src", required=True, help="來源圖（PNG／JPG／WEBP）")
    parser.add_argument("--dst", required=True, help="輸出 PNG")
    parser.add_argument(
        "--tolerance", type=int, default=DEFAULT_TOLERANCE, help="背景色容差 0–255"
    )
    parser.add_argument("--mode", choices=MODES, default="auto", help="去背模式")

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        return 0 if code == 0 else 1

    try:
        report = cutout_file(
            Path(args.src), Path(args.dst), tolerance=args.tolerance, mode=args.mode
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    red, green, blue = report["background"]
    percent = round(report["removed_ratio"] * 100)
    source = "transparent" if report["mode"] == MODE_ALPHA else f"({red}, {green}, {blue})"
    print(f"ok: background {source}, removed {percent}% -> {args.dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
