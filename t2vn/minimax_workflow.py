"""MiniMax H3 Ref2VA + Multiframe（ComfyUI API 格式）workflow 組裝與輸出檔解析。

純函式模組：不連 ComfyUI、不讀寫檔案，方便單測與由 ``single_scene`` 呼叫。
對應 ComfyUI 原生節點 ``MiniMaxH3ReferenceToVideo``、``MiniMaxH3AddGuide``、
``SamplerCustomAdvanced``、``VAEDecode``、``VAEDecodeAudio``、``CreateVideo``、``SaveVideo``。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

MAX_SEED = 2**63 - 1
MAX_REF_IMAGES = 9
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv", ".gif")

DEFAULT_MODELS: dict[str, str] = {
    "unet": "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
    "clip": "MiniMax-H3-TextEncoder-Qwen3VL-32B-11.5G_vis.gguf",
    "video_vae": "minimax_h3_video_vae_int8_convrot.safetensors",
    "audio_vae": "minimax_h3_audio_vae_fp32.safetensors",
    "turbo_lora": "minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors",
    "fl2v_turbo_lora": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
}


def _combo_options(object_info: dict[str, Any], node_name: str, input_name: str) -> list[str]:
    """從 ComfyUI ``/object_info`` 取出某節點某下拉選單的所有合法選項。"""
    node = object_info.get(node_name)
    if not isinstance(node, dict):
        return []
    inp = node.get("input") or {}
    for bucket in ("required", "optional"):
        spec = (inp.get(bucket) or {}).get(input_name)
        if not spec:
            continue
        if isinstance(spec, (list, tuple)) and spec:
            first = spec[0]
            if isinstance(first, list):
                return [str(x) for x in first]
            if first == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
                opts = spec[1].get("options")
                if isinstance(opts, list):
                    return [str(x) for x in opts]
    return []


def _match_choice(available: list[str], preferred: str, keywords: tuple[str, ...], *, exclude: tuple[str, ...] = ()) -> str:
    """從 ``available`` 中找最符合的模型檔名（支援子目錄前綴）。"""
    if not available:
        return ""
    pref_norm = preferred.replace("\\", "/").lower()
    pref_base = Path(pref_norm).name
    for item in available:
        norm = item.replace("\\", "/").lower()
        if norm == pref_norm or Path(norm).name == pref_base:
            return item
    scored: list[tuple[int, str]] = []
    for item in available:
        low = item.replace("\\", "/").lower()
        if any(ex in low for ex in exclude):
            continue
        if all(kw in low for kw in keywords):
            score = 0
            if "int8" in low or "nvfp4" in low:
                score += 2
            if "pruned" in low:
                score += 1
            scored.append((score, item))
    if scored:
        scored.sort(key=lambda pair: (-pair[0], len(pair[1]), pair[1]))
        return scored[0][1]
    return ""


def resolve_models(
    object_info: dict[str, Any] | None,
    overrides: dict[str, Any] | None = None,
    *,
    turbo: bool = False,
) -> dict[str, str]:
    """依 ComfyUI ``/object_info`` 自動解析本機已安裝的 MiniMax H3 模型名稱。

    - 優先匹配 ``ref2va``（使用 ``MiniMaxH3ReferenceToVideo`` + ``MiniMaxH3AddGuide``）；
      若本機尚未安裝 ``ref2va`` 但已有 ``fl2va``，自動降級為 ``fl2va`` 模式
      （使用 ``MiniMaxH3ImageToVideo`` 首尾幀 + ``MiniMaxH3AddGuide`` 中途關鍵幀），絕不混用不相容節點。
    - 若 ``object_info`` 為空（離線測試），直接套用預設值與 ``overrides``。
    """
    ov = {k: str(v).strip() for k, v in (overrides or {}).items() if v is not None and str(v).strip()}
    if not object_info:
        clip_name = ov.get("clip") or DEFAULT_MODELS["clip"]
        unet_name = ov.get("unet") or DEFAULT_MODELS["unet"]
        mode = ov.get("mode") or ("fl2va" if "fl2va" in unet_name.lower() else "ref2va")
        default_lora = DEFAULT_MODELS["fl2v_turbo_lora"] if mode == "fl2va" else DEFAULT_MODELS["turbo_lora"]
        return {
            "mode": mode,
            "unet": unet_name,
            "clip": clip_name,
            "clip_loader": "CLIPLoaderGGUF" if clip_name.lower().endswith(".gguf") else "CLIPLoader",
            "video_vae": ov.get("video_vae") or DEFAULT_MODELS["video_vae"],
            "audio_vae": ov.get("audio_vae") or DEFAULT_MODELS["audio_vae"],
            "turbo_lora": ov.get("turbo_lora") or (default_lora if turbo else ""),
        }

    unets = _combo_options(object_info, "UNETLoader", "unet_name")
    pref_unet = ov.get("unet") or DEFAULT_MODELS["unet"]
    unet = _match_choice(unets, pref_unet, ("minimax", "ref2va"), exclude=("fl2va", "t2va"))
    mode = "ref2va"
    if not unet:
        unet = _match_choice(unets, ov.get("unet") or "", ("minimax", "fl2va"), exclude=("ref2va", "t2va"))
        if unet:
            mode = "fl2va"
    if not unet:
        raise ValueError(
            "ComfyUI 找不到 MiniMax H3 權重（需要 minimax_h3_ref2va_* 或 minimax_h3_fl2va_*）；"
            "請確認模型已放入 diffusion_models/ 並重整 ComfyUI"
        )

    cond_node = "MiniMaxH3ReferenceToVideo" if mode == "ref2va" else "MiniMaxH3ImageToVideo"
    for required_node in (cond_node, "MiniMaxH3AddGuide", "SaveVideo", "CreateVideo"):
        if required_node not in object_info:
            raise ValueError(
                f"ComfyUI 缺少 {required_node} 節點：請確認 ComfyUI 已更新至原生支援 MiniMax H3 的版本（≥ 0.34.0）"
            )

    gguf_clips = _combo_options(object_info, "CLIPLoaderGGUF", "clip_name") if "CLIPLoaderGGUF" in object_info else []
    std_clips = _combo_options(object_info, "CLIPLoader", "clip_name") if "CLIPLoader" in object_info else []
    pref_clip = ov.get("clip") or DEFAULT_MODELS["clip"]
    clip = ""
    clip_loader = "CLIPLoaderGGUF"
    if pref_clip.lower().endswith(".gguf") and gguf_clips:
        clip = _match_choice(gguf_clips, pref_clip, ("minimax", "qwen"))
        clip_loader = "CLIPLoaderGGUF"
    if not clip and std_clips:
        clip = _match_choice(std_clips, pref_clip, ("minimax", "qwen"))
        if clip:
            clip_loader = "CLIPLoader"
    if not clip and gguf_clips:
        clip = _match_choice(gguf_clips, pref_clip, ("minimax",))
        clip_loader = "CLIPLoaderGGUF"
    if not clip:
        raise ValueError(
            "ComfyUI 找不到 MiniMax H3 Text Encoder（如 MiniMax-H3-TextEncoder-Qwen3VL-32B-11.5G_vis.gguf）"
        )

    vaes = _combo_options(object_info, "VAELoader", "vae_name")
    video_vae = _match_choice(vaes, ov.get("video_vae") or DEFAULT_MODELS["video_vae"], ("minimax", "video", "vae"))
    if not video_vae:
        raise ValueError("ComfyUI 找不到 MiniMax H3 Video VAE（如 minimax_h3_video_vae_int8_convrot.safetensors）")
    audio_vae = _match_choice(vaes, ov.get("audio_vae") or DEFAULT_MODELS["audio_vae"], ("minimax", "audio", "vae"))
    if not audio_vae:
        raise ValueError("ComfyUI 找不到 MiniMax H3 Audio VAE（如 minimax_h3_audio_vae_fp32.safetensors）")

    turbo_lora = ""
    if turbo:
        loras = _combo_options(object_info, "LoraLoaderModelOnly", "lora_name")
        if mode == "ref2va":
            turbo_lora = _match_choice(
                loras,
                ov.get("turbo_lora") or DEFAULT_MODELS["turbo_lora"],
                ("minimax", "ref2v", "turbo"),
                exclude=("fl2v",),
            )
        else:
            turbo_lora = _match_choice(
                loras,
                ov.get("turbo_lora") or DEFAULT_MODELS["fl2v_turbo_lora"],
                ("minimax", "fl2v", "turbo"),
                exclude=("ref2v",),
            )
        if not turbo_lora:
            need = "minimax_h3_ref2v_turbo_*" if mode == "ref2va" else "minimax_h3_fl2v_turbo_*"
            raise ValueError(
                f"已開啟 Turbo 加速但 ComfyUI 找不到對應 {mode} 的 Turbo LoRA（{need}）；請先取消勾選 Turbo 再送算"
            )

    has_tiled_vae = "1" if "VAEDecodeTiled" in object_info else "0"
    return {
        "mode": mode,
        "unet": unet,
        "clip": clip,
        "clip_loader": clip_loader,
        "video_vae": video_vae,
        "audio_vae": audio_vae,
        "turbo_lora": turbo_lora,
        "has_tiled_vae": has_tiled_vae,
    }


def snap_canvas(width: int, height: int) -> tuple[int, int]:
    """MiniMax H3 畫布寬高必須為 32 的倍數，且下限 256。"""
    w = max(256, int(round(width / 32.0)) * 32)
    h = max(256, int(round(height / 32.0)) * 32)
    return w, h


def compute_safe_canvas(width: int, height: int, *, max_pixels: int = 440_000) -> tuple[int, int]:
    """依原圖長寬比計算 16GB VRAM 安全的 MiniMax H3 畫布（面積 ≤ ``max_pixels``、32 倍數）。

    避免把 4:3 原圖硬壓成 16:9（如 1152×896 → 1344×768），造成首幀與 AddGuide 參考幀比例不連貫或爆顯存。
    """
    if width <= 0 or height <= 0:
        return 832, 480
    src_area = float(width * height)
    scale = 1.0 if src_area <= max_pixels else (max_pixels / src_area) ** 0.5
    w, h = snap_canvas(width * scale, height * scale)
    while w * h > max_pixels * 1.12 and (w > 256 or h > 256):
        if w >= h and w > 256:
            w -= 32
        elif h > 256:
            h -= 32
        else:
            break
    return w, h


def build_ref2va_workflow(
    *,
    prompt: str,
    ref_images: list[str],
    guides: list[dict[str, Any]],
    width: int,
    height: int,
    total_frames: int,
    fps: int = 24,
    seed: int = 1,
    steps: int = 20,
    sampler_name: str = "res_multistep",
    scheduler: str = "simple",
    ref_image_size: str = "match",
    models: dict[str, str] | None = None,
    turbo: bool = False,
    turbo_strength: float = 1.0,
    tiled_vae: bool = False,
    audio_mode: str = "off",
    filename_prefix: str = "video/t2vn_minimax_h3",
) -> dict[str, Any]:
    """組裝 MiniMax H3 Ref2VA + Multiframe（``Add Guide``）的 ComfyUI API workflow dict。"""
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        raise ValueError("prompt 必須是非空字串")
    if not ref_images:
        raise ValueError("至少需要 1 張參考幀（ref_images）")
    if len(ref_images) > MAX_REF_IMAGES:
        raise ValueError(f"ref_images 最多支援 {MAX_REF_IMAGES} 張")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
        raise ValueError(f"seed 必須是 0 到 {MAX_SEED} 的整數：{seed!r}")
    if isinstance(steps, bool) or not isinstance(steps, int) or not 1 <= steps <= 100:
        raise ValueError(f"steps 必須是 1 到 100 的整數：{steps!r}")
    if ref_image_size not in ("match", "max"):
        raise ValueError(f"ref_image_size 只接受 'match' 或 'max'：{ref_image_size!r}")

    w, h = snap_canvas(width, height)
    resolved = dict(DEFAULT_MODELS)
    if models:
        resolved.update({k: v for k, v in models.items() if v})
    clip_loader = resolved.get("clip_loader") or (
        "CLIPLoaderGGUF" if str(resolved["clip"]).lower().endswith(".gguf") else "CLIPLoader"
    )

    wf: dict[str, Any] = {}

    # 1. 模型載入（UNET / optional Turbo LoRA / Text Encoder / Video & Audio VAE）
    wf["unet_loader"] = {
        "class_type": "UNETLoader",
        "inputs": {"unet_name": resolved["unet"], "weight_dtype": "default"},
    }
    model_node = "unet_loader"
    if turbo and resolved.get("turbo_lora"):
        wf["lora_turbo"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": ["unet_loader", 0],
                "lora_name": resolved["turbo_lora"],
                "strength_model": float(turbo_strength),
            },
        }
        model_node = "lora_turbo"

    clip_inputs: dict[str, Any] = {"clip_name": resolved["clip"], "type": "minimax"}
    if clip_loader == "CLIPLoader":
        clip_inputs["device"] = "default"
    wf["clip_loader"] = {"class_type": clip_loader, "inputs": clip_inputs}

    wf["video_vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": resolved["video_vae"]}}

    # 2. 載入所有去重後的參考圖（LoadImage）
    img_nodes: dict[str, str] = {}

    def ensure_load_image(name: str) -> str:
        if name not in img_nodes:
            nid = f"load_img_{len(img_nodes) + 1}"
            wf[nid] = {"class_type": "LoadImage", "inputs": {"image": name}}
            img_nodes[name] = nid
        return img_nodes[name]

    # 3. 條件節點：ref2va 走 MiniMaxH3ReferenceToVideo；fl2va 走 MiniMaxH3ImageToVideo（首尾幀）+ 中途 AddGuide
    mode = str(resolved.get("mode") or ("fl2va" if "fl2va" in str(resolved.get("unet") or "").lower() else "ref2va"))
    clean_audio_mode = str(audio_mode or "off").strip().lower()
    if clean_audio_mode not in ("off", "ambient", "full"):
        clean_audio_mode = "off"
    need_audio_decode = clean_audio_mode != "off"
    if need_audio_decode or mode == "ref2va":
        wf["audio_vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": resolved["audio_vae"]}}
    guide_list = list(guides or ())
    if mode == "fl2va":
        fl2va_inputs: dict[str, Any] = {
            "clip": ["clip_loader", 0],
            "vae": ["video_vae", 0],
            "prompt": clean_prompt,
            "width": w,
            "height": h,
            "length": int(total_frames),
        }
        first_img = next((str(g.get("image") or "").strip() for g in guide_list if int(g.get("frame_idx", 0)) == 0 and g.get("image")), ref_images[0])
        fl2va_inputs["first_frame"] = [ensure_load_image(first_img), 0]
        last_img = next((str(g.get("image") or "").strip() for g in guide_list if int(g.get("frame_idx", 0)) == -1 and g.get("image")), "")
        if last_img:
            fl2va_inputs["last_frame"] = [ensure_load_image(last_img), 0]
        wf["ref2va"] = {"class_type": "MiniMaxH3ImageToVideo", "inputs": fl2va_inputs}
        remaining_guides = [g for g in guide_list if int(g.get("frame_idx", 0)) not in (0, -1)]
    else:
        ref2va_inputs: dict[str, Any] = {
            "clip": ["clip_loader", 0],
            "vae": ["video_vae", 0],
            "audio_vae": ["audio_vae", 0],
            "prompt": clean_prompt,
            "width": w,
            "height": h,
            "length": int(total_frames),
            "ref_image_size": ref_image_size,
        }
        for idx, img_name in enumerate(ref_images):
            nid = ensure_load_image(img_name)
            ref2va_inputs[f"ref_images.ref_image_{idx}"] = [nid, 0]
        wf["ref2va"] = {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": ref2va_inputs}
        remaining_guides = guide_list

    # 4. 串接 MiniMaxH3AddGuide 釘選各時間點關鍵幀（ref2va 全串；fl2va 串中途關鍵幀）
    cond_node = "ref2va"
    for g_idx, guide in enumerate(remaining_guides, 1):
        img_name = str(guide.get("image") or "").strip()
        if not img_name:
            continue
        frame_idx = int(guide.get("frame_idx", 0))
        img_nid = ensure_load_image(img_name)
        gid = f"guide_{g_idx}"
        wf[gid] = {
            "class_type": "MiniMaxH3AddGuide",
            "inputs": {
                "positive": [cond_node, 0],
                "vae": ["video_vae", 0],
                "latent": ["ref2va", 1],
                "image": [img_nid, 0],
                "frame_idx": frame_idx,
            },
        }
        cond_node = gid

    # 5. 取樣（MiniMax H3 CFG=1，走 BasicGuider + SamplerCustomAdvanced）
    wf["guider"] = {
        "class_type": "BasicGuider",
        "inputs": {"model": [model_node, 0], "conditioning": [cond_node, 0]},
    }
    wf["noise"] = {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}}
    wf["sampler"] = {"class_type": "KSamplerSelect", "inputs": {"sampler_name": sampler_name}}
    wf["scheduler"] = {
        "class_type": "BasicScheduler",
        "inputs": {
            "model": [model_node, 0],
            "scheduler": scheduler,
            "steps": steps,
            "denoise": 1.0,
        },
    }
    wf["sample"] = {
        "class_type": "SamplerCustomAdvanced",
        "inputs": {
            "noise": ["noise", 0],
            "guider": ["guider", 0],
            "sampler": ["sampler", 0],
            "sigmas": ["scheduler", 0],
            "latent_image": ["ref2va", 1],
        },
    }

    # 6. 解碼影音並存成 MP4（優先支援 VAEDecodeTiled 降低 16GB VRAM 解碼峰值）
    use_tiled = bool(tiled_vae) and str(resolved.get("has_tiled_vae", "1")) != "0"
    if use_tiled:
        wf["decode_video"] = {
            "class_type": "VAEDecodeTiled",
            "inputs": {
                "samples": ["sample", 0],
                "vae": ["video_vae", 0],
                "tile_size": 512,
                "overlap": 64,
                "temporal_size": 64,
                "temporal_overlap": 8,
            },
        }
    else:
        wf["decode_video"] = {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["sample", 0], "vae": ["video_vae", 0]},
        }
    create_inputs: dict[str, Any] = {
        "images": ["decode_video", 0],
        "fps": float(fps),
        "bit_depth": 8,
        "color_space": "sRGB",
        "chroma_subsampling": "auto",
        "codec": "none",
    }
    if need_audio_decode:
        wf["decode_audio"] = {
            "class_type": "VAEDecodeAudio",
            "inputs": {"samples": ["sample", 0], "vae": ["audio_vae", 0]},
        }
        create_inputs["audio"] = ["decode_audio", 0]
    wf["create_video"] = {
        "class_type": "CreateVideo",
        "inputs": create_inputs,
    }
    wf["save_video"] = {
        "class_type": "SaveVideo",
        "inputs": {
            "video": ["create_video", 0],
            "filename_prefix": str(filename_prefix or "video/t2vn_minimax_h3").strip(),
            "format": "mp4",
            "format.codec": "auto",
        },
    }

    return wf


def output_videos(outputs: Any) -> list[dict[str, str]]:
    """從 ComfyUI 歷史紀錄的 ``outputs`` 取出影片檔（相容 SaveVideo 的 ``images``+``animated`` 與 ``videos``/``gifs``）。"""
    if not isinstance(outputs, dict):
        return []
    files: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for node_id in sorted(outputs, key=lambda key: str(key)):
        node = outputs[node_id]
        if not isinstance(node, dict):
            continue
        is_animated = bool(node.get("animated"))
        for key in ("videos", "gifs", "images"):
            items = node.get(key)
            if not isinstance(items, list):
                continue
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                filename = entry.get("filename")
                if not isinstance(filename, str) or not filename.strip():
                    continue
                ext = Path(filename).suffix.lower()
                if key == "images" and not is_animated and ext not in VIDEO_EXTS:
                    continue
                subfolder = entry.get("subfolder") if isinstance(entry.get("subfolder"), str) else ""
                ftype = entry.get("type") if isinstance(entry.get("type"), str) and entry.get("type") else "output"
                sig = (filename, subfolder, ftype)
                if sig in seen:
                    continue
                seen.add(sig)
                files.append({
                    "node_id": str(node_id),
                    "filename": filename,
                    "subfolder": subfolder,
                    "type": ftype,
                })
    return files
