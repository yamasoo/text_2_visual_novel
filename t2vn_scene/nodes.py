"""ComfyUI 節點：場景地圖、場景組裝、場景渲染。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from . import scene_core
from .detect_nodes import T2VNFaceDetect

CATEGORY = "t2vn/scene"


def _out_dir() -> Path:
    try:
        import folder_paths  # ComfyUI

        return Path(folder_paths.get_output_directory())
    except Exception:  # noqa: BLE001 — 在 ComfyUI 之外（測試）時用目前資料夾
        return Path.cwd() / "output"


def _np(t):
    return t.detach().cpu().numpy() if hasattr(t, "detach") else np.asarray(t)


def _to_pil(image, mask=None):
    """IMAGE（[B,H,W,3 或 4]，0–1）轉 PIL；mask 是 ComfyUI 慣例（1＝透明，LoadImage 的 MASK 輸出）。"""
    if isinstance(image, Image.Image):                    # 已經是 PIL（8 位元）：不能再當 0–1 張量乘 255
        return image
    a = _np(image)
    if a.ndim == 4:
        a = a[0]
    a = np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8)
    if a.shape[2] == 4:
        return Image.fromarray(a, "RGBA")
    im = Image.fromarray(a[..., :3], "RGB")
    if mask is not None:
        m = _np(mask)
        if m.ndim == 3:
            m = m[0]
        alpha = np.clip((1.0 - m) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        if alpha.shape == a.shape[:2]:
            im = im.convert("RGBA")
            im.putalpha(Image.fromarray(alpha, "L"))
    return im


def _to_tensor(im: Image.Image):
    import torch

    return torch.from_numpy(np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0)[None, ...]


class T2VNSceneMaps:
    """從背景圖產生場景地圖：R＝深度、G＝水面、B＝天空／雲。深度可以接 Depth Anything 等節點的輸出。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"background": ("IMAGE",), "guess_water": ("BOOLEAN", {"default": False, "tooltip": "用顏色猜水面。不準（鋪石、建築會誤判），預設關閉"})}, "optional": {"depth": ("IMAGE",)}}

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("maps",)
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, background, guess_water=False, depth=None):
        maps = scene_core.make_maps(_to_pil(background).convert("RGB"), _to_pil(depth).convert("L") if depth is not None else None, guess_water=guess_water)
        return (_to_tensor(maps),)


class T2VNSceneBuild:
    """把背景（＋角色）＋特效設定組成單檔 HTML；可同時匯出 Wallpaper Engine 專案。"""

    @classmethod
    def INPUT_TYPES(cls):
        presets = [scene_core.PRESET_LABELS[k] + " | " + k for k in scene_core.PRESET_IDS]
        positions = ["自訂 | custom"] + [scene_core.POSITION_LABELS[k] + " | " + k for k in scene_core.POSITIONS]
        poses = [scene_core.POSE_LABELS[k] + " | " + k for k in scene_core.POSES]
        moods = ["依預設"] + [scene_core.MOOD_LABELS[k] + " | " + k for k in scene_core.MOOD_IDS]
        return {
            "required": {
                "background": ("IMAGE",),
                "name": ("STRING", {"default": "scene"}),
                "preset": (presets, {"default": presets[0]}),
                "mood": (moods, {"default": moods[0]}),
                "wind_level": ("INT", {"default": -1, "min": -1, "max": 5, "tooltip": "0 無風 … 5 暴風；-1＝依預設"}),
                "sun_x": ("FLOAT", {"default": 0.9, "min": 0.0, "max": 1.0, "step": 0.01, "tooltip": "光源在背景圖的位置（0–1）"}),
                "sun_y": ("FLOAT", {"default": 0.05, "min": 0.0, "max": 1.0, "step": 0.01}),
                "feet_x": ("FLOAT", {"default": 0.58, "min": 0.0, "max": 1.0, "step": 0.01, "tooltip": "角色腳底位置（character_position 選自訂時才有效）"}),
                "feet_y": ("FLOAT", {"default": 0.935, "min": 0.5, "max": 1.0, "step": 0.005}),
                "character_height": ("FLOAT", {"default": 0.82, "min": 0.2, "max": 1.2, "step": 0.01, "tooltip": "角色高度占背景高度的比例"}),
                "export_wallpaper_engine": ("BOOLEAN", {"default": False}),
            },
            "optional": {
                "maps": ("IMAGE", {"tooltip": "沒接＝自動生成"}),
                "character": ("IMAGE", {"tooltip": "透明背景立繪。接 RGBA 的 VAE 解碼結果，或 LoadImage 的 IMAGE＋character_mask"}),
                "character_mask": ("MASK",),
                "lab_folder": ("STRING", {"default": "", "tooltip": "視覺實驗室輸出資料夾（含 base.png／eyes.png／mouth.png）；填了就用它，不看 character"}),
                "character_position": (positions, {"default": positions[0], "tooltip": "角色左右位置：左／左偏／中／右偏／右；「自訂」＝用上面的 feet_x"}),
                "pose": (poses, {"default": poses[0], "tooltip": "站／坐／臥／躺。非站姿會用姿勢預設的大小與接觸高度（feet_y、character_height 維持預設值時）"}),
                "character_width": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 1.0, "step": 0.01, "tooltip": "角色寬度占背景寬度（0＝不用，依姿勢預設或 character_height）；躺臥用這個最直覺"}),
                "clean_character": ("BOOLEAN", {"default": True, "tooltip": "清掉立繪四周的淡霧（方框）、腳底影子與碎片；lab_folder 的輸出不處理"}),
            },
        }

    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("html_path", "wallpaper_engine_dir")
    FUNCTION = "run"
    OUTPUT_NODE = True
    CATEGORY = CATEGORY

    def run(self, background, name, preset, mood, wind_level, sun_x, sun_y, feet_x, feet_y, character_height,
            export_wallpaper_engine, maps=None, character=None, character_mask=None, lab_folder="",
            character_position="自訂 | custom", clean_character=True, pose="站 | stand", character_width=0.0):
        pos_id = character_position.split("|")[-1].strip()
        if pos_id in scene_core.POSITIONS:
            feet_x = scene_core.POSITIONS[pos_id]
        pose_id = pose.split("|")[-1].strip()
        stage = {"feetX": feet_x}
        if pose_id == "stand" or feet_y != 0.935:
            stage["feetY"] = feet_y
        if pose_id == "stand" or character_height != 0.82:
            stage["height"] = character_height
        if character_width and character_width > 0:
            stage["width"] = float(character_width)      # 以寬度定大小時，高度由 build_html 依裁切後的寬高比換算
            stage.pop("height", None)
        return _assemble(background, name, preset, mood, wind_level, (sun_x, sun_y), stage, pose_id, export_wallpaper_engine,
                         maps, character, character_mask, lab_folder, clean_character)


