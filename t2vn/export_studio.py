"""「輸出」頁後端：標題素材、匯出到 Ren'Py 專案、自動驗收、報告檢視。

設定存在 ``works/<book>/build/export_settings.json``（Ren'Py SDK 路徑、專案資料夾、字型檔）；
驗收報告放 ``works/<book>/build/reports/verify_<時間>/``。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import art_gen, asset_manifest, export_renpy, fontsubset, package_renpy, renpy_preflight, verify_renpy
from .errors import T2vnError

SETTINGS_FILE = "export_settings.json"
REPORTS_DIR = "reports"
DIST_DIR = "dist"
REPORT_KEEP = 10
AUDIO_EXTS = (".opus", ".ogg", ".mp3", ".wav", ".flac")
FONT_EXTS = (".ttf", ".otf")
VENDOR_FONT_PARTS = ("vendor", "fonts")


class ExportStudioError(T2vnError):
    """輸出頁操作失敗（訊息直接給使用者看）。"""


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def build_dir(work: Path) -> Path:
    return Path(work) / "build"


def default_project(work: Path, book_id: str) -> Path:
    """沒另外指定時的 Ren'Py 專案資料夾（裡面要有 Ren'Py Launcher 建好的 ``game/``）。"""
    return build_dir(work) / "renpy" / "game" / book_id


def load_settings(work: Path, book_id: str) -> dict[str, str]:
    data = _read_json(build_dir(work) / SETTINGS_FILE, {})
    data = data if isinstance(data, dict) else {}
    return {"sdk": str(data.get("sdk") or ""), "project": str(data.get("project") or default_project(work, book_id)),
            "font": str(data.get("font") or "")}


def _font_error(value: str) -> ExportStudioError:
    return ExportStudioError(f"字型檔不存在或不是 .ttf／.otf：{value}（請到輸出頁重新選字型）")


def _resolve_font_value(config: Any, raw: str) -> Path:
    """把使用者填的字型（完整路徑或 vendor/fonts 檔名）解析成存在的字型檔。"""
    path = Path(raw)
    if not path.is_file() and path.suffix.lower() in FONT_EXTS:
        candidate = Path(config.project_root).joinpath(*VENDOR_FONT_PARTS, path.name)
        if candidate.is_file():
            path = candidate
    if path.suffix.lower() not in FONT_EXTS or not path.is_file():
        raise _font_error(raw)
    return path


def font_candidates(root: Path | str) -> list[dict[str, str]]:
    """``<project_root>/vendor/fonts`` 裡可用的字型（依檔名排序）；沒有資料夾回空清單。"""
    folder = Path(root).joinpath(*VENDOR_FONT_PARTS)
    if not folder.is_dir():
        return []
    return [{"name": path.name, "path": str(path)} for path in sorted(folder.iterdir(), key=lambda p: p.name.lower())
            if path.is_file() and path.suffix.lower() in FONT_EXTS]


def _infer_project_root(work: Path) -> Path:
    """沒有 config 時（overview）由 ``<project_root>/works/<book>`` 反推專案根目錄。"""
    work = Path(work)
    return work.parents[1] if len(work.parents) > 1 else work.parent


def save_settings(config: Any, work: Path, book_id: str, sdk: str, project: str, font: str | None = None) -> dict[str, str]:
    """存設定；``font=None`` 保留舊字型值，空字串代表清除（匯出時改用預設候選）。"""
    sdk, project = str(sdk or "").strip(), str(project or "").strip()
    if font is None:
        font_value = load_settings(work, book_id)["font"]
    else:
        raw = str(font).strip()
        font_value = str(_resolve_font_value(config, raw).resolve()) if raw else ""
    path = build_dir(work) / SETTINGS_FILE
    config.assert_writable(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"sdk": sdk, "project": project, "font": font_value}, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return load_settings(work, book_id)


# ------------------------------------------------------------------ 標題素材


def title_prompt(work: Path) -> dict[str, str]:
    entry = ((art_gen.load_art(Path(work)).get("locations") or {}).get(asset_manifest.TITLE_LOCATION_ID)) or {}
    return {"tags": str(entry.get("tags") or ""), "description": str(entry.get("description") or "")}


def save_title_prompt(config: Any, work: Path, tags: str, description: str) -> dict[str, str]:
    """標題圖的提示詞存成 ``art.locations.title_screen``（出圖時當成一個地點）。"""
    art = art_gen.load_art(Path(work))
    locations = art.setdefault("locations", {})
    entry = locations.get(asset_manifest.TITLE_LOCATION_ID)
    entry = entry if isinstance(entry, dict) else {}
    entry.update({"tags": str(tags or "").strip(), "description": str(description or "").strip(), "confirmed": True})
    locations[asset_manifest.TITLE_LOCATION_ID] = entry
    art_gen.save_art(config, Path(work), art)
    return title_prompt(work)


def _title_asset(work: Path, asset_id: str, folder: str, exts: tuple[str, ...]) -> dict[str, Any]:
    manifest = art_gen.load_manifest(Path(work)) or {}
    item = next((a for a in manifest.get("assets", []) if a.get("asset_id") == asset_id), None)
    present = any((Path(work) / "assets" / folder / f"{asset_id}{ext}").is_file() for ext in exts)
    return {"asset_id": asset_id, "in_manifest": item is not None, "status": (item or {}).get("status", ""), "present": present}


def title_state(work: Path) -> dict[str, Any]:
    return {"bg": _title_asset(work, asset_manifest.TITLE_BG_ID, "bg", (".png",)),
            "bgm": _title_asset(work, asset_manifest.TITLE_BGM_ID, "bgm", AUDIO_EXTS),
            "prompt": title_prompt(work)}


# ------------------------------------------------------------------ 匯出


def project_ready(project: Path | str) -> bool:
    return (Path(project) / "game").is_dir()


def _resolve_export_font(config: Any, settings: dict[str, str]) -> Path:
    """設定有字型就用它；否則用 ``vendor/fonts`` 的第一個候選；都沒有就給友善錯誤。"""
    given = str(settings.get("font") or "").strip()
    if given:
        try:
            path = _resolve_font_value(config, given)
        except ExportStudioError as exc:
            raise ExportStudioError(f"找不到設定的字型檔：{given}（請到輸出頁重新選字型）") from exc
        return path
    candidates = font_candidates(config.project_root)
    if candidates:
        return Path(candidates[0]["path"])
    raise ExportStudioError("找不到可用的中文字型：請到輸出頁選字型，或把 OFL 繁中字型（.ttf/.otf）放進 vendor/fonts")


def _font_warnings(work: Path, numbers: list[int], font_path: Path) -> list[str]:
    """用 fontsubset 現成的字集收集＋cmap 比對，回報字型缺哪些書中用到的字。"""
    try:
        docs = []
        for number in numbers:
            for folder in ("scenes", "gold"):
                path = Path(work) / folder / f"ch{number:03d}.json"
                if path.is_file():
                    docs.append(json.loads(path.read_text(encoding="utf-8")))
                    break
        cast_path = Path(work) / "cast.json"
        cast_doc = json.loads(cast_path.read_text(encoding="utf-8")) if cast_path.is_file() else {}
        missing = fontsubset.missing_chars(font_path, fontsubset.collect_chars(docs, cast_doc))
    except Exception as exc:  # 缺字檢查只是提醒，讀不了字型不該讓匯出失敗
        return [f"無法檢查字型缺字：{exc}"]
    if not missing:
        return []
    shown = missing[:30] + ("…" if len(missing) > 30 else "")
    return [f"字型 {Path(font_path).name} 缺少 {len(missing)} 個會用到的字：{shown}（這些字可能顯示成方塊）"]


def run_export(config: Any, work: Path, book_id: str, numbers: list[int], *, placeholders: bool = False, clean: bool = False) -> dict[str, Any]:
    """匯出選定章節到 Ren'Py 專案；回傳摘要（檔案數、警告、前置檢查結果）。"""
    if not numbers:
        raise ExportStudioError("請至少選一章")
    settings = load_settings(work, book_id)
    project = Path(settings["project"])
    if not project_ready(project):
        raise ExportStudioError(f"找不到 Ren'Py 專案：{project}（裡面要有 game 資料夾；請先用 Ren'Py Launcher 建立專案，或到「輸出」頁改專案路徑）")
    font_path = _resolve_export_font(config, settings)
    chapters = sorted(set(numbers))
    result = export_renpy.export_book(config, book_id, chapters, project, font=font_path, clean=clean, placeholders=placeholders)
    preflight = renpy_preflight.check_project(project, require_font=True)
    warnings = list(result.warnings) + _font_warnings(work, chapters, font_path)
    errors = [i for i in preflight if i.get("level") == "error"]
    return {"project": str(project), "font": str(font_path), "files": len(result.files), "chapters": chapters, "warnings": warnings,
            "preflight_errors": len(errors), "preflight_warnings": len(preflight) - len(errors),
            "issues": [f"{i.get('file')}:{i.get('line')} {i.get('message')}" for i in preflight[:20]],
            "placeholders": ({k: len(v) for k, v in result.placeholders.items()} if result.placeholders else None)}


