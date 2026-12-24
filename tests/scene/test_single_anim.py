"""單圖動態場景：影片／動圖輸出（路線 A）與 MiniMax H3 參考幀包（路線 B）測試。"""
from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from starlette.testclient import TestClient

from t2vn import minimax_workflow, single_scene
from t2vn.config import parse_config
from t2vn.server import create_app


def _png_bytes(size=(320, 240), color=(40, 80, 120, 255), mode="RGBA") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, "PNG")
    return buf.getvalue()


def _make_config(tmp_path: Path):
    lib = tmp_path / "lib"
    lib.mkdir(exist_ok=True)
    proj = tmp_path / "proj"
    proj.mkdir(exist_ok=True)
    return parse_config(
        {"project_root": str(proj), "book_library": {"path": str(lib), "access": "read_only"}, "books": []},
        base_dir=tmp_path,
    )


def test_export_anim_pack_with_face_layers(tmp_path: Path):
    cfg = _make_config(tmp_path)
    work = cfg.works_dir / "_lab"
    item = single_scene.create(cfg, work, "test_anim", _png_bytes((640, 360), (20, 30, 40), "RGB"))
    item_id = item["id"]
    d = single_scene.folder(work, item_id)

    # 放入閉眼與張嘴透明差分圖層
    (d / "face_eyes.png").write_bytes(_png_bytes((640, 360), (255, 0, 0, 128), "RGBA"))
    (d / "face_mouth.png").write_bytes(_png_bytes((640, 360), (0, 255, 0, 128), "RGBA"))

    res = single_scene.export_anim_pack(cfg, work, item_id, duration_sec=5.0, fps=24, loop_back=True)
    assert res["ref_count"] == 3
    assert res["guide_count"] == 4  # start + eyes + mouth + loop_back(-1)
    assert res["total_frames"] == 124
    assert res["recommended_size"] == "640x352"
    assert "<Picture 1>" in res["prompt"]
    assert "<Picture 2>" in res["prompt"]
    assert "<Picture 3>" in res["prompt"]

    zip_path = single_scene.anim_pack_zip_path(work, item_id)
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        assert {"ref_01_base.png", "ref_02_eyes_closed.png", "ref_03_mouth_open.png", "anim_prompt.txt", "anim_manifest.json"} <= names
        manifest = json.loads(zf.read("anim_manifest.json").decode("utf-8"))
        assert manifest["guides"][0]["frame_idx"] == 0
        assert manifest["guides"][-1]["frame_idx"] == -1


def test_render_video_guards_and_file_security(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _make_config(tmp_path)
    work = cfg.works_dir / "_lab"
    item = single_scene.create(cfg, work, "test_render", _png_bytes((320, 240), (10, 20, 30), "RGB"))
    item_id = item["id"]
    d = single_scene.folder(work, item_id)

    # 尚未建立 scene.html 時給出明確提示
    with pytest.raises(single_scene.SingleError, match="scene.html"):
        single_scene.render_video(cfg, work, item_id)

    # 寫一個假的 scene.html，但模擬缺少 ffmpeg
    (d / single_scene.HTML_NAME).write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(single_scene.shutil, "which", lambda cmd: None)
    with pytest.raises(single_scene.SingleError, match="playwright|ffmpeg"):
        single_scene.render_video(cfg, work, item_id)

    # 路徑穿越與非法副檔名應被拒絕
    with pytest.raises(single_scene.SingleError):
        single_scene.render_file_path(work, item_id, "../source.png")
    with pytest.raises(single_scene.SingleError):
        single_scene.render_file_path(work, item_id, "scene.exe")

    # 合法 renders/ 檔可被列出與取得
    rdir = d / single_scene.RENDER_DIR
    rdir.mkdir(parents=True, exist_ok=True)
    mp4 = rdir / "scene_6s_24fps_320x240.mp4"
    mp4.write_bytes(b"fake-mp4")
    listed = single_scene.list_renders(work, item_id)
    assert len(listed) == 1
    assert listed[0]["name"] == mp4.name
    assert single_scene.render_file_path(work, item_id, mp4.name) == mp4


def test_server_single_anim_pack_and_video_routes(tmp_path: Path):
    cfg = _make_config(tmp_path)
    work = cfg.works_dir / "_lab"
    item = single_scene.create(cfg, work, "api_item", _png_bytes((240, 360), (50, 60, 70), "RGB"))
    item_id = item["id"]

    app = create_app(cfg, llm_factory=lambda *a, **kw: None)
    client = TestClient(app, base_url="http://127.0.0.1:7866")

    r_pack = client.post(f"/api/lab/single/{item_id}/anim-pack", json={"duration_sec": 5, "fps": 24, "loop_back": True})
    assert r_pack.status_code == 200
    assert r_pack.json()["recommended_size"] == "256x352"

    r_zip = client.get(f"/api/lab/single/{item_id}/anim-pack.zip")
    assert r_zip.status_code == 200
    assert r_zip.headers["content-type"] == "application/zip"

    # 測試影片下載端點
    rdir = single_scene.folder(work, item_id) / single_scene.RENDER_DIR
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "clip.mp4").write_bytes(b"0000")
    r_vid = client.get(f"/api/lab/single/{item_id}/video?name=clip.mp4")
    assert r_vid.status_code == 200
    assert r_vid.headers["content-type"] == "video/mp4"