FIT_MODES = ["自動（直圖完整顯示、橫圖填滿） | auto", "完整顯示（直圖不裁切） | fit", "填滿畫面（可能裁切） | cover"]


def _assemble(background, name, preset, mood, wind_level, sun, stage, pose_id, export_wallpaper_engine, maps, character, character_mask,
              lab_folder, clean_character, whole=False, preview=None, motion=None, eyes_layer=None, mouth_layer=None, motion_amp=1.0, fit_mode="auto"):
    safe = scene_core.safe_name(name)
    preset_id = preset.split("|")[-1].strip()
    defaults = {"preset": preset_id}
    fit = str(fit_mode or "auto").split("|")[-1].strip()
    if fit in ("fit", "cover"):                    # auto＝不寫，網頁依圖片方向決定（直圖 fit、橫圖 cover）
        defaults["fit_mode"] = fit
    if not mood.startswith("依預設"):
        defaults["mood"] = mood.split("|")[-1].strip()
    if wind_level >= 0:
        defaults["wind"] = int(wind_level)
    ch = eyes = mouth = None
    lab = Path(lab_folder.strip().strip('"')) if lab_folder and lab_folder.strip() else None
    if lab:
        if not (lab / "base.png").is_file():
            raise FileNotFoundError(f"lab_folder 裡找不到 base.png：{lab}")
        ch = lab / "base.png"
        eyes = lab / "eyes.png" if (lab / "eyes.png").is_file() else None
        mouth = lab / "mouth.png" if (lab / "mouth.png").is_file() else None
    elif character is not None:
        ch = _to_pil(character, character_mask).convert("RGBA")
    if eyes_layer is not None:
        eyes = eyes_layer
    if mouth_layer is not None:
        mouth = mouth_layer
    bg = _to_pil(background).convert("RGB")
    html = scene_core.build_html(
        bg, maps=_to_pil(maps).convert("RGB") if maps is not None else None, character=ch, eyes=eyes, mouth=mouth,
        sun=sun, stage=stage, pose=pose_id, clean=bool(clean_character and not lab), name=safe, title=name, defaults=defaults,
        whole=whole, motion=motion, motion_amp=motion_amp)
    out = _out_dir() / "scene" / safe
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{safe}.html"
    path.write_text(html, encoding="utf-8")
    we = ""
    if export_wallpaper_engine:
        we = str(scene_core.export_wallpaper_engine(html, out / "wallpaper_engine", title=name, preview=preview or bg, defaults=defaults))
    return {"ui": {"text": [str(path)]}, "result": (str(path), we)}


