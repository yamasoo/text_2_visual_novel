"""v1.6.1 影片取幀／串接工具（video_stitch）與單圖尾幀續接（single_scene）測試。"""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from starlette.testclient import TestClient

from t2vn import single_scene, video_stitch
from t2vn.config import parse_config
from t2vn.server import create_app


def _png_bytes(size=(320, 240), color=(40, 80, 120), mode="RGB") -> bytes:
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


class _FakeMinimaxBackend:
    def __init__(self, *, mode: str = "ref2va") -> None:
        self.mode = mode
        self.uploaded: list[str] = []
        self.workflows: list[dict] = []

    def object_info(self) -> dict:
        return _fake_object_info(with_ref2va=(self.mode == "ref2va"), with_fl2va=True, with_turbo=True)

    def upload(self, data: bytes, filename: str) -> str:
        assert data.startswith(b"\x89PNG")
        self.uploaded.append(filename)
        return f"t2vn_minimax/{filename}"

    def run_video(self, workflow: dict, should_stop) -> list[tuple[str, bytes]]:
        assert not should_stop()
        self.workflows.append(workflow)
        return [(".mp4", b"\x00\x00\x00\x18ftypmp42fake-chain-video")]


# ---------------------------------------------------------------------------
# 1. video_stitch 純函式測試
# ---------------------------------------------------------------------------


def test_parse_video_probe_valid_and_errors():
    raw = json.dumps({
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 768, "height": 576, "avg_frame_rate": "24/1"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "5.125000"},
    })
    info = video_stitch.parse_video_probe(raw)
    assert info == {
        "width": 768,
        "height": 576,
        "fps": 24.0,
        "duration_sec": 5.125,
        "has_audio": True,
        "codec": "h264",
    }

    # 無音軌、串流提供秒數與分數幀率
    raw_no_audio = json.dumps({
        "streams": [
            {"codec_type": "video", "codec_name": "vp9", "width": 832, "height": 480, "r_frame_rate": "24000/1001", "duration": "4.0"},
        ],
        "format": {},
    })
    info2 = video_stitch.parse_video_probe(raw_no_audio)
    assert info2["has_audio"] is False
    assert info2["fps"] == 23.976
    assert info2["duration_sec"] == 4.0

    with pytest.raises(ValueError, match="JSON"):
        video_stitch.parse_video_probe("{broken")
    with pytest.raises(ValueError, match="視訊串流"):
        video_stitch.parse_video_probe(json.dumps({"streams": [{"codec_type": "audio"}], "format": {"duration": "3"}}))


def test_build_extract_frame_cmd():
    cmd_last = video_stitch.build_extract_frame_cmd("a.mp4", "last.png")
    assert cmd_last[:6] == ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-sseof"]
    assert "-0.1" in cmd_last
    assert cmd_last[-3:] == ["-q:v", "1", "last.png"]

    cmd_seek = video_stitch.build_extract_frame_cmd("a.mp4", "last.png", seek_sec=4.85)
    assert "-ss" in cmd_seek and "4.85" in cmd_seek
    assert "-sseof" not in cmd_seek

    cmd_first = video_stitch.build_extract_frame_cmd("a.mp4", "first.png", position="first")
    assert "-sseof" not in cmd_first and "-ss" not in cmd_first

    with pytest.raises(ValueError, match="position"):
        video_stitch.build_extract_frame_cmd("a.mp4", "x.png", position="middle")
    with pytest.raises(ValueError, match="seek_sec"):
        video_stitch.build_extract_frame_cmd("a.mp4", "x.png", seek_sec=-1)