def _fake_object_info(*, with_ref2va: bool = True, with_fl2va: bool = True, with_turbo: bool = True) -> dict:
    unets = []
    if with_fl2va:
        unets.append("minimax/minimax_h3_fl2va_pruned_int8_convrot.safetensors")
    if with_ref2va:
        unets.append("minimax/minimax_h3_ref2va_pruned_int8_convrot.safetensors")
    loras = ["minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors"]
    if with_turbo:
        loras.append("minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors")
    return {
        "MiniMaxH3ReferenceToVideo": {"input": {"required": {}, "optional": {}}},
        "MiniMaxH3ImageToVideo": {"input": {"required": {}, "optional": {}}},
        "MiniMaxH3AddGuide": {"input": {"required": {}, "optional": {}}},
        "CreateVideo": {"input": {"required": {}, "optional": {}}},
        "SaveVideo": {"input": {"required": {}, "optional": {}}},
        "UNETLoader": {"input": {"required": {"unet_name": [unets]}}},
        "CLIPLoaderGGUF": {"input": {"required": {"clip_name": [["MiniMax-H3-TextEncoder-Qwen3VL-32B-11.5G_vis.gguf"]]}}},
        "VAELoader": {
            "input": {
                "required": {
                    "vae_name": [[
                        "minimax_h3_video_vae_int8_convrot.safetensors",
                        "minimax_h3_audio_vae_fp32.safetensors",
                    ]]
                }
            }
        },
        "LoraLoaderModelOnly": {"input": {"required": {"lora_name": [loras]}}},
        "VAEDecodeTiled": {"input": {"required": {}}},
    }