class T2VNSceneBuildSimple:
    """場景組裝（簡易）：以姿勢為中心。每種姿勢自帶合理的大小與接地高度，只要選姿勢、位置，再微調。"""

    @classmethod
    def INPUT_TYPES(cls):
        presets = [scene_core.PRESET_LABELS[k] + " | " + k for k in scene_core.PRESET_IDS]
        moods = ["依預設"] + [scene_core.MOOD_LABELS[k] + " | " + k for k in scene_core.MOOD_IDS]
        poses = [scene_core.POSE_LABELS[k] + " | " + k for k in scene_core.POSES]
        positions = [scene_core.POSITION_LABELS[k] + " | " + k for k in ("left", "left_third", "center", "right_third", "right")]
        return {
            "required": {
                "background": ("IMAGE",),
                "name": ("STRING", {"default": "scene"}),
                "preset": (presets, {"default": presets[0]}),
                "mood": (moods, {"default": moods[0]}),
                "wind_level": ("INT", {"default": -1, "min": -1, "max": 5, "tooltip": "0 無風 … 5 暴風；-1＝依預設"}),
                "pose": (poses, {"default": poses[0], "tooltip": "站／坐／臥／躺：決定預設大小與接地高度（躺臥用寬度、站坐用高度）"}),
                "position": (positions, {"default": positions[2], "tooltip": "角色在畫面左右的位置"}),
                "x_offset": ("FLOAT", {"default": 0.0, "min": -0.5, "max": 0.5, "step": 0.01, "tooltip": "左右微調（＋往右）"}),
                "size_scale": ("FLOAT", {"default": 1.0, "min": 0.2, "max": 2.5, "step": 0.05, "tooltip": "相對這個姿勢預設大小的倍率：1＝預設，1.2＝大 20%"}),
                "y_offset": ("FLOAT", {"default": 0.0, "min": -0.5, "max": 0.5, "step": 0.01, "tooltip": "接地高度微調（＋往下、－往上）"}),
                "export_wallpaper_engine": ("BOOLEAN", {"default": True}),
            },
            "optional": {
                "maps": ("IMAGE", {"tooltip": "沒接＝自動生成"}),
                "character": ("IMAGE", {"tooltip": "透明背景立繪"}),
                "character_mask": ("MASK",),
                "lab_folder": ("STRING", {"default": "", "tooltip": "視覺實驗室輸出資料夾（含 base／eyes／mouth）；填了就用它，才有眨眼和說話"}),
                "clean_character": ("BOOLEAN", {"default": True, "tooltip": "清掉四周淡霧、腳底影子與碎片"}),
                "sun_x": ("FLOAT", {"default": 0.9, "min": 0.0, "max": 1.0, "step": 0.01, "tooltip": "光源在背景圖的位置"}),
                "sun_y": ("FLOAT", {"default": 0.05, "min": 0.0, "max": 1.0, "step": 0.01}),
            },
        }

    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("html_path", "wallpaper_engine_dir")
    FUNCTION = "run"
    OUTPUT_NODE = True
    CATEGORY = CATEGORY

    def run(self, background, name, preset, mood, wind_level, pose, position, x_offset, size_scale, y_offset, export_wallpaper_engine,
            maps=None, character=None, character_mask=None, lab_folder="", clean_character=True, sun_x=0.9, sun_y=0.05):
        pose_id = pose.split("|")[-1].strip()
        stage = scene_core.pose_stage(pose_id, position.split("|")[-1].strip(), x_offset, size_scale, y_offset)
        return _assemble(background, name, preset, mood, wind_level, (sun_x, sun_y), stage, pose_id, export_wallpaper_engine,
                         maps, character, character_mask, lab_folder, clean_character)


class T2VNSceneConfig:
    """場景設定：只放選項（預設、氣氛、風、光源），輸出一份設定給組裝節點用。直立人像與整張圖兩條路共用。"""

    @classmethod
    def INPUT_TYPES(cls):
        presets = [scene_core.PRESET_LABELS[k] + " | " + k for k in scene_core.PRESET_IDS]
        moods = ["依預設"] + [scene_core.MOOD_LABELS[k] + " | " + k for k in scene_core.MOOD_IDS]
        return {"required": {
            "preset": (presets, {"default": presets[0]}),
            "mood": (moods, {"default": moods[0]}),
            "wind_level": ("INT", {"default": -1, "min": -1, "max": 5, "tooltip": "0 無風 … 5 暴風；-1＝依預設"}),
            "sun_x": ("FLOAT", {"default": 0.9, "min": 0.0, "max": 1.0, "step": 0.01, "tooltip": "光源在畫面的位置"}),
            "sun_y": ("FLOAT", {"default": 0.05, "min": 0.0, "max": 1.0, "step": 0.01}),
            "export_wallpaper_engine": ("BOOLEAN", {"default": True}),
            "fit_mode": (FIT_MODES, {"default": FIT_MODES[0], "tooltip": "畫面比例和圖片不同時怎麼放：直圖（手機桌布那種）預設完整顯示，兩側用圖片自己模糊補滿；橫圖預設填滿。想固定就選後兩個"}),
        }}

    RETURN_TYPES = ("T2VN_CONFIG",)
    RETURN_NAMES = ("config",)
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, preset, mood, wind_level, sun_x, sun_y, export_wallpaper_engine, fit_mode=FIT_MODES[0]):
        return ({"preset": preset, "mood": mood, "wind_level": int(wind_level), "sun": (float(sun_x), float(sun_y)),
                 "export_wallpaper_engine": bool(export_wallpaper_engine), "fit_mode": fit_mode},)