def test_build_concat_cmd_cut_and_crossfade():
    cmd_cut = video_stitch.build_concat_cmd(
        ["c1.mp4", "c2.mp4"],
        "out.mp4",
        mode="cut",
        target_size=(769, 577),  # 應自動轉偶數 768x576
        fps=24,
    )
    fc = cmd_cut[cmd_cut.index("-filter_complex") + 1]
    assert "scale=768:576:force_original_aspect_ratio=decrease,pad=768:576:(ow-iw)/2:(oh-ih)/2:black" in fc
    assert "[v0][v1]concat=n=2:v=1:a=0[vout]" in fc
    assert "-c:v" in cmd_cut and "libx264" in cmd_cut and "yuv420p" in cmd_cut

    cmd_xf = video_stitch.build_concat_cmd(
        ["c1.mp4", "c2.mp4", "c3.mp4"],
        "out_xf.mp4",
        mode="crossfade",
        crossfade_sec=0.3,
        target_size=(640, 360),
        fps=24,
        clip_durations=[5.0, 5.0, 4.0],
    )
    fc_xf = cmd_xf[cmd_xf.index("-filter_complex") + 1]
    assert "[v0][v1]xfade=transition=fade:duration=0.3:offset=4.7[vx1]" in fc_xf
    assert "[vx1][v2]xfade=transition=fade:duration=0.3:offset=9.4[vout]" in fc_xf

    with pytest.raises(ValueError, match="至少需要 2 段"):
        video_stitch.build_concat_cmd(["only_one.mp4"], "out.mp4")
    with pytest.raises(ValueError, match="mode"):
        video_stitch.build_concat_cmd(["a.mp4", "b.mp4"], "out.mp4", mode="wipe")
    with pytest.raises(ValueError, match="clip_durations"):
        video_stitch.build_concat_cmd(["a.mp4", "b.mp4"], "out.mp4", mode="crossfade")
    with pytest.raises(ValueError, match="大於轉場秒數"):
        video_stitch.build_concat_cmd(["a.mp4", "b.mp4"], "out.mp4", mode="crossfade", crossfade_sec=1.0, clip_durations=[0.5, 5.0])


def test_build_concat_cmd_keep_audio():
    cmd_cut = video_stitch.build_concat_cmd(
        ["c1.mp4", "c2.mp4"],
        "out.mp4",
        mode="cut",
        target_size=(576, 768),
        fps=24,
        keep_audio=True,
        clip_has_audio=[True, True],
        clip_durations=[5.0, 5.0],
    )
    fc = cmd_cut[cmd_cut.index("-filter_complex") + 1]
    assert "[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asetpts=PTS-STARTPTS[a0]" in fc
    assert "[v0][a0][v1][a1]concat=n=2:v=1:a=1[vout][aout]" in fc
    assert "-map" in cmd_cut and "[aout]" in cmd_cut and "aac" in cmd_cut
    assert "-an" not in cmd_cut

    # 混合靜音與有聲片段：靜音段自動補 anullsrc
    cmd_mix = video_stitch.build_concat_cmd(
        ["silent.mp4", "voiced.mp4"],
        "out_mix.mp4",
        mode="cut",
        keep_audio=True,
        clip_has_audio=[False, True],
        clip_durations=[4.0, 5.0],
    )
    fc_mix = cmd_mix[cmd_mix.index("-filter_complex") + 1]
    assert "anullsrc=r=48000:cl=stereo,atrim=duration=4,asetpts=PTS-STARTPTS[a0]" in fc_mix
    assert "[1:a]aformat=sample_rates=48000:channel_layouts=stereo,asetpts=PTS-STARTPTS[a1]" in fc_mix

    # crossfade 模式同步做 acrossfade
    cmd_xf = video_stitch.build_concat_cmd(
        ["c1.mp4", "c2.mp4"],
        "out_xf.mp4",
        mode="crossfade",
        crossfade_sec=0.3,
        clip_durations=[5.0, 5.0],
        keep_audio=True,
        clip_has_audio=[True, True],
    )
    fc_xf = cmd_xf[cmd_xf.index("-filter_complex") + 1]
    assert "[a0][a1]acrossfade=d=0.3:c1=tri:c2=tri[aout]" in fc_xf
    assert "-an" not in cmd_xf


def test_build_mux_audio_cmd():
    cmd_v = video_stitch.build_mux_audio_cmd("v.mp4", "o.mp4", voice_wav="voice.wav")
    assert "-map" in cmd_v and "1:a:0" in cmd_v and "-c:v" in cmd_v and "copy" in cmd_v

    cmd_b = video_stitch.build_mux_audio_cmd("v.mp4", "o.mp4", bgm_audio="bgm.opus", bgm_volume=0.25)
    assert "[1:a]volume=0.25[aout]" in cmd_b[cmd_b.index("-filter_complex") + 1]

    cmd_both = video_stitch.build_mux_audio_cmd("v.mp4", "o.mp4", voice_wav="voice.wav", bgm_audio="bgm.opus", bgm_volume=0.3)
    fc = cmd_both[cmd_both.index("-filter_complex") + 1]
    assert "[2:a]volume=0.3[bgm]" in fc and "amix=inputs=2" in fc

    with pytest.raises(ValueError, match="至少需指定一個"):
        video_stitch.build_mux_audio_cmd("v.mp4", "o.mp4")


# ---------------------------------------------------------------------------
# 2. extract_last_frame fallback 與 concat_videos（mock subprocess）
# ---------------------------------------------------------------------------