# ------------------------------------------------------------------ 驗收


def run_verify(config: Any, work: Path, book_id: str) -> dict[str, Any]:
    """對已匯出的專案跑 lint＋自動測試；報告放 ``build/reports/verify_<時間>/``。"""
    settings = load_settings(work, book_id)
    if not settings["sdk"]:
        raise ExportStudioError("請先填 Ren'Py SDK 路徑（例如 C:\\...\\renpy-8.5.3-sdk）")
    project = Path(settings["project"])
    if not project_ready(project):
        raise ExportStudioError(f"找不到 Ren'Py 專案：{project}；請先匯出")
    out = build_dir(work) / REPORTS_DIR / ("verify_" + time.strftime("%Y%m%d_%H%M%S"))
    try:
        summary = verify_renpy.verify(config, Path(settings["sdk"]), project, out)
    except verify_renpy.VerifyError as exc:
        raise ExportStudioError(str(exc)) from exc
    summary["report"] = out.name
    _prune_reports(work)
    return summary


def _prune_reports(work: Path) -> None:
    import shutil

    root = build_dir(work) / REPORTS_DIR
    for old in sorted(p for p in root.glob("verify_*") if p.is_dir())[:-REPORT_KEEP]:
        shutil.rmtree(old, ignore_errors=True)