class T2VNSceneBuildWhole:
    """場景組裝（整張圖）：整張畫面（人物＋場景）一次生成，直接做視差與粒子；有接人物遮罩時，人物另成一層做呼吸與髮絲擺動。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE", {"tooltip": "整張完成圖（人物和場景在一起）"}),
                "config": ("T2VN_CONFIG",),
                "name": ("STRING", {"default": "scene_whole"}),
            },
            "optional": {
                "character_mask": ("MASK", {"tooltip": "人物遮罩（白＝人物）。不接＝只做視差與粒子，人物不單獨動"}),
                "maps": ("IMAGE", {"tooltip": "沒接＝自動生成深度等貼圖"}),
                "mask_grow": ("INT", {"default": 8, "min": 0, "max": 30, "tooltip": "背景板補洞時把人物區域外擴幾像素。人物動起來時背後露出黑色描邊碎片，就把它調大"}),
                "mask_feather": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 8.0, "step": 0.1, "tooltip": "人物邊緣羽化"}),
                "mask_max_cover": ("FLOAT", {"default": 0.95, "min": 0.3, "max": 1.0, "step": 0.01, "tooltip": "遮罩佔畫面超過這個比例就視為分割失敗而忽略。躺滿畫面的大構圖可以調高"}),
                "motion_mask": ("MASK", {"tooltip": "擺動遮罩（白＝頭髮、衣服）。接了以後，風吹的擺動只作用在白色區域，身體和臉不動；不接＝整個人物層一起輕微擺動"}),
                "motion_blur": ("INT", {"default": 12, "min": 0, "max": 60, "tooltip": "擺動遮罩邊緣羽化（像素，以 1920 寬計）。邊緣太硬擺動時會撕裂"}),
                "eyes_image": ("IMAGE", {"tooltip": "閉眼版的整張圖（用「臉部貼回」輸出的結果圖）"}),
                "eye_mask": ("MASK", {"tooltip": "眼睛區域（全圖尺寸，白＝眼睛；用「臉部貼回」輸出的混合遮罩）。和 eyes_image 一起接才會眨眼"}),
                "mouth_image": ("IMAGE", {"tooltip": "張嘴版的整張圖"}),
                "mouth_mask": ("MASK", {"tooltip": "嘴巴區域（全圖尺寸）。和 mouth_image 一起接；網頁裡勾「說話」才會動"}),
                "motion_strength": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 6.0, "step": 0.1, "tooltip": "擺動遮罩區域（頭髮、衣服）的擺動幅度倍率。太晃就調小，不太動就調大"}),
                "root_fix_percent": ("FLOAT", {"default": 4.0, "min": 0.0, "max": 20.0, "step": 0.5, "tooltip": "髮根固定：離身體（人物遮罩裡不在擺動遮罩內的部分）這個寬度（佔畫面寬度 %）以內的擺動逐漸減到 0，只有遠離身體的髮尾、裙擺會動。0＝關閉（整個遮罩均勻擺動）。需要接人物遮罩"}),
            },
        }

    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("html_path", "wallpaper_engine_dir")
    FUNCTION = "run"
    OUTPUT_NODE = True
    CATEGORY = CATEGORY

    def run(self, image, config, name, character_mask=None, maps=None, mask_grow=8, mask_feather=1.0, mask_max_cover=0.95, motion_mask=None, motion_blur=12,
            eyes_image=None, eye_mask=None, mouth_image=None, mouth_mask=None, motion_strength=1.0, root_fix_percent=4.0):
        img = _to_pil(image).convert("RGB")
        mask = None
        if character_mask is not None:
            m = _np(character_mask)
            m = m[0] if m.ndim == 3 else m
            mask = Image.fromarray((np.clip(m, 0, 1) * 255).astype(np.uint8), "L")
        plate, char = scene_core.whole_layers(img, mask, grow=mask_grow, feather=mask_feather, max_cover=mask_max_cover)
        motion = None
        if motion_mask is not None and char is not None:
            mm = _np(motion_mask)
            mm = mm[0] if mm.ndim == 3 else mm
            motion = Image.fromarray((np.clip(mm, 0, 1) * 255).astype(np.uint8), "L").resize(img.size, Image.LANCZOS)
            if root_fix_percent > 0 and mask is not None:
                from . import face_nodes
                mw = np.asarray(motion, np.float32) / 255.0
                pw = np.asarray(mask.resize(img.size, Image.LANCZOS), np.float32) / 255.0
                motion = Image.fromarray((np.clip(face_nodes.root_weight(mw, pw, root_fix_percent / 100.0 * img.size[0]), 0, 1) * 255).astype(np.uint8), "L")
            if motion_blur > 0:
                import cv2
                motion = Image.fromarray(cv2.GaussianBlur(np.asarray(motion), (0, 0), motion_blur * img.size[0] / 1920.0))
        def layer(im, mk):
            if im is None or mk is None or char is None:
                return None
            rgb = _to_pil(im).convert("RGB").resize(img.size, Image.LANCZOS)
            a = _np(mk)
            a = a[0] if a.ndim == 3 else a
            alpha = Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8), "L").resize(img.size, Image.LANCZOS)
            out = rgb.convert("RGBA")
            out.putalpha(alpha)
            return out

        return _assemble(plate, name, config["preset"], config["mood"], config["wind_level"], config["sun"], {}, "stand",
                         config["export_wallpaper_engine"], maps, char, None, "", False, whole=True, preview=img, motion=motion, motion_amp=motion_strength,
                         eyes_layer=layer(eyes_image, eye_mask), mouth_layer=layer(mouth_image, mouth_mask),
                         fit_mode=config.get("fit_mode", "auto"))


class T2VNMotionMask:
    """擺動遮罩整理：自動遮罩（頭髮＋衣服）太大時，用手塗範圍收斂，扣掉皮膚與眼口，去掉小碎塊。"""

    @classmethod
    def INPUT_TYPES(cls):
        from . import face_nodes

        return {"required": {"mode": (face_nodes.MODES, {"default": face_nodes.MODES[0]})},
                "optional": {
                    "auto_mask": ("MASK", {"tooltip": "自動遮罩（例如 頭髮＋衣服）"}),
                    "paint_mask": ("MASK", {"tooltip": "手塗遮罩：LoadImage 右鍵 Open in MaskEditor 塗出「允許擺動」的地方（頭髮、裙擺…）"}),
                    "skin_mask": ("MASK", {"tooltip": "皮膚遮罩（會被扣掉，身體不動）"}),
                    "protect_mask": ("MASK", {"tooltip": "要保護不動的區域（眼睛、嘴遮罩）"}),
                    "extra_mask": ("MASK", {"tooltip": "額外加進來的遮罩（聯集），例如手塗的衣服。不接＝沒有；接到被靜音的節點等於沒接"}),
                    "person_mask": ("MASK", {"tooltip": "人物遮罩。接了而且 edge_band_percent>0，只有靠近人物輪廓的地方會動（身體內部不動）"}),
                    "min_area_percent": ("FLOAT", {"default": 0.1, "min": 0.0, "max": 5.0, "step": 0.05, "tooltip": "小於畫面這個百分比的碎塊會被去掉"}),
                    "shrink": ("INT", {"default": 0, "min": 0, "max": 40, "tooltip": "往內縮幾個像素（避免擺動時把身體邊緣帶出來）"}),
                    "feather": ("INT", {"default": 0, "min": 0, "max": 60, "tooltip": "邊緣羽化；場景組裝本身也會再羽化，通常 0 即可"}),
                    "edge_band_percent": ("FLOAT", {"default": 3.0, "min": 0.0, "max": 30.0, "step": 0.5, "tooltip": "輪廓帶寬度（佔畫面寬度的百分比）。距離人物輪廓超過這個寬度的地方不會動，越靠輪廓動得越多。0＝關閉。白色範圍太大時調小（例如 1.5）"}),
                }}

    RETURN_TYPES = ("MASK",)
    RETURN_NAMES = ("motion_mask",)
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, mode, auto_mask=None, paint_mask=None, skin_mask=None, protect_mask=None, person_mask=None, min_area_percent=0.1, shrink=0, feather=0, edge_band_percent=3.0, extra_mask=None):
        from . import face_nodes

        return (face_nodes._out_mask(face_nodes.motion_mask(auto_mask, paint_mask, skin_mask, protect_mask, mode, min_area_percent, shrink, feather, person_mask, edge_band_percent, extra_mask)),)


class T2VNMaskRefine:
    """色彩選取：大略塗一下頭髮／衣服，自動依塗抹區的顏色找出邊緣精確的遮罩（不用塗得很準）。"""

    @classmethod
    def INPUT_TYPES(cls):
        from . import face_nodes

        return {"required": {
            "image": ("IMAGE", {"tooltip": "原圖（乾淨的完成圖，不是塗過的那張）"}),
            "mask": ("MASK", {"tooltip": "大略塗出的遮罩（LoadImage + MaskEditor）"}),
            "mode": (face_nodes.REFINE_MODES, {"default": face_nodes.REFINE_MODES[0]}),
            "tolerance": ("FLOAT", {"default": 24.0, "min": 2.0, "max": 80.0, "step": 1.0, "tooltip": "顏色容許差（Lab）：越大選得越多，漏到背景就調小"}),
            "grow": ("INT", {"default": 24, "min": 0, "max": 400, "step": 2, "tooltip": "最多往塗抹範圍外找幾像素"}),
            "smooth": ("INT", {"default": 2, "min": 0, "max": 20, "step": 1}),
        }}

    RETURN_TYPES = ("MASK",)
    RETURN_NAMES = ("mask",)
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, image, mask, mode, tolerance, grow, smooth):
        from . import face_nodes

        return (face_nodes._out_mask(face_nodes.mask_refine(image, mask, mode, tolerance, grow, smooth)),)


class T2VNFaceCrop:
    """臉部轉正裁切：依眼睛→嘴的連線把臉轉正（嘴在下）並裁成方塊，給重繪畫閉眼／張嘴。橫躺、側躺的圖也適用。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "image": ("IMAGE",),
            "eye_mask": ("MASK", {"tooltip": "眼睛區域：LoadImage 右鍵 Open in MaskEditor 用筆刷塗（可以不規則）"}),
            "target": (["眼睛", "嘴", "眼睛＋嘴"], {"default": "眼睛"}),
            "padding": ("FLOAT", {"default": 0.5, "min": 0.0, "max": 2.0, "step": 0.05, "tooltip": "裁切範圍比遮罩外擴多少（給模型看周圍的臉）"}),
            "size": ("INT", {"default": 512, "min": 128, "max": 1536, "step": 64}),
        }, "optional": {
            "mouth_mask": ("MASK", {"tooltip": "嘴巴區域；有眼和嘴兩個遮罩才能自動算出臉的角度"}),
            "angle": ("FLOAT", {"default": 999.0, "min": -999.0, "max": 999.0, "step": 1.0, "tooltip": "手動角度（度，順時針為正）；999＝自動"}),
        }}

    RETURN_TYPES = ("IMAGE", "MASK", "T2VN_FACE")
    RETURN_NAMES = ("crop", "crop_mask", "face_info")
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, image, eye_mask, target, padding, size, mouth_mask=None, angle=999.0):
        from . import face_nodes

        crop, cmask, info = face_nodes.face_crop(image, eye_mask, mouth_mask, target, padding, size, None if angle >= 999 else angle)
        return (face_nodes._out_img(crop), face_nodes._out_mask(cmask), info)