def test_extract_last_frame_fallback_with_mock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"fake-video")
    out_png = tmp_path / "last.png"
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if "-sseof" in cmd:
            return SimpleNamespace(returncode=1, stdout="", stderr="sseof unsupported")
        if cmd[0].endswith("ffprobe") or "ffprobe" in cmd[0]:
            payload = json.dumps({
                "streams": [{"codec_type": "video", "width": 640, "height": 360, "avg_frame_rate": "24/1"}],
                "format": {"duration": "5.0"},
            })
            return SimpleNamespace(returncode=0, stdout=payload, stderr="")
        if "-ss" in cmd:
            Path(cmd[-1]).write_bytes(_png_bytes((640, 360)))
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unexpected")

    monkeypatch.setattr(video_stitch.subprocess, "run", fake_run)
    result = video_stitch.extract_last_frame(src, out_png, ffmpeg="ffmpeg", ffprobe="ffprobe")
    assert result == out_png
    assert out_png.is_file()
    assert len(calls) == 3  # -sseof fail -> ffprobe -> -ss 4.9 fallback
    assert "4.9" in calls[2]


# ---------------------------------------------------------------------------
# 3. 本機真實 ffmpeg 冒煙測試（環境有安裝時自動跑）
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg/ffprobe not installed")
def test_real_ffmpeg_extract_and_concat_smoke(tmp_path: Path):
    c1 = tmp_path / "c1.mp4"
    c2 = tmp_path / "c2.mp4"
    for clip, color, size in ((c1, "blue", "320x240"), (c2, "red", "384x216")):
        proc = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", f"color=c={color}:s={size}:d=1.2:r=24",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip),
            ],
            capture_output=True, text=True, check=False,
        )
        assert proc.returncode == 0, proc.stderr

    info1 = video_stitch.probe_video(c1)
    assert info1["width"] == 320 and info1["height"] == 240 and info1["duration_sec"] >= 1.0

    last_png = video_stitch.extract_last_frame(c1, tmp_path / "c1_last.png")
    with Image.open(last_png) as img:
        assert img.size == (320, 240)

    # 測試不同尺寸兩段影片硬切與淡化轉場合併
    out_cut = tmp_path / "merged_cut.mp4"
    res_cut = video_stitch.concat_videos([c1, c2], out_cut, mode="cut", fps=24)
    assert res_cut["width"] == 320 and res_cut["height"] == 240
    probed_cut = video_stitch.probe_video(out_cut)
    assert probed_cut["width"] == 320 and probed_cut["height"] == 240
    assert probed_cut["duration_sec"] >= 2.0

    out_xf = tmp_path / "merged_xf.mp4"
    res_xf = video_stitch.concat_videos([c1, c2], out_xf, mode="crossfade", crossfade_sec=0.3, target_size=(320, 240), fps=24)
    assert res_xf["mode"] == "crossfade"
    probed_xf = video_stitch.probe_video(out_xf)
    assert probed_xf["width"] == 320 and probed_xf["height"] == 240
    assert 1.8 <= probed_xf["duration_sec"] <= 2.3


# ---------------------------------------------------------------------------
# 4. single_scene.chain_minimax_video / concat_renders 與 API 端點測試
# ---------------------------------------------------------------------------


