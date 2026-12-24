"""影片取幀、尺寸對齊、串接與混音的 ffmpeg／ffprobe 工具模組。

遵循 ``t2vn/audio_ffmpeg.py`` 慣例：
- ``build_*_cmd`` 與 ``parse_video_probe`` 為純函式，不執行外部程式，方便無 ffmpeg 環境單測。
- ``probe_video``、``extract_last_frame``、``concat_videos`` 為實際執行 wrapper，支援超時與錯誤摘要。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Sequence

from .errors import T2vnError

DEFAULT_FPS = 24
DEFAULT_CRF = 18
DEFAULT_CROSSFADE_SEC = 0.3
CONCAT_MODES = ("cut", "crossfade")
EXTRACT_POSITIONS = ("last", "first")


class VideoStitchError(T2vnError):
    """影片取幀、探測或串接失敗。"""


def _num(value: float) -> str:
    """浮點數轉最短字串（0.300000 → ``0.3``，10.0 → ``10``）。"""
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return text if text not in {"", "-0"} else "0"


def _path_arg(value: Any, name: str) -> str:
    text = str(value) if value is not None else ""
    if not text.strip():
        raise ValueError(f"{name} 不可為空")
    return text


def _even(n: int) -> int:
    val = max(64, int(n))
    return val - (val % 2)


def _parse_fps(raw: Any) -> float:
    text = str(raw or "").strip()
    if not text or text == "0/0":
        return 0.0
    if "/" in text:
        parts = text.split("/", 1)
        try:
            num, den = float(parts[0]), float(parts[1])
            return round(num / den, 3) if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(text), 3)
    except ValueError:
        return 0.0


def _stderr_summary(stderr: str | bytes | None) -> str:
    if stderr is None:
        return ""
    text = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else str(stderr)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " | ".join(lines[-3:])[:400]


def find_ffmpeg() -> str:
    """偵測本機 ffmpeg 可執行檔，找不到時拋出明確錯誤。"""
    exe = shutil.which("ffmpeg")
    if not exe:
        raise VideoStitchError("找不到 ffmpeg：請安裝 ffmpeg 並加入系統 PATH（https://ffmpeg.org）")
    return exe


def find_ffprobe() -> str:
    """偵測本機 ffprobe 可執行檔，找不到時拋出明確錯誤。"""
    exe = shutil.which("ffprobe")
    if not exe:
        raise VideoStitchError("找不到 ffprobe：請安裝 ffmpeg 套件（含 ffprobe）並加入系統 PATH")
    return exe


def build_probe_cmd(src_mp4: str | Path, *, ffprobe: str = "ffprobe") -> list[str]:
    """組裝 ffprobe 探測指令（輸出 JSON）。"""
    source = _path_arg(src_mp4, "src_mp4")
    return [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        source,
    ]


def parse_video_probe(text: str) -> dict[str, Any]:
    """解析 ffprobe JSON，回傳 ``width``、``height``、``fps``、``duration_sec``、``has_audio``、``codec``。"""
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"ffprobe 輸出不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("ffprobe 輸出必須是 JSON 物件")

    streams = data.get("streams")
    if not isinstance(streams, list):
        raise ValueError("ffprobe 輸出缺少 streams")

    video_stream = next(
        (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"),
        None,
    )
    if video_stream is None:
        raise ValueError("找不到視訊串流")

    has_audio = any(isinstance(s, dict) and s.get("codec_type") == "audio" for s in streams)

    try:
        width = int(video_stream.get("width"))
        height = int(video_stream.get("height"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"視訊串流缺少寬高資訊：{exc}") from exc
    if width <= 0 or height <= 0:
        raise ValueError(f"視訊寬高不合法：{width}x{height}")

    fps = _parse_fps(video_stream.get("avg_frame_rate")) or _parse_fps(video_stream.get("r_frame_rate")) or float(DEFAULT_FPS)

    raw_dur: Any = None
    container = data.get("format")
    if isinstance(container, dict):
        raw_dur = container.get("duration")
    if raw_dur in (None, "", "N/A"):
        raw_dur = video_stream.get("duration")
    try:
        duration_sec = round(float(raw_dur), 3)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"找不到可用的影片秒數：{raw_dur!r}") from exc
    if duration_sec < 0:
        raise ValueError(f"影片秒數不合法：{duration_sec}")

    codec = video_stream.get("codec_name")
    return {
        "width": width,
        "height": height,
        "fps": fps,
        "duration_sec": duration_sec,
        "has_audio": has_audio,
        "codec": codec if isinstance(codec, str) else "",
    }


def probe_video(path: str | Path, *, ffprobe: str | None = None, timeout: int = 30) -> dict[str, Any]:
    """執行 ffprobe 探測影片資訊。"""
    src = Path(path)
    if not src.is_file():
        raise VideoStitchError(f"找不到影片檔案：{src}")
    exe = ffprobe or find_ffprobe()
    cmd = build_probe_cmd(src, ffprobe=exe)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VideoStitchError(f"ffprobe 探測逾時（>{timeout}s）：{src.name}") from exc
    except OSError as exc:
        raise VideoStitchError(f"無法執行 ffprobe：{exc}") from exc
    if proc.returncode != 0:
        detail = _stderr_summary(proc.stderr) or f"exit={proc.returncode}"
        raise VideoStitchError(f"ffprobe 探測失敗（{src.name}）：{detail}")
    try:
        return parse_video_probe(proc.stdout)
    except ValueError as exc:
        raise VideoStitchError(f"解析影片資訊失敗（{src.name}）：{exc}") from exc


def build_extract_frame_cmd(
    src_mp4: str | Path,
    out_png: str | Path,
    *,
    position: str = "last",
    seek_sec: float | None = None,
    ffmpeg: str = "ffmpeg",
) -> list[str]:
    """組裝擷取單幀為 PNG 的 ffmpeg 指令。

    - ``position="last"`` 且未指定 ``seek_sec``：使用 ``-sseof -0.1`` 快速取最後一幀。
    - 指定 ``seek_sec``：使用 ``-ss <seek_sec>``（作為 ``-sseof`` 失敗時的 fallback）。
    - ``position="first"``：擷取第一幀。
    """
    source = _path_arg(src_mp4, "src_mp4")
    target = _path_arg(out_png, "out_png")
    pos = str(position or "last").strip().lower()
    if pos not in EXTRACT_POSITIONS:
        raise ValueError(f"position 只支援 {'／'.join(EXTRACT_POSITIONS)}：{position!r}")

    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    if seek_sec is not None:
        if isinstance(seek_sec, bool) or not isinstance(seek_sec, (int, float)) or float(seek_sec) < 0:
            raise ValueError(f"seek_sec 必須是非負數字：{seek_sec!r}")
        cmd.extend(["-ss", _num(float(seek_sec))])
    elif pos == "last":
        cmd.extend(["-sseof", "-0.1"])
    cmd.extend(["-i", source, "-frames:v", "1", "-q:v", "1", target])
    return cmd


def extract_last_frame(
    src_mp4: str | Path,
    out_png: str | Path,
    *,
    ffmpeg: str | None = None,
    ffprobe: str | None = None,
    timeout: int = 60,
) -> Path:
    """從影片擷取最後一幀為 PNG；若 ``-sseof`` 失敗則自動改用 ``probe_video`` 總秒數 fallback。"""
    src = Path(src_mp4)
    dst = Path(out_png)
    if not src.is_file():
        raise VideoStitchError(f"找不到來源影片：{src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    exe = ffmpeg or find_ffmpeg()

    cmd = build_extract_frame_cmd(src, dst, position="last", ffmpeg=exe)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VideoStitchError(f"擷取尾幀逾時（>{timeout}s）：{src.name}") from exc
    except OSError as exc:
        raise VideoStitchError(f"無法執行 ffmpeg：{exc}") from exc

    if proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 0:
        return dst

    # fallback：先用 ffprobe 讀總秒數，再以 -ss (duration - 0.1) 擷取
    first_err = _stderr_summary(proc.stderr)
    info = probe_video(src, ffprobe=ffprobe, timeout=min(30, timeout))
    fallback_seek = max(0.0, float(info["duration_sec"]) - 0.1)
    cmd_fb = build_extract_frame_cmd(src, dst, position="last", seek_sec=fallback_seek, ffmpeg=exe)
    try:
        proc_fb = subprocess.run(cmd_fb, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VideoStitchError(f"擷取尾幀（fallback）逾時（>{timeout}s）：{src.name}") from exc
    except OSError as exc:
        raise VideoStitchError(f"無法執行 ffmpeg：{exc}") from exc

    if proc_fb.returncode != 0 or not dst.is_file() or dst.stat().st_size == 0:
        detail = _stderr_summary(proc_fb.stderr) or first_err or f"exit={proc_fb.returncode}"
        raise VideoStitchError(f"擷取影片尾幀失敗（{src.name}）：{detail}")
    return dst


def build_concat_cmd(
    clips: Sequence[str | Path],
    out_mp4: str | Path,
    *,
    mode: str = "cut",
    crossfade_sec: float = DEFAULT_CROSSFADE_SEC,
    target_size: tuple[int, int] | None = None,
    fps: int = DEFAULT_FPS,
    clip_durations: Sequence[float] | None = None,
    keep_audio: bool = False,
    clip_has_audio: Sequence[bool] | None = None,
    crf: int = DEFAULT_CRF,
    ffmpeg: str = "ffmpeg",
) -> list[str]:
    """組裝多段影片串接指令，統一尺寸與格率並重新編碼為相容的 H.264 MP4。

    - ``mode="cut"``：無縫硬切（無音軌時 ``concat=n=N:v=1:a=0``；有音軌時 ``concat=n=N:v=1:a=1``）。
    - ``mode="crossfade"``：段間使用 ``xfade=transition=fade``（若有音軌同步使用 ``acrossfade``），需提供對應各段秒數的 ``clip_durations``。
    - ``keep_audio=True``：保留並統一音軌為 48kHz stereo AAC；若混合靜音片段則以 ``anullsrc`` 自動補靜音（需提供 ``clip_durations``）。
    """
    clip_list = [_path_arg(c, f"clips[{i}]") for i, c in enumerate(clips or ())]
    if len(clip_list) < 2:
        raise ValueError("至少需要 2 段影片才能合併")
    target = _path_arg(out_mp4, "out_mp4")

    use_mode = str(mode or "cut").strip().lower()
    if use_mode not in CONCAT_MODES:
        raise ValueError(f"mode 只支援 {'／'.join(CONCAT_MODES)}：{mode!r}")

    if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= 120:
        raise ValueError(f"fps 必須是 1 到 120 的整數：{fps!r}")
    if isinstance(crf, bool) or not isinstance(crf, int) or not 0 <= crf <= 51:
        raise ValueError(f"crf 必須是 0 到 51 的整數：{crf!r}")

    size_pair: tuple[int, int] | None = None
    if target_size is not None:
        if not isinstance(target_size, (tuple, list)) or len(target_size) != 2:
            raise ValueError(f"target_size 必須是 (w, h)：{target_size!r}")
        tw, th = target_size
        if isinstance(tw, bool) or isinstance(th, bool) or not isinstance(tw, int) or not isinstance(th, int):
            raise ValueError(f"target_size 寬高必須是整數：{target_size!r}")
        if not (64 <= tw <= 4096 and 64 <= th <= 4096):
            raise ValueError(f"target_size 寬高需在 64 到 4096 之間：{target_size!r}")
        size_pair = (_even(tw), _even(th))

    norm_parts: list[str] = []
    for idx in range(len(clip_list)):
        if size_pair is not None:
            w, h = size_pair
            vf = (
                f"[{idx}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,"
                f"setsar=1,fps={fps},format=yuv420p,setpts=PTS-STARTPTS[v{idx}]"
            )
        else:
            vf = f"[{idx}:v]setsar=1,fps={fps},format=yuv420p,setpts=PTS-STARTPTS[v{idx}]"
        norm_parts.append(vf)

    audio_flags: list[bool] = []
    if keep_audio:
        if clip_has_audio is not None:
            if len(clip_has_audio) != len(clip_list):
                raise ValueError("clip_has_audio 長度必須與 clips 相同")
            audio_flags = [bool(x) for x in clip_has_audio]
        else:
            audio_flags = [True] * len(clip_list)
        if not any(audio_flags):
            keep_audio = False
        else:
            for idx, has_a in enumerate(audio_flags):
                if has_a:
                    norm_parts.append(
                        f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{idx}]"
                    )
                else:
                    if not clip_durations or len(clip_durations) != len(clip_list):
                        raise ValueError("混合靜音片段與有聲片段時必須提供 clip_durations")
                    dur = max(0.05, float(clip_durations[idx]))
                    norm_parts.append(
                        f"anullsrc=r=48000:cl=stereo,atrim=duration={_num(dur)},asetpts=PTS-STARTPTS[a{idx}]"
                    )

    if use_mode == "cut":
        if keep_audio:
            inputs_concat = "".join(f"[v{i}][a{i}]" for i in range(len(clip_list)))
            join_part = f"{inputs_concat}concat=n={len(clip_list)}:v=1:a=1[vout][aout]"
        else:
            inputs_concat = "".join(f"[v{i}]" for i in range(len(clip_list)))
            join_part = f"{inputs_concat}concat=n={len(clip_list)}:v=1:a=0[vout]"
        filter_complex = ";".join([*norm_parts, join_part])
    else:
        if isinstance(crossfade_sec, bool) or not isinstance(crossfade_sec, (int, float)) or float(crossfade_sec) <= 0:
            raise ValueError(f"crossfade_sec 必須大於 0：{crossfade_sec!r}")
        fade = float(crossfade_sec)
        if not clip_durations or len(clip_durations) != len(clip_list):
            raise ValueError("crossfade 模式必須提供與 clips 等長的 clip_durations")
        durs: list[float] = []
        for idx, d in enumerate(clip_durations):
            if isinstance(d, bool) or not isinstance(d, (int, float)) or float(d) <= fade:
                raise ValueError(f"第 {idx + 1} 段影片長度（{d!r}s）必須大於轉場秒數（{_num(fade)}s）")
            durs.append(float(d))

        xfade_parts: list[str] = []
        acc = durs[0]
        prev = "[v0]"
        for idx in range(1, len(clip_list)):
            offset = acc - fade
            if offset < 0:
                raise ValueError(f"第 {idx + 1} 段轉場偏移量為負：{offset}")
            out_label = "[vout]" if idx == len(clip_list) - 1 else f"[vx{idx}]"
            xfade_parts.append(
                f"{prev}[v{idx}]xfade=transition=fade:duration={_num(fade)}:offset={_num(offset)}{out_label}"
            )
            acc = offset + durs[idx]
            prev = out_label
        if keep_audio:
            prev_a = "[a0]"
            for idx in range(1, len(clip_list)):
                out_a = "[aout]" if idx == len(clip_list) - 1 else f"[ax{idx}]"
                xfade_parts.append(
                    f"{prev_a}[a{idx}]acrossfade=d={_num(fade)}:c1=tri:c2=tri{out_a}"
                )
                prev_a = out_a
        filter_complex = ";".join([*norm_parts, *xfade_parts])

    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    for clip in clip_list:
        cmd.extend(["-i", clip])
    cmd.extend([
        "-filter_complex",
        filter_complex,
        "-map",
        "[vout]",
    ])
    if keep_audio:
        cmd.extend([
            "-map",
            "[aout]",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
        ])
    else:
        cmd.append("-an")
    cmd.extend([
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        str(crf),
        "-movflags",
        "+faststart",
        target,
    ])
    return cmd


def concat_videos(
    clips: Sequence[str | Path],
    out_mp4: str | Path,
    *,
    mode: str = "cut",
    crossfade_sec: float = DEFAULT_CROSSFADE_SEC,
    target_size: tuple[int, int] | None = None,
    fps: int = DEFAULT_FPS,
    crf: int = DEFAULT_CRF,
    ffmpeg: str | None = None,
    ffprobe: str | None = None,
    timeout: int = 300,
) -> dict[str, Any]:
    """實際執行多段影片串接，自動探測尺寸／秒數並輸出單一 MP4。"""
    clip_paths = [Path(c) for c in (clips or ())]
    if len(clip_paths) < 2:
        raise VideoStitchError("至少需要 2 段影片才能合併")
    for p in clip_paths:
        if not p.is_file():
            raise VideoStitchError(f"找不到要合併的影片：{p}")

    out = Path(out_mp4)
    out.parent.mkdir(parents=True, exist_ok=True)
    exe_ffmpeg = ffmpeg or find_ffmpeg()

    use_mode = str(mode or "cut").strip().lower()
    if use_mode not in CONCAT_MODES:
        raise VideoStitchError(f"不支援的轉場模式：{mode!r}（可選：cut / crossfade）")

    probed: list[dict[str, Any]] = [probe_video(p, ffprobe=ffprobe) for p in clip_paths]

    use_size = target_size
    if use_size is None and probed:
        use_size = (_even(int(probed[0]["width"])), _even(int(probed[0]["height"])))

    clip_has_audio = [bool(info.get("has_audio")) for info in probed]
    keep_audio = any(clip_has_audio)
    all_durs = [float(info["duration_sec"]) for info in probed]

    clip_durs: list[float] | None = all_durs
    use_fade = float(crossfade_sec)
    if use_mode == "crossfade":
        min_dur = min(all_durs)
        if min_dur <= 0.1:
            raise VideoStitchError("影片長度過短，無法套用淡化轉場")
        if use_fade >= min_dur:
            use_fade = round(max(0.05, min_dur * 0.4), 3)

    try:
        cmd = build_concat_cmd(
            clip_paths,
            out,
            mode=use_mode,
            crossfade_sec=use_fade,
            target_size=use_size,
            fps=fps,
            clip_durations=clip_durs,
            keep_audio=keep_audio,
            clip_has_audio=clip_has_audio,
            crf=crf,
            ffmpeg=exe_ffmpeg,
        )
    except ValueError as exc:
        raise VideoStitchError(str(exc)) from exc

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VideoStitchError(f"影片合併逾時（>{timeout}s）") from exc
    except OSError as exc:
        raise VideoStitchError(f"無法執行 ffmpeg：{exc}") from exc

    if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        detail = _stderr_summary(proc.stderr) or f"exit={proc.returncode}"
        raise VideoStitchError(f"影片合併失敗：{detail}")

    total_dur = 0.0
    if use_mode == "crossfade" and clip_durs:
        total_dur = round(sum(clip_durs) - use_fade * (len(clip_durs) - 1), 3)
    elif probed:
        total_dur = round(sum(float(info["duration_sec"]) for info in probed), 3)

    w, h = use_size if use_size else (0, 0)
    return {
        "file": out.name,
        "path": str(out),
        "width": w,
        "height": h,
        "fps": fps,
        "mode": use_mode,
        "crossfade_sec": use_fade if use_mode == "crossfade" else 0.0,
        "clip_count": len(clip_paths),
        "duration_sec": total_dur,
        "has_audio": keep_audio,
        "size_kb": max(1, round(out.stat().st_size / 1024)),
    }


def build_mux_audio_cmd(
    video_mp4: str | Path,
    out_mp4: str | Path,
    *,
    voice_wav: str | Path | None = None,
    bgm_audio: str | Path | None = None,
    bgm_volume: float = 0.25,
    video_has_audio: bool = False,
    ffmpeg: str = "ffmpeg",
) -> list[str]:
    """組裝將配音（WAV）與／或 BGM 混音疊加到影片的 ffmpeg 指令。

    當 ``video_has_audio=True`` 且只指定 ``bgm_audio`` 時，會保留影片既有人聲軌，
    並將 BGM 循環（``-stream_loop -1``）調低音量後 ``amix`` 墊底。
    """
    video = _path_arg(video_mp4, "video_mp4")
    target = _path_arg(out_mp4, "out_mp4")
    has_voice = voice_wav is not None and str(voice_wav).strip() != ""
    has_bgm = bgm_audio is not None and str(bgm_audio).strip() != ""
    if not has_voice and not has_bgm:
        raise ValueError("voice_wav 與 bgm_audio 至少需指定一個")
    if isinstance(bgm_volume, bool) or not isinstance(bgm_volume, (int, float)) or not 0.0 < float(bgm_volume) <= 2.0:
        raise ValueError(f"bgm_volume 必須在 (0, 2.0] 之間：{bgm_volume!r}")

    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", video]
    if has_voice and not has_bgm:
        cmd.extend([
            "-i",
            _path_arg(voice_wav, "voice_wav"),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
        ])
    elif has_bgm and not has_voice:
        if video_has_audio:
            cmd.extend([
                "-stream_loop", "-1",
                "-i",
                _path_arg(bgm_audio, "bgm_audio"),
                "-filter_complex",
                f"[1:a]volume={_num(float(bgm_volume))}[bgm];"
                "[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map",
                "0:v:0",
                "-map",
                "[aout]",
            ])
        else:
            cmd.extend([
                "-stream_loop", "-1",
                "-i",
                _path_arg(bgm_audio, "bgm_audio"),
                "-filter_complex",
                f"[1:a]volume={_num(float(bgm_volume))}[aout]",
                "-map",
                "0:v:0",
                "-map",
                "[aout]",
            ])
    else:
        cmd.extend([
            "-i",
            _path_arg(voice_wav, "voice_wav"),
            "-stream_loop", "-1",
            "-i",
            _path_arg(bgm_audio, "bgm_audio"),
            "-filter_complex",
            f"[2:a]volume={_num(float(bgm_volume))}[bgm];"
            "[1:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]",
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
        ])

    cmd.extend(["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", target])
    return cmd


EXTEND_MODES = ("pingpong", "loop")


def probe_audio_duration(path: str | Path, *, ffprobe: str | None = None, timeout: int = 30) -> float:
    """用 ffprobe 讀取音訊檔（WAV/MP3/OGG/OPUS）秒數。"""
    src = Path(path)
    if not src.is_file():
        raise VideoStitchError(f"找不到音訊檔案：{src}")
    exe = ffprobe or find_ffprobe()
    cmd = [
        exe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_entries", "format=duration",
        str(src),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VideoStitchError(f"ffprobe 讀取音訊逾時（>{timeout}s）：{src.name}") from exc
    except OSError as exc:
        raise VideoStitchError(f"無法執行 ffprobe：{exc}") from exc
    if proc.returncode != 0:
        detail = _stderr_summary(proc.stderr) or f"exit={proc.returncode}"
        raise VideoStitchError(f"ffprobe 讀取音訊失敗（{src.name}）：{detail}")
    try:
        data = json.loads(proc.stdout)
        dur = float((data.get("format") or {}).get("duration"))
    except (TypeError, ValueError) as exc:
        raise VideoStitchError(f"無法解析音訊長度（{src.name}）：{exc}") from exc
    if dur <= 0:
        raise VideoStitchError(f"音訊長度不合法（{src.name}）：{dur}")
    return round(dur, 3)


def build_extend_video_cmd(
    video_mp4: str | Path,
    out_mp4: str | Path,
    target_sec: float,
    *,
    mode: str = "pingpong",
    voice_wav: str | Path | None = None,
    crf: int = DEFAULT_CRF,
    ffmpeg: str = "ffmpeg",
) -> list[str]:
    """組裝將短靜音底片以 ``pingpong``（來回無縫）或 ``loop``（循環）延展至 ``target_sec`` 的 ffmpeg 指令。

    若提供 ``voice_wav``，會於同一道指令混入音軌（AAC 192k）。
    """
    video = _path_arg(video_mp4, "video_mp4")
    target = _path_arg(out_mp4, "out_mp4")
    use_mode = str(mode or "pingpong").strip().lower()
    if use_mode not in EXTEND_MODES:
        raise ValueError(f"mode 只支援 {'／'.join(EXTEND_MODES)}：{mode!r}")
    if isinstance(target_sec, bool) or not isinstance(target_sec, (int, float)) or float(target_sec) <= 0:
        raise ValueError(f"target_sec 必須大於 0：{target_sec!r}")
    if isinstance(crf, bool) or not isinstance(crf, int) or not 0 <= crf <= 51:
        raise ValueError(f"crf 必須是 0 到 51 的整數：{crf!r}")

    dur_str = _num(float(target_sec))
    has_voice = voice_wav is not None and str(voice_wav).strip() != ""
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]

    if use_mode == "loop":
        cmd.extend(["-stream_loop", "-1", "-i", video])
        if has_voice:
            cmd.extend(["-i", _path_arg(voice_wav, "voice_wav")])
        cmd.extend(["-map", "0:v:0"])
        if has_voice:
            cmd.extend(["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")
        cmd.extend(["-t", dur_str, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf), "-movflags", "+faststart", target])
        return cmd

    # pingpong：前段正播＋後段倒播接成無縫雙倍底片，再循環裁切至 target_sec
    cmd.extend(["-i", video])
    if has_voice:
        cmd.extend(["-i", _path_arg(voice_wav, "voice_wav")])
    fc = (
        f"[0:v]split=2[f][r];"
        f"[r]reverse[rev];"
        f"[f][rev]concat=n=2:v=1:a=0,loop=-1:size=32767:start=0,"
        f"trim=duration={dur_str},setpts=PTS-STARTPTS[vout]"
    )
    cmd.extend(["-filter_complex", fc, "-map", "[vout]"])
    if has_voice:
        cmd.extend(["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.append("-an")
    cmd.extend(["-t", dur_str, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf), "-movflags", "+faststart", target])
    return cmd


def extend_video_to_audio(
    video_mp4: str | Path,
    out_mp4: str | Path,
    *,
    target_sec: float | None = None,
    mode: str = "pingpong",
    voice_wav: str | Path | None = None,
    pad_sec: float = 0.0,
    crf: int = DEFAULT_CRF,
    ffmpeg: str | None = None,
    ffprobe: str | None = None,
    timeout: int = 300,
) -> dict[str, Any]:
    """實際執行短底片延展（方案 1：省 VRAM），並可同步混入語音音軌。"""
    src = Path(video_mp4)
    if not src.is_file():
        raise VideoStitchError(f"找不到來源影片：{src}")
    out = Path(out_mp4)
    out.parent.mkdir(parents=True, exist_ok=True)
    exe_ffmpeg = ffmpeg or find_ffmpeg()

    use_voice: Path | None = None
    if voice_wav is not None and str(voice_wav).strip() != "":
        use_voice = Path(voice_wav)
        if not use_voice.is_file():
            raise VideoStitchError(f"找不到語音檔案：{use_voice}")

    if target_sec is not None:
        final_dur = max(0.5, float(target_sec))
    elif use_voice is not None:
        final_dur = round(probe_audio_duration(use_voice, ffprobe=ffprobe) + max(0.0, float(pad_sec)), 3)
    else:
        raise VideoStitchError("請提供 target_sec 或 voice_wav 才能決定延展秒數")

    try:
        cmd = build_extend_video_cmd(
            src,
            out,
            final_dur,
            mode=mode,
            voice_wav=use_voice,
            crf=crf,
            ffmpeg=exe_ffmpeg,
        )
    except ValueError as exc:
        raise VideoStitchError(str(exc)) from exc

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VideoStitchError(f"影片延展逾時（>{timeout}s）：{src.name}") from exc
    except OSError as exc:
        raise VideoStitchError(f"無法執行 ffmpeg：{exc}") from exc

    if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        detail = _stderr_summary(proc.stderr) or f"exit={proc.returncode}"
        raise VideoStitchError(f"影片延展失敗（{src.name}）：{detail}")

    return {
        "file": out.name,
        "path": str(out),
        "mode": str(mode or "pingpong").strip().lower(),
        "duration_sec": round(final_dur, 3),
        "has_audio": use_voice is not None,
        "size_kb": max(1, round(out.stat().st_size / 1024)),
    }