class T2VNFacePaste:
    """臉部貼回：把重繪好的轉正小圖轉回原本的角度貼回原圖。輸出結果圖與全圖尺寸的混合遮罩，直接接到場景組裝的 eyes／mouth。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "original": ("IMAGE",), "edited": ("IMAGE", {"tooltip": "重繪後的小圖（和 crop 同一張，已畫好閉眼或張嘴）"}),
            "face_info": ("T2VN_FACE",),
            "feather": ("FLOAT", {"default": 3.0, "min": 0.0, "max": 30.0, "step": 0.5}),
            "grow": ("INT", {"default": 2, "min": 0, "max": 30}),
        }, "optional": {"paste_mask": ("MASK", {"tooltip": "只換這個範圍（轉正座標，通常接 crop_mask）；不接＝整塊小圖都貼回"})}}

    RETURN_TYPES = ("IMAGE", "MASK")
    RETURN_NAMES = ("image", "blend_mask")
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, original, edited, face_info, feather, grow, paste_mask=None):
        from . import face_nodes

        res, alpha = face_nodes.face_paste(original, edited, face_info, paste_mask, feather, grow)
        return (face_nodes._out_img(res), face_nodes._out_mask(alpha))


class T2VNRegionCrop:
    """區域裁切：把遮罩區域（任何形狀、斜的也行）的外接正方形裁出來，給局部重繪用。眼睛、嘴、臉紅、手上的小物件…都能用。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "image": ("IMAGE",),
            "mask": ("MASK", {"tooltip": "要重繪的地方（白色）：LoadImage 右鍵 Open in MaskEditor 用筆刷塗，只塗要改的那一小塊"}),
            "padding_scale": ("FLOAT", {"default": 2.6, "min": 1.2, "max": 8.0, "step": 0.1, "tooltip": "裁切範圍是區域外接框的幾倍（給模型看周圍的臉，太小會畫不出上下文）"}),
            "size": ("INT", {"default": 1024, "min": 256, "max": 2048, "step": 64}),
        }, "optional": {
            "min_side": ("INT", {"default": 256, "min": 64, "max": 2048, "step": 32, "tooltip": "裁切正方形的最小邊長（像素，原圖尺寸）"}),
            "feather": ("FLOAT", {"default": 0.06, "min": 0.0, "max": 0.3, "step": 0.01, "tooltip": "區域邊緣羽化（占區域大小的比例）"}),
        }}

    RETURN_TYPES = ("IMAGE", "MASK", "T2VN_REGION")
    RETURN_NAMES = ("crop", "crop_mask", "region_info")
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, image, mask, padding_scale, size, min_side=256, feather=0.06):
        from . import face_nodes

        crop, cmask, info = face_nodes.region_crop(image, mask, padding_scale, size, min_side, feather)
        return (face_nodes._out_img(crop), face_nodes._out_mask(cmask), info)