def test_minimax_workflow_resolve_build_and_output_parse():
    info = _fake_object_info(with_ref2va=True, with_turbo=True)
    models = minimax_workflow.resolve_models(info, turbo=True)
    assert models["mode"] == "ref2va"
    assert models["unet"].endswith("minimax_h3_ref2va_pruned_int8_convrot.safetensors")
    assert models["clip_loader"] == "CLIPLoaderGGUF"
    assert models["turbo_lora"].endswith("minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors")

    # 本機只有 fl2va 時自動走 fl2va 模式（搭配 MiniMaxH3ImageToVideo + fl2v Turbo LoRA）
    fl_models = minimax_workflow.resolve_models(_fake_object_info(with_ref2va=False, with_fl2va=True), turbo=True)
    assert fl_models["mode"] == "fl2va"
    assert fl_models["unet"].endswith("minimax_h3_fl2va_pruned_int8_convrot.safetensors")
    assert fl_models["turbo_lora"].endswith("minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors")

    # 兩種權重都沒有時明確報錯
    with pytest.raises(ValueError, match="MiniMax H3"):
        minimax_workflow.resolve_models(_fake_object_info(with_ref2va=False, with_fl2va=False), turbo=False)

    # 缺 ref2v Turbo LoRA 時明確報錯
    with pytest.raises(ValueError, match="Turbo"):
        minimax_workflow.resolve_models(_fake_object_info(with_ref2va=True, with_turbo=False), turbo=True)

    wf = minimax_workflow.build_ref2va_workflow(
        prompt="[Shot 1] At 00:00.000, starting from <Picture 1>.",
        ref_images=["t2vn_minimax/a_ref_01_base.png", "t2vn_minimax/a_ref_02_eyes_closed.png"],
        guides=[
            {"image": "t2vn_minimax/a_ref_01_base.png", "frame_idx": 0},
            {"image": "t2vn_minimax/a_ref_02_eyes_closed.png", "frame_idx": 62},
            {"image": "t2vn_minimax/a_ref_01_base.png", "frame_idx": -1},
        ],
        width=1344,
        height=768,
        total_frames=124,
        fps=24,
        seed=42,
        steps=4,
        models=models,
        turbo=True,
    )
    # 參考圖去重：2 張不同檔只建 2 個 LoadImage
    load_nodes = [k for k, v in wf.items() if v["class_type"] == "LoadImage"]
    assert len(load_nodes) == 2
    assert wf["ref2va"]["class_type"] == "MiniMaxH3ReferenceToVideo"
    assert wf["ref2va"]["inputs"]["ref_images.ref_image_0"] == ["load_img_1", 0]
    assert wf["ref2va"]["inputs"]["ref_images.ref_image_1"] == ["load_img_2", 0]
    assert wf["guide_1"]["inputs"]["positive"] == ["ref2va", 0]
    assert wf["guide_2"]["inputs"]["positive"] == ["guide_1", 0]
    assert wf["guide_3"]["inputs"]["positive"] == ["guide_2", 0]
    assert wf["guide_3"]["inputs"]["frame_idx"] == -1
    assert wf["guider"]["inputs"]["model"] == ["lora_turbo", 0]
    assert wf["guider"]["inputs"]["conditioning"] == ["guide_3", 0]
    assert wf["save_video"]["inputs"]["format"] == "mp4"

    # fl2va 模式應走 MiniMaxH3ImageToVideo（first_frame/last_frame）+ 中途 AddGuide
    wf_fl = minimax_workflow.build_ref2va_workflow(
        prompt="Gentle breathing loop.",
        ref_images=["t2vn_minimax/a_ref_01_base.png", "t2vn_minimax/a_ref_02_eyes_closed.png"],
        guides=[
            {"image": "t2vn_minimax/a_ref_01_base.png", "frame_idx": 0},
            {"image": "t2vn_minimax/a_ref_02_eyes_closed.png", "frame_idx": 62},
            {"image": "t2vn_minimax/a_ref_01_base.png", "frame_idx": -1},
        ],
        width=1344,
        height=768,
        total_frames=124,
        fps=24,
        seed=42,
        steps=8,
        models=fl_models,
        turbo=True,
    )
    assert wf_fl["ref2va"]["class_type"] == "MiniMaxH3ImageToVideo"
    assert wf_fl["ref2va"]["inputs"]["first_frame"] == ["load_img_1", 0]
    assert wf_fl["ref2va"]["inputs"]["last_frame"] == ["load_img_1", 0]
    assert wf_fl["guide_1"]["inputs"]["frame_idx"] == 62
    assert "guide_2" not in wf_fl
    assert wf_fl["guider"]["inputs"]["conditioning"] == ["guide_1", 0]

    # output_videos 應支援 SaveVideo 的 images+animated 以及 videos/gifs，並略過靜態 PNG
    parsed = minimax_workflow.output_videos({
        "10": {"images": [{"filename": "still.png", "subfolder": "", "type": "output"}]},
        "92": {"images": [{"filename": "out_00001_.mp4", "subfolder": "video", "type": "output"}], "animated": [True]},
    })
    assert parsed == [{"node_id": "92", "filename": "out_00001_.mp4", "subfolder": "video", "type": "output"}]


class _FakeMinimaxBackend:
    def __init__(self) -> None:
        self.uploaded: list[str] = []
        self.workflows: list[dict] = []

    def object_info(self) -> dict:
        return _fake_object_info(with_ref2va=True, with_turbo=True)

    def upload(self, data: bytes, filename: str) -> str:
        assert data.startswith(b"\x89PNG")
        self.uploaded.append(filename)
        return f"t2vn_minimax/{filename}"

    def run_video(self, workflow: dict, should_stop) -> list[tuple[str, bytes]]:
        assert not should_stop()
        self.workflows.append(workflow)
        return [(".mp4", b"\x00\x00\x00\x18ftypmp42fake-minimax-video")]