def test_chain_minimax_video_and_concat_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _make_config(tmp_path)
    work = cfg.works_dir / "_lab"
    item = single_scene.create(cfg, work, "chain_item", _png_bytes((640, 360), (20, 40, 80), "RGB"))
    item_id = item["id"]
    d = single_scene.folder(work, item_id)
    rdir = d / single_scene.RENDER_DIR
    rdir.mkdir(parents=True, exist_ok=True)
    src_mp4 = rdir / "minimax_5s_640x352_turbo_00001.mp4"
    src_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42source")

    def fake_subprocess_run(cmd, **kwargs):
        if "ffprobe" in cmd[0]:
            payload = json.dumps({
                "streams": [{"codec_type": "video", "width": 640, "height": 352, "avg_frame_rate": "24/1"}],
                "format": {"duration": "5.0"},
            })
            return SimpleNamespace(returncode=0, stdout=payload, stderr="")
        out_file = Path(cmd[-1])
        out_file.parent.mkdir(parents=True, exist_ok=True)
        if out_file.suffix.lower() == ".png":
            out_file.write_bytes(_png_bytes((640, 352), (100, 120, 140), "RGB"))
        else:
            out_file.write_bytes(b"\x00\x00\x00\x18ftypmp42merged")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(video_stitch, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_stitch, "find_ffprobe", lambda: "ffprobe")
    monkeypatch.setattr(video_stitch.subprocess, "run", fake_subprocess_run)

    # 4a. ref2va 尾幀續接（預設 anchor_original=True, loop_back=False, auto_concat=True）
    fake = _FakeMinimaxBackend(mode="ref2va")
    res = single_scene.chain_minimax_video(
        cfg,
        work,
        item_id,
        src_mp4.name,
        duration_sec=5.0,
        fps=24,
        turbo=True,
        seed=54321,
        motion_preset="gentle_idle",
        subject_action="smiles softly",
        anchor_original=True,
        loop_back=False,
        auto_concat=True,
        transition="cut",
        backend=fake,
    )
    assert res["segment_file"].startswith("minimax_chain_5s_640x352_")
    assert res["merged_file"].startswith("minimax_merged_10s_640x352_")
    assert res["file"] == res["merged_file"]
    assert res["ref_count"] == 2  # 尾幀 + 原圖身分錨點
    assert res["guide_count"] == 1  # loop_back=False → 只有 frame_idx=0
    assert fake.uploaded[0].endswith("chain_start_minimax_5s_640x352_turbo_00001.png")
    assert fake.uploaded[1].endswith("source_anchor.png")
    assert "<Picture 2>" in res["prompt"]
    assert (d / single_scene.ANIM_PACK_DIR / single_scene.CHAIN_HISTORY_NAME).is_file()

    # list_renders 應標記 merged / chain / minimax 與推算秒數
    renders = single_scene.list_renders(work, item_id)
    kinds = {r["name"]: r["kind"] for r in renders}
    assert kinds[res["merged_file"]] == "merged"
    assert kinds[res["segment_file"]] == "chain"
    assert kinds[src_mp4.name] == "minimax"

    # 4b. fl2va 模式 + loop_back=True
    fake_fl = _FakeMinimaxBackend(mode="fl2va")
    res_fl = single_scene.chain_minimax_video(
        cfg,
        work,
        item_id,
        src_mp4.name,
        duration_sec=5.0,
        turbo=True,
        seed=11111,
        anchor_original=False,
        loop_back=True,
        auto_concat=False,
        backend=fake_fl,
    )
    assert res_fl["merged_file"] == ""
    assert res_fl["file"] == res_fl["segment_file"]
    assert fake_fl.workflows[-1]["ref2va"]["class_type"] == "MiniMaxH3ImageToVideo"
    assert "last_frame" in fake_fl.workflows[-1]["ref2va"]["inputs"]

    # 4c. 手動多段合併
    merged_manual = single_scene.concat_renders(
        cfg,
        work,
        item_id,
        [src_mp4.name, res["segment_file"]],
        transition="crossfade",
        crossfade_sec=0.3,
    )
    assert merged_manual["file"].startswith("minimax_merged_")
    assert merged_manual["clip_count"] == 2
    assert (rdir / merged_manual["file"]).is_file()

    # 4d. FastAPI /minimax/chain 與 /videos/concat 端點測試
    monkeypatch.setattr(single_scene, "VendorMinimaxBackend", lambda base_url, timeout=3600: _FakeMinimaxBackend())
    app = create_app(cfg, llm_factory=lambda *a, **kw: None)
    with TestClient(app, base_url="http://127.0.0.1:7866") as client:
        r_chain = client.post(
            f"/api/lab/single/{item_id}/minimax/chain",
            json={
                "source_video": src_mp4.name,
                "duration_sec": 5,
                "turbo": True,
                "anchor_original": True,
                "loop_back": False,
                "auto_concat": True,
                "transition": "cut",
            },
        )
        assert r_chain.status_code == 200
        job_id = r_chain.json()["id"]
        final = None
        for _ in range(50):
            st = client.get(f"/api/fe-jobs/{job_id}").json()
            if st.get("status") in ("done", "error", "stopped"):
                final = st
                break
            time.sleep(0.05)
        assert final is not None and final.get("status") == "done", final
        assert final["result"]["merged_file"].startswith("minimax_merged_")

        r_concat = client.post(
            f"/api/lab/single/{item_id}/videos/concat",
            json={
                "files": [src_mp4.name, res["segment_file"]],
                "transition": "crossfade",
                "crossfade_sec": 0.3,
            },
        )
        assert r_concat.status_code == 200
        c_job = r_concat.json()["id"]
        c_final = None
        for _ in range(50):
            st = client.get(f"/api/fe-jobs/{c_job}").json()
            if st.get("status") in ("done", "error", "stopped"):
                c_final = st
                break
            time.sleep(0.05)
        assert c_final is not None and c_final.get("status") == "done", c_final
        assert c_final["result"]["file"].endswith(".mp4")