class T2VNRegionPaste:
    """區域貼回：把重繪好的小圖貼回原圖的區域。image 是只有區域被換掉的全圖（＝差分圖），blend_mask 是全圖尺寸的區域遮罩；
    直接接到場景組裝的 eyes／mouth 的 image／mask，或存成 AVG 的差分圖。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "original": ("IMAGE",), "edited": ("IMAGE", {"tooltip": "重繪後的小圖（和 crop 同一張，已畫好閉眼、張嘴、微笑…）"}),
            "region_info": ("T2VN_REGION",),
            "only_changes": ("BOOLEAN", {"default": False, "tooltip": "只留明顯改過的地方（眼睛建議開：閉眼以外的膚色、陰影不跟著變）"}),
            "change_threshold": ("FLOAT", {"default": 0.1, "min": 0.01, "max": 0.6, "step": 0.01, "tooltip": "只留改過的地方時，色差超過多少才算改過"}),
        }}

    RETURN_TYPES = ("IMAGE", "MASK")
    RETURN_NAMES = ("image", "blend_mask")
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, original, edited, region_info, only_changes, change_threshold):
        from . import face_nodes

        res, alpha = face_nodes.region_paste(original, edited, region_info, only_changes, change_threshold)
        return (face_nodes._out_img(res), face_nodes._out_mask(alpha))


class T2VNSubjectCutout:
    """主體切出（動作戲用）：把主體、武器、對手各切成去背圖（RGBA），原本的位置補成背景。
    武器會從主體扣掉（獨立一層，握把當轉軸）。輸出的 RGBA 可直接存成 PNG，給 AVG 的「主體位移」當姿勢圖。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "image": ("IMAGE",),
            "main_mask": ("MASK", {"tooltip": "主體（人物／機體）：自動遮罩（Manga Person Mask）或手塗"}),
        }, "optional": {
            "weapon_mask": ("MASK", {"tooltip": "武器（刀劍槍），要塗到握住的手；不接＝沒有"}),
            "foe_mask": ("MASK", {"tooltip": "對手；不接＝沒有"}),
            "fill_grow": ("FLOAT", {"default": 0.0066, "min": 0.0, "max": 0.05, "step": 0.001, "tooltip": "補背景時遮罩外擴多少（占圖寬的比例），避免留下輪廓"}),
        }}

    RETURN_TYPES = ("IMAGE", "IMAGE", "IMAGE", "IMAGE", "STRING")
    RETURN_NAMES = ("plate", "main_rgba", "weapon_rgba", "foe_rgba", "weapon_pivot")
    FUNCTION = "run"
    CATEGORY = CATEGORY

    def run(self, image, main_mask, weapon_mask=None, foe_mask=None, fill_grow=0.0066):
        from . import face_nodes

        plate, main, weapon, foe, pivot = face_nodes.subject_cutout(image, main_mask, weapon_mask, foe_mask, fill_grow)
        o = face_nodes._out_img
        return (o(plate), o(main), o(weapon), o(foe), pivot)