def test_generate_minimax_video_and_server_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _make_config(tmp_path)
    work = cfg.works_dir / "_lab"
    item = single_scene.create(cfg, work, "mm_item", _png_bytes((640, 360), (30, 40, 50), "RGB"))
    item_id = item["id"]
    d = single_scene.folder(work, item_id)
    (d / "face_eyes.png").write_bytes(_png_bytes((640, 360), (200, 100, 50, 180), "RGBA"))

    fake = _FakeMinimaxBackend()
    res = single_scene.generate_minimax_video(
        cfg,
        work,
        item_id,
        duration_sec=5.0,
        fps=24,
        loop_back=True,
        size="auto",
        steps=4,
        turbo=True,
        seed=12345,
        backend=fake,
    )
    assert res["file"].startswith("minimax_5s_640x352_turbo_")
    assert res["file"].endswith(".mp4")
    assert res["ref_count"] == 2
    assert res["guide_count"] == 3
    assert len(fake.uploaded) == 2
    assert fake.workflows[-1]["decode_video"]["class_type"] == "VAEDecodeTiled"
    assert (d / single_scene.ANIM_PACK_DIR / "minimax_last_api.json").is_file()
    assert (d / single_scene.RENDER_DIR / res["file"]).is_file()

    # 4:3 高解析原圖 (1152x896) 應保留比例縮放為 768x576（~0.44MP），避免硬壓成 16:9 與爆顯存
    assert minimax_workflow.compute_safe_canvas(1152, 896) == (768, 576)
    cleaned = single_scene._clean_minimax_tags("1girl, no_sound, loop, blush, screencap, rating:explicit, smile")
    assert cleaned == "1girl, blush, smile"

    # 測試 /api/lab/single/{item_id}/minimax 背景任務端點
    monkeypatch.setattr(single_scene, "VendorMinimaxBackend", lambda base_url, timeout=3600: _FakeMinimaxBackend())
    app = create_app(cfg, llm_factory=lambda *a, **kw: None)
    with TestClient(app, base_url="http://127.0.0.1:7866") as client:
        r_start = client.post(
            f"/api/lab/single/{item_id}/minimax",
            json={"duration_sec": 5, "fps": 24, "loop_back": True, "size": "832x480", "steps": 4, "turbo": True, "seed": 77},
        )
        assert r_start.status_code == 200
        job_id = r_start.json()["id"]

        final = None
        for _ in range(50):
            st = client.get(f"/api/fe-jobs/{job_id}").json()
            if st.get("status") in ("done", "error", "stopped"):
                final = st
                break
            time.sleep(0.05)
        assert final is not None and final.get("status") == "done", final
        out_file = final["result"]["file"]
        assert out_file.endswith(".mp4")

        r_dl = client.get(f"/api/lab/single/{item_id}/video?name={out_file}")
        assert r_dl.status_code == 200
        assert r_dl.headers["content-type"] == "video/mp4"


def test_motion_script_and_audio_mode(tmp_path: Path):
    cfg = _make_config(tmp_path)
    work = cfg.works_dir / "_lab"
    item = single_scene.create(cfg, work, "motion_item", _png_bytes((640, 360), (40, 50, 60), "RGB"))
    item_id = item["id"]

    pack = single_scene.export_anim_pack(
        cfg,
        work,
        item_id,
        duration_sec=5.0,
        fps=24,
        loop_back=True,
        audio_mode="ambient",
        motion_preset="forward_back",
        motion_pace="fast",
        camera_intensity="intense",
        subject_action="blinks gently with a warm subtle smile",
        camera_note="the camera pushes in with small amplitude at slow speed",
        sound_note="gentle cloth rustle, quiet indoor room tone",
        voice_note="不要動喔。",
        voice_lang="Chinese",
        voice_style="in a soft gentle whisper",
        bgm_style="jazz",
        bgm_tempo="slow",
    )
    ms = pack["manifest"]["motion_script"]
    assert ms == {
        "preset": "forward_back",
        "pace": "fast",
        "camera_intensity": "intense",
        "subject_action": "blinks gently with a warm subtle smile",
        "camera_note": "the camera pushes in with small amplitude at slow speed",
        "sound_note": "gentle cloth rustle, quiet indoor room tone",
        "voice_note": "不要動喔。",
        "voice_lang": "Chinese",
        "voice_style": "in a soft gentle whisper",
        "bgm_style": "jazz",
        "bgm_tempo": "slow",
        "note": "the camera pushes in with small amplitude at slow speed",
        "audio_mode": "ambient",
    }
    p = pack["prompt"]
    assert "forward-and-back rocking motion" in p
    assert "fast, energetic, and pronounced" in p
    assert "pronounced handheld shake" in p
    assert "Subject action: blinks gently with a warm subtle smile." in p
    assert "Camera and direction: the camera pushes in with small amplitude at slow speed." in p
    assert "(S1) says in a soft gentle whisper: <d>[Chinese] 不要動喔。</d>" in p
    assert "overall_soundscape: gentle cloth rustle, quiet indoor room tone" in p
    assert "non_diegetic_music: Instrumental jazz music at slow tempo." in p