def list_reports(work: Path) -> list[dict[str, Any]]:
    root = build_dir(work) / REPORTS_DIR
    rows = []
    for path in sorted((p for p in root.glob("verify_*") if p.is_dir()), reverse=True):
        shots = sorted(p.name for p in (path / "screens").glob("*.png")) if (path / "screens").is_dir() else []
        rows.append({"name": path.name, "has_report": (path / "report.md").is_file(), "screens": shots})
    return rows


def _safe_report_dir(work: Path, name: str) -> Path:
    if not name.startswith("verify_") or "/" in name or "\\" in name or ".." in name:
        raise ExportStudioError("報告名稱不合法")
    path = build_dir(work) / REPORTS_DIR / name
    if not path.is_dir():
        raise ExportStudioError("找不到這份報告")
    return path


def read_report(work: Path, name: str) -> str:
    path = _safe_report_dir(work, name) / "report.md"
    if not path.is_file():
        raise ExportStudioError("這份報告沒有 report.md（可能跑到一半被中斷）")
    return path.read_text(encoding="utf-8")


def report_shot(work: Path, name: str, shot: str) -> Path:
    if "/" in shot or "\\" in shot or not shot.endswith(".png"):
        raise ExportStudioError("截圖名稱不合法")
    path = _safe_report_dir(work, name) / "screens" / shot
    if not path.is_file():
        raise ExportStudioError("找不到這張截圖")
    return path


# ------------------------------------------------------------------ 打包


def dist_dir(work: Path) -> Path:
    """Windows 版成品資料夾：``works/<書>/build/dist``。"""
    return build_dir(work) / DIST_DIR


def run_package(config: Any, work: Path, book_id: str) -> dict[str, Any]:
    """用 Ren'Py ``distribute`` 打包 Windows 版；成品放 :func:`dist_dir`。"""
    settings = load_settings(work, book_id)
    if not settings["sdk"]:
        raise ExportStudioError("請先填 Ren'Py SDK 路徑（例如 C:\\...\\renpy-8.5.3-sdk）")
    project = Path(settings["project"])
    if not project_ready(project):
        raise ExportStudioError(f"找不到 Ren'Py 專案：{project}；請先匯出")
    try:
        return package_renpy.package(config, Path(settings["sdk"]), project, dist_dir(work))
    except package_renpy.PackageError as exc:
        raise ExportStudioError(str(exc)) from exc


# ------------------------------------------------------------------ 總覽


def overview(work: Path, book_id: str, chapter_rows: list[dict[str, Any]], config: Any = None) -> dict[str, Any]:
    """輸出頁要的資料：章節（可選哪些）、標題素材、設定、字型候選、報告清單。"""
    settings = load_settings(work, book_id)
    chapters = [{"chapter_no": r["chapter_no"], "chapter_id": r["chapter_id"], "title": r["title"],
                 "scenes_state": r["scenes_state"], "scene_count": r["scene_count"], "exportable": r["scene_count"] > 0}
                for r in chapter_rows]
    root = Path(config.project_root) if config is not None else _infer_project_root(work)
    return {"chapters": chapters, "title": title_state(work), "settings": settings,
            "font_candidates": font_candidates(root),
            "project_ready": project_ready(settings["project"]), "reports": list_reports(work),
            "dist": {"dir": str(dist_dir(work)), "artifacts": package_renpy.list_artifacts(dist_dir(work))}}