class T2VNSceneRender:
    """把場景 HTML 渲染成可無縫循環的影片／動圖／PNG 序列／單張圖（需要 playwright；影片與動圖還需要 ffmpeg）。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "html_path": ("STRING", {"forceInput": True}),
            "format": (["mp4", "webm", "gif", "webp", "apng", "frames", "still"], {"default": "mp4"}),
            "seconds": ("FLOAT", {"default": 12.0, "min": 2.0, "max": 120.0, "step": 1.0}),
            "fps": ("INT", {"default": 30, "min": 8, "max": 60}),
            "width": ("INT", {"default": 1920, "min": 320, "max": 3840, "step": 2}),
            "height": ("INT", {"default": 1080, "min": 180, "max": 2160, "step": 2}),
        }, "optional": {"browser_path": ("STRING", {"default": ""})}}

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("output_path",)
    FUNCTION = "run"
    OUTPUT_NODE = True
    CATEGORY = CATEGORY

    def run(self, html_path, format, seconds, fps, width, height, browser_path=""):  # noqa: A002
        render = Path(__file__).with_name("render.py")
        cmd = [sys.executable, str(render), html_path, "--format", format, "--seconds", str(seconds), "--fps", str(fps), "--size", f"{width}x{height}"]
        if browser_path.strip():
            cmd += ["--browser", browser_path.strip()]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("渲染失敗：\n" + (r.stderr or r.stdout)[-1500:] + "\n（需要在 ComfyUI 的 Python 裡 pip install playwright；影片/動圖另需 ffmpeg）")
        outs = [ln.split("：", 1)[1].strip() for ln in r.stdout.splitlines() if ln.startswith("輸出：")]
        return {"ui": {"text": outs}, "result": (outs[-1] if outs else "",)}


class T2VNSceneExportWE:
    """把場景 HTML 匯出成 Wallpaper Engine 的 Web 桌布專案資料夾（index.html + project.json + 預覽圖）。想要時再啟用（預設可靜音）。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"html_path": ("STRING", {"forceInput": True}), "title": ("STRING", {"default": "動態場景"})},
                "optional": {"preview": ("IMAGE", {"tooltip": "桌布預覽圖（例如完成圖或背景）"}),
                             "projects_dir": ("STRING", {"default": "", "tooltip": "選填：Wallpaper Engine 的 projects\\myprojects 資料夾路徑。填了就把專案直接複製過去（同名會覆蓋），到 WE 按重新整理就看得到；不填只輸出在 output 裡"})}}

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("wallpaper_engine_dir",)
    FUNCTION = "run"
    OUTPUT_NODE = True
    CATEGORY = CATEGORY

    def run(self, html_path, title, preview=None, projects_dir=""):
        import shutil

        p = Path(html_path)
        out = scene_core.export_wallpaper_engine(p.read_text(encoding="utf-8"), p.parent / "wallpaper_engine", title=title,
                                                 preview=_to_pil(preview) if preview is not None else None)
        shown = [str(out)]
        d = (projects_dir or "").strip().strip('"')
        if d:
            dst = Path(d) / ("t2vn_" + scene_core.safe_name(p.stem))
            if not Path(d).is_dir():
                raise RuntimeError("找不到 Wallpaper Engine 專案資料夾：%s（請填 projects\\myprojects 的完整路徑，或留空）" % d)
            shutil.copytree(out, dst, dirs_exist_ok=True)
            shown.append("已複製到 " + str(dst) + "（到 Wallpaper Engine 按重新整理）")
            out = dst
        return {"ui": {"text": shown}, "result": (str(out),)}