def test_suggest_next_chain_params_and_history(tmp_path: Path):
    # 前段高潮（fast + intense）→ auto 應朝平緩收束，清空台詞但保留語言與語氣，環境音與 BGM 風格繼承
    climax = {
        "preset": "forward_back",
        "pace": "fast",
        "camera_intensity": "intense",
        "subject_action": "leans forward laughing",
        "camera_note": "Push In quickly",
        "sound_note": "rain pattering on window",
        "voice_note": "快點過來！",
        "voice_lang": "Chinese",
        "voice_style": "excitedly",
        "bgm_style": "piano",
        "bgm_tempo": "fast",
        "audio_mode": "full",
    }
    sug_settle = single_scene.suggest_next_chain_params(climax, energy_arc="auto")
    assert sug_settle["was_climax"] is True
    assert sug_settle["energy_arc_applied"] == "settle"
    assert sug_settle["motion_pace"] == "medium"
    assert sug_settle["camera_intensity"] == "subtle"
    assert sug_settle["bgm_tempo"] == "medium"
    assert sug_settle["bgm_style"] == "piano"
    assert sug_settle["sound_note"] == "rain pattering on window"
    assert sug_settle["audio_mode"] == "full"
    assert sug_settle["voice_lang"] == "Chinese"
    assert sug_settle["voice_style"] == "excitedly"
    assert sug_settle["voice_note"] == ""
    assert sug_settle["previous_had_dialogue"] is True

    # 前段平緩（slow + locked）→ auto 應朝高潮推進
    calm = {
        "preset": "gentle_idle",
        "pace": "slow",
        "camera_intensity": "locked",
        "sound_note": "quiet room tone",
        "bgm_style": "jazz",
        "bgm_tempo": "slow",
        "audio_mode": "ambient",
    }
    sug_up = single_scene.suggest_next_chain_params(calm, energy_arc="auto")
    assert sug_up["was_climax"] is False
    assert sug_up["energy_arc_applied"] == "escalate"
    assert sug_up["motion_pace"] == "medium"
    assert sug_up["camera_intensity"] == "subtle"
    assert sug_up["bgm_tempo"] == "medium"
    assert sug_up["previous_had_dialogue"] is False

    # keep 模式維持原強度與速度
    sug_keep = single_scene.suggest_next_chain_params(climax, energy_arc="keep")
    assert sug_keep["energy_arc_applied"] == "keep"
    assert sug_keep["motion_pace"] == "fast"
    assert sug_keep["camera_intensity"] == "intense"
    assert sug_keep["bgm_tempo"] == "fast"

    # get_chain_suggestion 應能從 chain_history.json 讀回對應片段的 motion_script
    cfg = _make_config(tmp_path)
    work = cfg.works_dir / "_lab"
    item = single_scene.create(cfg, work, "chain_sug", _png_bytes((320, 240), (10, 20, 30), "RGB"))
    item_id = item["id"]
    d = single_scene.folder(work, item_id)
    rdir = d / single_scene.RENDER_DIR
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "minimax_5s_320x240_turbo_00001.mp4").write_bytes(b"fake")
    single_scene._record_chain_history(cfg, d, {
        "action": "generate",
        "segment_file": "minimax_5s_320x240_turbo_00001.mp4",
        "motion_script": climax,
    })
    res = single_scene.get_chain_suggestion(work, item_id, "minimax_5s_320x240_turbo_00001.mp4", energy_arc="auto")
    assert res["found"] is True
    assert res["inherited_from"] == "chain_history:minimax_5s_320x240_turbo_00001.mp4"
    assert res["suggestion"]["energy_arc_applied"] == "settle"
    assert res["suggestion"]["voice_note"] == ""
