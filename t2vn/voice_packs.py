"""設定頁「模型／語音下載」後端管理模組。

使用 Python 標準函式庫 `urllib.request`，不額外引入套件；每個檔案先寫入
`.tmp` 再原子性 rename，避免中斷留下損壞的半截檔案。下載完成後一律回傳
實際存放資料夾與檔案完整路徑，供前端明確提示使用者。
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) text_2_visual_novel"
_ALLOWED_EXTS = (".mp3", ".wav", ".flac", ".ogg", ".m4a")
_JSON_LD_RE = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.S | re.I,
)
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")

VOICE_PACK_SLOTS: list[dict[str, Any]] = [
    {"id": "ws_zh", "title": "繁體中文範例語音（前綴 ws_）", "prefix": "ws_", "expected_count": 18},
    {"id": "ws_en", "title": "英文範例語音（前綴 ws_en_）", "prefix": "ws_en_", "expected_count": 18},
    {"id": "ws_ja", "title": "日文範例語音（前綴 ws_ja_）", "prefix": "ws_ja_", "expected_count": 18},
]

_COSY_REQUIRED_FILES = ("llm.pt", "speech_tokenizer_v3.onnx")


def voice_refs_dir(works_dir: Path) -> Path:
    return Path(works_dir).resolve() / "_lab" / "short" / "voice_refs"


def _installed_files(dest: Path, prefix: str) -> list[str]:
    if not dest.is_dir():
        return []
    out: list[str] = []
    for p in sorted(dest.iterdir()):
        if not p.is_file() or p.stat().st_size <= 0:
            continue
        low = p.name.lower()
        if prefix == "ws_":
            if low.startswith("ws_") and not low.startswith("ws_en_") and not low.startswith("ws_ja_"):
                out.append(p.name)
        elif low.startswith(prefix):
            out.append(p.name)
    return out


def _check_url(url: str) -> str:
    clean = str(url or "").strip()
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("請輸入有效的 http:// 或 https:// 網址")
    return clean


def _sanitize_filename(name: str, fallback: str = "voice_ref.mp3") -> str:
    base = Path(str(name or "").strip()).name
    if not base:
        base = fallback
    stem = _SAFE_NAME_RE.sub("_", Path(base).stem).strip("._-") or "voice_ref"
    ext = Path(base).suffix.lower()
    if ext not in _ALLOWED_EXTS:
        ext = ".mp3"
    return f"{stem}{ext}"


def _extract_audio_objects(html: str, prefix: str) -> list[tuple[str, str]]:
    """從頁面 JSON-LD 解析所有 AudioObject 的 (檔名, 下載 URL)。"""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    clean_prefix = _SAFE_NAME_RE.sub("_", str(prefix or "").strip().lower())
    for block in _JSON_LD_RE.findall(html):
        try:
            data = json.loads(block)
        except (ValueError, TypeError):
            continue

        def walk(obj: Any) -> None:
            if isinstance(obj, dict):
                if obj.get("@type") == "AudioObject" and obj.get("contentUrl"):
                    raw_name = str(obj.get("name") or "").split("(")[0].strip().lower()
                    slug = _SLUG_RE.sub("_", raw_name).strip("_")
                    url = str(obj.get("contentUrl") or "").strip()
                    if slug and url.startswith(("http://", "https://")):
                        fname = f"{clean_prefix}{slug}.mp3"
                        if fname not in seen:
                            seen.add(fname)
                            found.append((fname, url))
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for item in obj:
                    walk(item)

        walk(data)
    return found


_COSY_OPTIONAL_SKIPPED = ("llm.rl.pt", "speech_tokenizer_v3.batch.onnx")


def _file_present(path: Path) -> bool:
    try:
        return (path.is_file() and path.stat().st_size > 0) or (path.is_symlink() and path.exists())
    except OSError:
        return False


def _detect_cosyvoice_model() -> dict[str, Any]:
    """偵測本機 ComfyUI 的 CosyVoice 3 模型資料夾狀態（相容 HF Hub snapshots 快取結構）。"""
    import os

    sub = Path("models") / "cosyvoice" / "Fun-CosyVoice3-0.5B"
    candidates: list[Path] = []
    env_dir = str(os.environ.get("COMFYUI_DIR") or "").strip()
    if env_dir:
        candidates.append(Path(env_dir) / sub)
    for drive in ("I", "C", "D", "E"):
        candidates.append(Path(f"{drive}:/") / "ComfyUI" / sub)
    for cand in candidates:
        if not cand.is_dir():
            continue
        scan_dirs: list[Path] = [cand]
        for snap_parent in cand.glob("models--*/snapshots/*"):
            if snap_parent.is_dir():
                scan_dirs.append(snap_parent)
        best_dir = cand
        present: list[str] = []
        for sdir in scan_dirs:
            found = [f for f in _COSY_REQUIRED_FILES if _file_present(sdir / f)]
            if len(found) > len(present):
                present = found
                best_dir = sdir
        missing = [f for f in _COSY_REQUIRED_FILES if f not in present]
        return {
            "found": True,
            "model_dir": str(cand),
            "resolved_dir": str(best_dir),
            "required_files": list(_COSY_REQUIRED_FILES),
            "optional_skipped": list(_COSY_OPTIONAL_SKIPPED),
            "present_files": present,
            "missing_files": missing,
            "ready": not missing,
        }
    return {
        "found": False,
        "model_dir": "",
        "resolved_dir": "",
        "required_files": list(_COSY_REQUIRED_FILES),
        "optional_skipped": list(_COSY_OPTIONAL_SKIPPED),
        "present_files": [],
        "missing_files": list(_COSY_REQUIRED_FILES),
        "ready": False,
    }


def status(works_dir: Path) -> dict[str, Any]:
    """回傳共用參考音庫路徑、語音群組統計與 CosyVoice 3 模型資料夾狀態。"""
    dest = voice_refs_dir(works_dir)
    slots: list[dict[str, Any]] = []
    grouped_count = 0
    for s in VOICE_PACK_SLOTS:
        installed_names = _installed_files(dest, s["prefix"])
        grouped_count += len(installed_names)
        slots.append({
            "id": s["id"],
            "title": s["title"],
            "prefix": s["prefix"],
            "installed": len(installed_names),
            "expected": s["expected_count"],
        })
    total_files = sum(1 for x in dest.iterdir() if x.is_file() and x.stat().st_size > 0) if dest.is_dir() else 0
    return {
        "voice_refs_dir": str(dest),
        "voice_refs_total": total_files,
        "custom_count": max(0, total_files - grouped_count),
        "slots": slots,
        "cosyvoice3": _detect_cosyvoice_model(),
    }


def _atomic_download(url: str, out: Path, timeout: float = 30.0) -> int:
    tmp = out.parent / f".{out.name}.tmp"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        if not data:
            raise IOError("回傳內容為空")
        tmp.write_bytes(data)
        tmp.replace(out)
        return len(data)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def download_direct(url: str, works_dir: Path, filename: str = "", overwrite: bool = False, timeout: float = 30.0) -> dict[str, Any]:
    """下載單一音檔 URL 至共用參考音庫，回傳實際儲存路徑。"""
    clean_url = _check_url(url)
    url_name = Path(urllib.parse.urlparse(clean_url).path).name
    fname = _sanitize_filename(filename or url_name, "voice_ref.mp3")
    dest = voice_refs_dir(works_dir)
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / fname

    if not overwrite and out.is_file() and out.stat().st_size > 0:
        return {
            "target_dir": str(dest),
            "saved_path": str(out),
            "file": fname,
            "skipped": True,
            "size_kb": round(out.stat().st_size / 1024, 1),
        }

    size_bytes = _atomic_download(clean_url, out, timeout=timeout)
    return {
        "target_dir": str(dest),
        "saved_path": str(out),
        "file": fname,
        "skipped": False,
        "size_kb": round(size_bytes / 1024, 1),
    }


def download_from_gallery_url(
    gallery_url: str,
    works_dir: Path,
    prefix: str = "ws_",
    overwrite: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """從使用者指定的公開網頁 URL 解析 JSON-LD AudioObject 並批次下載到共用音庫。"""
    clean_url = _check_url(gallery_url)
    req = urllib.request.Request(clean_url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", errors="replace")

    entries = _extract_audio_objects(html, prefix)
    if not entries:
        raise RuntimeError(f"無法從該網頁解析到 AudioObject 音檔清單：{clean_url}")

    dest = voice_refs_dir(works_dir)
    dest.mkdir(parents=True, exist_ok=True)

    downloaded: list[str] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []

    for fname, url in entries:
        out = dest / fname
        if not overwrite and out.is_file() and out.stat().st_size > 0:
            skipped.append(fname)
            continue
        try:
            _atomic_download(url, out, timeout=timeout)
            downloaded.append(fname)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            failed.append({"file": fname, "error": str(exc)})

    return {
        "target_dir": str(dest),
        "source_url": clean_url,
        "prefix": prefix,
        "downloaded_count": len(downloaded),
        "skipped_count": len(skipped),
        "failed_count": len(failed),
        "downloaded": downloaded,
        "skipped": skipped,
        "failed": failed,
        "total": len(entries),
    }