NODE_CLASS_MAPPINGS = {"T2VN_SceneMaps": T2VNSceneMaps, "T2VN_SceneBuild": T2VNSceneBuild, "T2VN_SceneBuildSimple": T2VNSceneBuildSimple,
                      "T2VN_SceneConfig": T2VNSceneConfig, "T2VN_SceneBuildWhole": T2VNSceneBuildWhole,
                      "T2VN_SceneRender": T2VNSceneRender, "T2VN_SceneExportWE": T2VNSceneExportWE,
                      "T2VN_MotionMask": T2VNMotionMask, "T2VN_FaceCrop": T2VNFaceCrop, "T2VN_FacePaste": T2VNFacePaste, "T2VN_MaskRefine": T2VNMaskRefine,
                      "T2VN_RegionCrop": T2VNRegionCrop, "T2VN_RegionPaste": T2VNRegionPaste, "T2VN_SubjectCutout": T2VNSubjectCutout,
                      "T2VN_FaceDetect": T2VNFaceDetect}
NODE_DISPLAY_NAME_MAPPINGS = {"T2VN_SceneMaps": "場景地圖（深度／水面／天空）", "T2VN_SceneBuild": "場景組裝（背景＋角色＋特效 → HTML）", "T2VN_SceneBuildSimple": "場景組裝（簡易：姿勢＋位置）",
                           "T2VN_SceneConfig": "場景設定（預設／氣氛／風）", "T2VN_SceneBuildWhole": "場景組裝（整張圖）", "T2VN_SceneRender": "場景渲染（影片／動圖／圖）", "T2VN_SceneExportWE": "匯出 Wallpaper Engine 專案",
                           "T2VN_MotionMask": "擺動遮罩整理", "T2VN_FaceCrop": "臉部轉正裁切（眼／口重繪用）", "T2VN_FacePaste": "臉部貼回（眼／口）", "T2VN_MaskRefine": "遮罩色彩精修（色彩選取）",
                           "T2VN_RegionCrop": "區域裁切（局部重繪用）", "T2VN_RegionPaste": "區域貼回（差分圖／眼口）", "T2VN_SubjectCutout": "主體切出（動作戲：主體／武器／對手）",
                           "T2VN_FaceDetect": "臉部偵測（動漫：臉／眼／口／臉頰遮罩）"}
