"""校對／編輯介面的本機網頁服務。

``python -m t2vn.server`` 會在 127.0.0.1 開服務並打開瀏覽器。只收本機連線（檢查 Host 與 Origin），
所有寫入都經 ``Config.assert_writable``；金鑰不經過網頁（用 ``python -m t2vn.llm set-key``）。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import threading
import zipfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .annotate import annotate_chapter_to_disk
from .config import Config, load_config
from .errors import T2vnError
from .extract import extract_book
from . import art_cards, art_cards_studio, art_gen, avg_lab, avg_export, single_scene, short_lab, runtime_probe, cutin_lib, lab_styles, part_detect, art_studio, audio_gen, bible, candidate_files, export_studio, history, jobrecords, overview, self_update, style_edit, visual_lab, scene_lab
from . import sherpa_tts, voice_gen, voice_lines
from . import comic
from .chunked import chunk_chars_for
from .llm import LlmError, LlmFn, key_status, make_executor
from .settings import apply_settings, check_connection, read_settings, store_key
from .studio import Studio, StudioError

REPO_ROOT = Path(__file__).resolve().parents[1]
# fekit 的 Python 輔助是 vendor/fekit/py 裡的複製品；要在 import fekit 之前加進 sys.path。
sys.path.insert(0, str(REPO_ROOT / "vendor" / "fekit" / "py"))

from fekit import JobRunner, install, save_upload  # noqa: E402

from .jobs_bridge import FE_JOBS_BASE, Jobs  # noqa: E402

UI_DIR = REPO_ROOT / "ui"
FEKIT_DIR = REPO_ROOT / "vendor" / "fekit"
TEMPLATES = REPO_ROOT / "templates"

ALLOWED_EXTS = {".txt", ".md", ".markdown", ".text", ".docx", ".epub"}
JOB_KINDS = ("annotate", "extract")
ART_JOB_KIND = "art"
JOB_RECORDS_KEEP = 50
STYLE_REL = Path(bible.STYLE_FILE)
STYLES_MAX_BYTES = 20 * 1024 * 1024  # 畫風表是幾十列的 xlsx；20 MB 已經很寬鬆，再大就是送錯檔
RENDER_MAX_CANDIDATES = 12  # 補圖時每格最多幾張候選（第四段）；一章 45 格，再高就是手滑


def _checked_comfy_url(config: Any, url: Any) -> str:
    """ComfyUI 位址只接受 loopback，或與目前設定的位址相同（避免伺服器被當成任意位址的代理）。"""
    url = str(url or "").strip().rstrip("/")
    if not url:
        return url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"ComfyUI 位址必須是 http:// 或 https://：{url}")
    if (parts.hostname or "").lower() in ("127.0.0.1", "localhost", "::1"):
        return url
    configured = urlsplit(str(getattr(config, "comfyui_base_url", "") or "").strip())
    if configured.netloc and parts.netloc.lower() == configured.netloc.lower():
        return url
    raise ValueError("ComfyUI 位址只接受本機位址（127.0.0.1／localhost），或與設定頁已儲存的位址相同")


def _path_key(value: Any) -> str:
    """路徑比對用：絕對路徑＋Windows 不分大小寫。"""
    text = str(value or "").strip()
    return os.path.normcase(os.path.abspath(text)) if text else ""


def tts_executor(doc: dict[str, Any] | None) -> str:
    """TTS 任務面板顯示的執行者：sherpa-onnx 不經過 ComfyUI。"""
    return "sherpa-onnx" if (doc or {}).get("engine") == "sherpa-onnx" else "ComfyUI"


def render_subset(body: dict[str, Any]) -> tuple[int | None, str | None, int | None]:
    """出圖子集（第四段）：page ≥ 1、panel 是格 id、candidates 1–RENDER_MAX_CANDIDATES。
    空白字串等於沒指定，不傳就整章。"""
    page: int | None = None
    raw = body.get("page")
    if raw not in (None, ""):
        try:
            page = int(raw)
        except (TypeError, ValueError):
            raise StudioError("page 必須是正整數") from None
        if page < 1:
            raise StudioError("page 必須是正整數")
    panel = str(body.get("panel") or "").strip() or None
    candidates: int | None = None
    raw = body.get("candidates")
    if raw not in (None, ""):
        try:
            candidates = int(raw)
        except (TypeError, ValueError):
            raise StudioError("candidates 必須是 1 到 %d 的整數" % RENDER_MAX_CANDIDATES) from None
        if not 1 <= candidates <= RENDER_MAX_CANDIDATES:
            raise StudioError("candidates 必須是 1 到 %d 的整數" % RENDER_MAX_CANDIDATES)
    return page, panel, candidates


class Context:
    """可以在執行中替換的設定與邏輯（儲存「設定」頁之後重建）。"""

    def __init__(self, config: Config, config_path: Path | None):
        self.config_path = config_path
        self.set_config(config)

    def set_config(self, config: Config) -> None:
        self.config = config
        self.studio = Studio(config)


def create_app(config: Config, llm_factory: Callable[[], LlmFn] | None = None, config_path: Path | None = None,
               port: int | None = None, comfy_factory: Callable[[], Any] | None = None,
               audio_backend_factory: Callable[[], Any] | None = None, audio_runner: Callable[[list[str]], tuple[int, str]] | None = None,
               tts_backend_factory: Callable[[], Any] | None = None, tts_runner: Callable[[list[str]], tuple[int, str]] | None = None,
               wildcard_dir: Path | None = None, token: str | None = None):
    ctx = Context(config, config_path)
    wild_dir = Path(wildcard_dir) if wildcard_dir is not None else REPO_ROOT / "vendor" / "wildcards"
    app = FastAPI(title="text_2_visual_novel studio")

    runner = JobRunner()                       # 同時 1 個任務；滿了回 409（舊的是同書 400）
    jobs = Jobs(runner)
    # 本機保護（Host、Origin、X-FE-Token）、錯誤格式、/api/fe-jobs 與 /api/fs/list 端點。
    fe = install(
        app, app_name="t2vn", jobs=runner, jobs_base=FE_JOBS_BASE,
        fs=True,
        token=token or os.environ.get("T2VN_FE_TOKEN") or None,
    )

    def get_llm(executor: str | None = None, stage: str | None = None) -> LlmFn:
        if llm_factory is not None:
            return llm_factory()
        return make_executor(ctx.config, executor or None, stage=stage)

    def save_record(work: Path, config_now: Config) -> Callable[[Any], None]:
        """任務結束時的存檔回呼：寫一份 work/_jobs/<id>.json 並修剪舊的。"""
        def on_finish(job: Any) -> None:
            config_now.assert_writable(work / jobrecords.JOBS_DIR_NAME / f"{job.id}.json")
            jobrecords.save_record(work, jobs.record(job))
            jobrecords.prune_records(work, JOB_RECORDS_KEEP)
        return on_finish

    @app.middleware("http")
    async def no_cache_ui(request: Request, call_next):
        """前端檔每次都向伺服器確認有沒有更新，避免改版後瀏覽器還在用舊的 JS。"""
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith(("/ui/", "/fekit/")):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(ValueError)
    async def handle_value_error(request: Request, exc: ValueError):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(art_cards.ArtCardsError)
    async def handle_cards_error(request: Request, exc: art_cards.ArtCardsError):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(T2vnError)
    async def handle_error(request: Request, exc: T2vnError):
        return JSONResponse({"error": str(exc)}, status_code=400)

    # ---- 狀態與設定
    @app.get("/api/health")
    def health():
        root = ctx.config.project_root
        return {
            "status": "ok",
            "version": self_update.VERSION,
            "commit": self_update.current_commit(root),
            "branch": self_update.current_branch(root),
        }

    @app.get("/api/system/check-update")
    def system_check_update(channel: str = "", force: int = 0):
        upd = ctx.config.updates or {}
        ch = self_update.normalize_channel(channel or upd.get("channel") or "stable")
        return self_update.check_update(
            ctx.config.project_root,
            channel=ch,
            force=bool(force),
            repo=str(upd.get("repo") or ""),
        )

    @app.get("/api/system/update-log")
    def system_update_log():
        return {"log": self_update.read_update_log_tail(ctx.config.project_root)}

    @app.post("/api/system/update")
    async def system_start_update(request: Request):
        srv = getattr(app.state, "uvicorn_server", None)
        if srv is None:
            return JSONResponse(
                {"error": "這個執行方式無法自動更新，請改用 start_studio.bat 啟動，或手動執行 git pull。"},
                status_code=400,
            )
        with jobs.lock:
            active = [m for m in jobs.meta.values() if m.get("ended") is None]
        if active:
            return JSONResponse(
                {"error": f"還有 {len(active)} 個任務正在執行，請等任務完成或先停止再更新。"},
                status_code=409,
            )
        try:
            body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        except ValueError:
            body = {}
        root = ctx.config.project_root
        upd = ctx.config.updates or {}
        ch = self_update.normalize_channel((body or {}).get("channel") or upd.get("channel") or "stable")
        git_mode = self_update.is_git_repo(root)
        if git_mode:
            dirty = self_update.git_dirty_files(root)
            if dirty:
                sample = "、".join(dirty[:3])
                return JSONResponse(
                    {"error": f"工作區有 {len(dirty)} 個未提交的修改（例如：{sample}），已中止更新以避免覆蓋本地檔案。請先提交或暫存後再試。"},
                    status_code=409,
                )
        mode = "git" if git_mode else "zip"
        eff_ch = ch if git_mode else "stable"
        self_update.write_update_request(root, channel=eff_ch, mode=mode, repo=str(upd.get("repo") or ""))
        app.state.update_requested = True

        def stop_later() -> None:
            import time as _time
            _time.sleep(0.5)
            srv.should_exit = True
            _time.sleep(6.0)
            srv.force_exit = True

        threading.Thread(target=stop_later, daemon=True).start()
        return {"ok": True, "mode": mode, "channel": eff_ch, "from_version": self_update.VERSION}

    @app.get("/api/state")
    def state():
        c = ctx.config
        found, where = key_status(c.llm_provider) if llm_factory is None else (True, "test")
        return {"default_executor": c.llm_default, "library": str(c.book_library), "library_exists": c.book_library.is_dir(), "works_dir": str(c.works_dir),
                "llm": {"provider": c.llm_provider, "model": c.llm_model, "thinking": c.llm_thinking, "key_ok": found,
                        "message": "" if found else f"no API key for {c.llm_provider}; set it on the Settings page"}}

    @app.get("/api/settings")
    def get_settings():
        result = read_settings(ctx.config, ctx.config_path, port)
        result["prompt_formats"] = comic.prompt_formats()   # 設定頁「提示詞格式」的選項與 Anima 預設（t2c 1.24.0）
        return result

    @app.put("/api/settings")
    async def put_settings(request: Request):
        if ctx.config_path is None:
            raise StudioError("this server was started without a config file; settings cannot be saved")
        changes = await request.json()
        old_port = ctx.config.server_port
        ctx.set_config(apply_settings(ctx.config_path, changes))
        result = read_settings(ctx.config, ctx.config_path, port)
        result["prompt_formats"] = comic.prompt_formats()
        result["restart_required"] = ctx.config.server_port != (port or old_port)
        return result

    @app.post("/api/settings/key")
    async def put_key(request: Request):
        body = await request.json()
        where = store_key(body.get("provider", ""), body.get("key", ""), ctx.config)
        return {"saved_to": where}

    @app.post("/api/settings/test")
    async def test_llm(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = {}
        return check_connection(ctx.config, (body or {}).get("executor") or None)
    @app.post("/api/settings/comfyui/test")
    async def test_comfyui(request: Request):
        """測 ComfyUI 連線（QQ-4）：位址可以先送進來，不一定存過。"""
        try:
            body = await request.json()
        except ValueError:
            body = {}
        url = _checked_comfy_url(ctx.config, (body or {}).get("base_url") or ctx.config.comfyui_base_url)
        from vendor.novel_studio import comfy as vendor_comfy

        try:
            info = vendor_comfy.system_stats(url)
        except vendor_comfy.ComfyError as error:
            raise art_gen.ArtGenError("連不上 ComfyUI（%s）：%s" % (url, error)) from error
        devices = info.get("devices") if isinstance(info, dict) else None
        first = devices[0] if isinstance(devices, list) and devices else {}
        return {"ok": True, "base_url": url, "device": str((first or {}).get("name") or ""),
                "message": "ComfyUI 連得上"}

    @app.post("/api/settings/comfyui/models")
    async def comfyui_models(request: Request):
        """ComfyUI 的模型清單（QQ-4）：給設定頁「抓模型清單」與 profile 的下拉用。

        POST 才會經過本機權杖檢查；位址也只接受本機或已儲存的位址（防 SSRF）。
        """
        try:
            body = await request.json()
        except ValueError:
            body = {}
        url = _checked_comfy_url(ctx.config, (body or {}).get("base_url") or ctx.config.comfyui_base_url)
        return art_gen.VendorBackend(url).models()

    @app.get("/api/settings/downloads")
    def settings_downloads_status():
        """設定頁「模型／語音下載」：回傳共用參考音庫路徑、已安裝數量與 CosyVoice 3 模型狀態。"""
        from . import voice_packs

        return voice_packs.status(ctx.config.works_dir)

    @app.post("/api/settings/downloads/voice-direct")
    async def settings_download_voice_direct(request: Request):
        """從單一音檔 URL 下載至共用參考音庫，回傳實際儲存路徑。"""
        from . import voice_packs

        body = await request.json()
        url = str((body or {}).get("url") or "").strip()
        filename = str((body or {}).get("filename") or "").strip()
        overwrite = bool((body or {}).get("overwrite"))
        try:
            res = voice_packs.download_direct(url, ctx.config.works_dir, filename=filename, overwrite=overwrite)
            res["status"] = voice_packs.status(ctx.config.works_dir)
            return res
        except (ValueError, RuntimeError, OSError) as exc:
            raise StudioError(str(exc)) from exc

    @app.post("/api/settings/downloads/voice-gallery")
    async def settings_download_voice_gallery(request: Request):
        """從公開語音庫網頁 URL 解析 AudioObject 並批次下載至共用參考音庫。"""
        from . import voice_packs

        body = await request.json()
        gallery_url = str((body or {}).get("gallery_url") or "").strip()
        prefix = str((body or {}).get("prefix") or "ws_").strip()
        overwrite = bool((body or {}).get("overwrite"))
        try:
            res = voice_packs.download_from_gallery_url(gallery_url, ctx.config.works_dir, prefix=prefix, overwrite=overwrite)
            res["status"] = voice_packs.status(ctx.config.works_dir)
            return res
        except (ValueError, RuntimeError, OSError) as exc:
            raise StudioError(str(exc)) from exc

    @app.get("/api/tags/suggest")
    def tags_suggest(q: str = "", limit: int = 15, mode: str = "all"):
        """繪圖 Prompt 即時標籤補全（Danbooru CSV ＋ 中文反查）。"""
        from . import tagcomplete

        tag_path, zh_path = tagcomplete.resolve_dict_paths(
            ctx.config.tag_csv, ctx.config.tag_zh_csv, ctx.config.forge_dir
        )
        return tagcomplete.suggest_tags(q, tag_path, zh_path, limit=limit, mode=mode)

    # ---- 書架
    @app.get("/api/books")
    def books():
        return {"books": ctx.studio.list_books(), "library": ctx.studio.library_candidates()}

    @app.post("/api/import/library")
    async def import_library(request: Request):
        body = await request.json()
        return ctx.studio.import_library_book(body.get("dir_name", ""), body.get("book_id", ""), body.get("display_name", ""),
                                              body.get("lang") or "", init_comic=bool(body.get("init_comic")))

    @app.post("/api/import/preview")
    async def import_preview(request: Request):
        body = await request.json()
        return ctx.studio.preview_import(_payload(body), body.get("opts") or {})

    @app.post("/api/import/commit")
    async def import_commit(request: Request):
        body = await request.json()
        return ctx.studio.commit_import(body.get("book_id", ""), body.get("display_name", ""), _payload(body), body.get("opts") or {},
                                        init_comic=bool(body.get("init_comic")))

    # ---- 章節、場景、角色、章綱
    @app.get("/api/books/{book_id}/chapters")
    def chapters(book_id: str):
        return {"chapters": ctx.studio.chapters(book_id), "book": ctx.studio.book_json(book_id)}

    @app.get("/api/books/{book_id}/chapters/sync-library")
    def chapters_sync_check(book_id: str):
        return ctx.studio.check_library_chapters(book_id)

    @app.post("/api/books/{book_id}/chapters/sync-library")
    async def chapters_sync_apply(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        return ctx.studio.sync_library_chapters(book_id, include_modified=bool(body.get("include_modified")))

    @app.get("/api/books/{book_id}/chapters/{number}")
    def chapter(book_id: str, number: int):
        return ctx.studio.get_chapter(book_id, number)

    @app.post("/api/books/{book_id}/chapters/{number}/check")
    async def check(book_id: str, number: int, request: Request):
        body = await request.json()
        return ctx.studio.check_scenes(book_id, number, body["doc"])

    @app.put("/api/books/{book_id}/chapters/{number}/scenes")
    async def save_scenes(book_id: str, number: int, request: Request):
        body = await request.json()
        return ctx.studio.save_scenes(book_id, number, body["doc"], body.get("status"))

    @app.put("/api/books/{book_id}/chapters/{number}/status")
    async def set_status(book_id: str, number: int, request: Request):
        body = await request.json()
        ctx.studio.set_status(book_id, number, body.get("status", ""))
        return {"ok": True}

    @app.get("/api/books/{book_id}/cast")
    def get_cast(book_id: str):
        return ctx.studio.get_cast(book_id)

    @app.put("/api/books/{book_id}/cast")
    async def put_cast(book_id: str, request: Request):
        return ctx.studio.save_cast(book_id, await request.json())

    @app.put("/api/books/{book_id}/chapters/{number}/outline")
    async def put_outline(book_id: str, number: int, request: Request):
        body = await request.json()
        return ctx.studio.save_outline(book_id, number, body.get("summary", ""), body.get("plot_points", ""), body.get("cast_names", ""))

    # ---- 漫畫（t2c）：自己的 job 端點，不加進 JOB_KINDS（D6）
    @app.get("/api/books/{book_id}/comic")
    def comic_projects(book_id: str):
        return {"projects": comic.list_projects(book_id, ctx.config)}

    @app.post("/api/books/{book_id}/comic")
    async def comic_create(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        pid = str(body.get("project_id") or "").strip()
        if not pid:
            existing = {row["project_id"] for row in comic.list_projects(book_id, ctx.config)}
            pid = "main"
            idx = 2
            while pid in existing:
                pid = f"main_{idx}"
                idx += 1
        title = str(body.get("title") or "").strip()
        if not title:
            book = ctx.studio.book_json(book_id)
            lang = book.get("lang", "zh-TW")
            title = (book.get("display_name") or {}).get(lang) or book_id
        created = comic.create_project(book_id, pid, title, preset=body.get("preset") or None, config=ctx.config)
        try:
            comic.bible_cards(book_id, pid, overwrite=False, config=ctx.config)
        except Exception:  # noqa: BLE001
            pass
        return created

    @app.get("/api/books/{book_id}/comic/{project_id}")
    def comic_overview(book_id: str, project_id: str):
        return comic.overview(book_id, project_id, ctx.config)

    @app.get("/api/books/{book_id}/comic/{project_id}/bible")
    def comic_bible_status(book_id: str, project_id: str):
        return comic.bible_status(book_id, project_id, ctx.config)

    @app.post("/api/books/{book_id}/comic/{project_id}/bible")
    async def comic_bible_build(book_id: str, project_id: str, request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        return comic.bible_cards(book_id, project_id, overwrite=bool(body.get("overwrite")),
                                 config=ctx.config)

    @app.put("/api/books/{book_id}/comic/{project_id}/bible/{char_id}/t2c")
    async def comic_bible_t2c_save(book_id: str, project_id: str, char_id: str, request: Request):
        """漫畫頁的 t2c 人工值：寫回外型卡（正本）之後自動重寫 bible 卡（規格 §3.5、Q1）。"""
        try:
            body = await request.json()
        except ValueError:
            body = {}
        payload = body.get("t2c") if isinstance(body, dict) else None
        saved = comic.save_appearance_t2c(book_id, char_id, payload, ctx.config)
        saved["bible"] = comic.bible_cards(book_id, project_id, overwrite=True, config=ctx.config)
        return saved

    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}")
    def comic_chapter(book_id: str, project_id: str, number: int):
        return comic.chapter_status(book_id, project_id, number, ctx.config)

    @app.get("/api/books/{book_id}/comic/{project_id}/settings")
    def comic_settings(book_id: str, project_id: str):
        return comic.read_settings(book_id, project_id, ctx.config)

    @app.put("/api/books/{book_id}/comic/{project_id}/settings")
    async def comic_settings_save(book_id: str, project_id: str, request: Request):
        body = await request.json()
        return comic.save_settings(
            book_id,
            project_id,
            body.get("lettering") if "lettering" in body else None,
            ctx.config,
            loras=body.get("loras") if "loras" in body else None,
            lora_mode=body.get("lora_mode") if "lora_mode" in body else None,
            project=body.get("project") if "project" in body else None,
            finish=body.get("finish") if "finish" in body else None,
        )

    @app.post("/api/books/{book_id}/comic/{project_id}/chapter/{number}/source")
    async def comic_source(book_id: str, project_id: str, number: int, request: Request):
        body = await request.json()
        if body.get("from_book"):
            return comic.write_source(book_id, project_id, number, ctx.config)
        return comic.save_source(book_id, project_id, number, str(body.get("text") or ""), ctx.config)

    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/artifacts")
    def comic_artifacts(book_id: str, project_id: str, number: int):
        return comic.chapter_artifacts(book_id, project_id, number, ctx.config)

    # ---- 漫畫：分鏡版型庫（t2c 1.19.0；寫在漫畫專案的 layouts/custom.json）
    @app.get("/api/books/{book_id}/comic/{project_id}/layouts")
    def comic_layouts(book_id: str, project_id: str):
        return comic.layouts(book_id, project_id, ctx.config)

    @app.post("/api/books/{book_id}/comic/{project_id}/layouts/check")
    async def comic_layouts_check(book_id: str, project_id: str, request: Request):
        body = await request.json()
        return comic.layouts_check(book_id, project_id, (body or {}).get("text"), ctx.config)

    @app.post("/api/books/{book_id}/comic/{project_id}/layouts/save")
    async def comic_layouts_save(book_id: str, project_id: str, request: Request):
        body = await request.json() or {}
        return comic.layouts_save(book_id, project_id, body.get("text"), bool(body.get("overwrite_builtin")), ctx.config)

    @app.post("/api/books/{book_id}/comic/{project_id}/layouts/delete")
    async def comic_layouts_delete(book_id: str, project_id: str, request: Request):
        body = await request.json() or {}
        return comic.layouts_delete(book_id, project_id, body.get("keys"), ctx.config)

    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/storyboard")
    def comic_storyboard(book_id: str, project_id: str, number: int):
        return comic.storyboard(book_id, project_id, number, ctx.config)

    @app.put("/api/books/{book_id}/comic/{project_id}/chapter/{number}/storyboard")
    async def comic_storyboard_save(book_id: str, project_id: str, number: int, request: Request):
        body = await request.json()
        doc = body.get("storyboard") if isinstance(body, dict) and "storyboard" in body else body
        return comic.save_storyboard(book_id, project_id, number, doc, ctx.config)

    @app.post("/api/books/{book_id}/comic/{project_id}/chapter/{number}/compile")
    async def comic_compile(book_id: str, project_id: str, number: int, request: Request):
        body = await request.json()
        return comic.compile_panel(book_id, project_id, number, str(body.get("panel") or ""), ctx.config)

    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/panels")
    def comic_panels(book_id: str, project_id: str, number: int, profile: str = ""):
        return comic.panels(book_id, project_id, number, ctx.config, profile=profile or None)

    # 這一格的提示詞（t2c 1.23.0 P2、1.24.0 P3）：看實際送出的內容、追加或整段取代（寫進分鏡那一格的 prompt）
    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/panel_prompt")
    def comic_panel_prompt(book_id: str, project_id: str, number: int, panel: str = "", profile: str = ""):
        return comic.panel_prompt(book_id, project_id, number, panel, profile=profile or None, config=ctx.config)

    @app.post("/api/books/{book_id}/comic/{project_id}/chapter/{number}/panel_prompt")
    async def comic_panel_prompt_save(book_id: str, project_id: str, number: int, request: Request):
        body = await request.json()
        return comic.save_panel_prompt(book_id, project_id, number, str(body.get("panel") or ""), body.get("edit"),
                                       profile=str(body.get("profile") or "") or None, config=ctx.config)

    @app.post("/api/books/{book_id}/comic/{project_id}/chapter/{number}/pick")
    async def comic_pick(book_id: str, project_id: str, number: int, request: Request):
        body = await request.json()
        return comic.pick(book_id, project_id, number, str(body.get("panel") or ""),
                          image=body.get("image") or None, clear=bool(body.get("clear")), config=ctx.config)

    @app.post("/api/books/{book_id}/comic/{project_id}/chapter/{number}/pages")
    def comic_compose(book_id: str, project_id: str, number: int):
        return comic.compose_pages(book_id, project_id, number, config=ctx.config)

    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/pages")
    def comic_pages(book_id: str, project_id: str, number: int):
        return comic.pages(book_id, project_id, number, ctx.config)

    # N5 逐句嵌字：letters/chNNN.json 的讀寫與 plan_page() 的位置（第三段）
    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/letters")
    def comic_letters(book_id: str, project_id: str, number: int):
        return comic.read_letters(book_id, project_id, number, ctx.config)

    @app.put("/api/books/{book_id}/comic/{project_id}/chapter/{number}/letters")
    async def comic_letters_save(book_id: str, project_id: str, number: int, request: Request):
        body = await request.json()
        panels = body.get("panels") if isinstance(body, dict) else None
        return comic.save_letters(book_id, project_id, number, panels, ctx.config)

    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/letters/plan")
    def comic_letters_plan(book_id: str, project_id: str, number: int, page: int | None = None):
        return comic.letters_plan(book_id, project_id, number, page, ctx.config)

    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/image")
    def comic_image(book_id: str, project_id: str, number: int, path: str = "", kind: str = "render"):
        try:
            target = comic.image_path(book_id, project_id, number, path, kind, ctx.config)
        except comic.ComicError as exc:
            raise StudioError(str(exc)) from exc
        return FileResponse(str(target))

    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/file")
    def comic_file(book_id: str, project_id: str, number: int, kind: str = "pdf"):
        target = comic.export_file(book_id, project_id, number, kind, ctx.config)
        return FileResponse(str(target), filename=target.name)

    @app.post("/api/books/{book_id}/comic/{project_id}/job")
    async def comic_job_start(book_id: str, project_id: str, request: Request):
        body = await request.json()
        try:
            stages = comic.check_stages(body.get("stages") or list(comic.STAGES))
        except comic.ComicError as exc:
            raise StudioError(str(exc)) from exc
        numbers = sorted({int(n) for n in body.get("chapters") or []})
        if not numbers:
            raise StudioError("choose at least one chapter")
        work = ctx.studio.work(book_id)
        config_now = ctx.config
        executor = str(body.get("executor") or "").strip() or None
        force = bool(body.get("force"))          # 重跑：覆蓋已存在的階段產出
        comic.check_stages(stages)
        comic.open_project(book_id, project_id, config_now)      # 專案不存在就在這裡擋

        def run(j: Any) -> dict[str, Any]:
            return comic.comic_job(j, book_id, project_id, numbers, stages, config=config_now,
                                   executor=executor, force=force)

        return jobs.start(book_id, "comic", numbers, executor or config_now.llm_default, run,
                          save_record(work, config_now)).summary()

    @app.post("/api/books/{book_id}/comic/{project_id}/chapter/{number}/render")
    async def comic_render_start(book_id: str, project_id: str, number: int, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work = ctx.studio.work(book_id)
        config_now = ctx.config
        comic.open_project(book_id, project_id, config_now)      # 專案不存在就在這裡擋
        preset = str(body.get("preset") or "").strip() or None
        profile = str(body.get("profile") or "").strip() or None   # 出圖分頁臨時換的 profile；空＝專案設定
        if profile:
            comic.render_options(book_id, project_id, profile=profile, config=config_now)   # 不存在就在這裡擋
        force = bool(body.get("force"))
        page, panel, candidates = render_subset(body)      # 第四段：只補某一頁／某一格與候選張數
        more = body.get("more")                            # 「加畫 N 張」：每格再畫 N 個沒用過的 seed
        if more is not None:
            try:
                more = int(more)
            except (TypeError, ValueError) as error:
                raise comic.ComicError("more 要是整數（加畫幾張）") from error
            if more < 1:
                raise comic.ComicError("more 至少 1")

        def run(j: Any) -> dict[str, Any]:
            return comic.comic_render_job(j, book_id, project_id, [int(number)], preset=preset, force=force,
                                          page=page, panel=panel, candidates=candidates, more=more,
                                          profile=profile, config=config_now)

        return jobs.start(book_id, "comic", [int(number)], "ComfyUI", run,
                          save_record(work, config_now)).summary()

    @app.get("/api/books/{book_id}/comic/{project_id}/chapter/{number}/faces")
    def comic_faces_status(book_id: str, project_id: str, number: int):
        """臉框自動偵測（V6a，選用）的狀態：能不能用、這一章偵測了幾張。"""
        return comic.faces_status(book_id, project_id, number, ctx.config)

    @app.post("/api/books/{book_id}/comic/{project_id}/chapter/{number}/faces")
    async def comic_faces_start(book_id: str, project_id: str, number: int, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work = ctx.studio.work(book_id)
        config_now = ctx.config
        status = comic.faces_status(book_id, project_id, number, config_now)   # 專案不存在、沒裝套件就在這裡擋
        if not status["ready"]:
            raise comic.ComicError(status["reason"])
        picks_only, force = bool(body.get("picks_only")), bool(body.get("force"))

        def run(j: Any) -> dict[str, Any]:
            return comic.comic_faces_job(j, book_id, project_id, int(number), picks_only=picks_only, force=force,
                                         config=config_now)

        return jobs.start(book_id, "comic", [int(number)], "臉框偵測", run, save_record(work, config_now)).summary()

    @app.post("/api/books/{book_id}/comic/{project_id}/chapter/{number}/renders/delete")
    async def comic_renders_delete(book_id: str, project_id: str, number: int, request: Request):
        """刪掉候選圖；已選中的那張由後端保護，不能刪。"""
        try:
            body = await request.json()
        except ValueError:
            body = {}
        names = (body or {}).get("names")
        if not isinstance(names, list) or not names:
            raise comic.ComicError("要給 names（要刪的候選圖檔名清單）")
        return comic.delete_renders(book_id, project_id, number, names, ctx.config)

    # ---- 背景任務
    @app.post("/api/books/{book_id}/jobs")
    async def start_job(book_id: str, request: Request):
        body = await request.json()
        kind = body.get("kind")
        if kind not in JOB_KINDS:
            raise StudioError(f"job kind must be one of {JOB_KINDS}")
        studio = ctx.studio
        work = studio.work(book_id)
        numbers = sorted({int(n) for n in body.get("chapters") or []})
        if not numbers:
            raise StudioError("choose at least one chapter")
        executor = str(body.get("executor") or "").strip() or None
        try:
            llm = get_llm(executor, stage="annotate")
        except LlmError as exc:
            raise StudioError(str(exc)) from exc
        force = bool(body.get("force"))
        config_now = ctx.config
        chunk_chars = chunk_chars_for(config_now, executor)
        lang = studio.book_json(book_id).get("lang", "zh-TW")

        def run(j: Any) -> dict[str, Any]:
            hooks = jobs.hooks(j)
            if kind == "extract":
                return extract_book(work, numbers, llm, book_id, lang, force, j.say, lambda: j.stop_requested,
                                    hooks=hooks, on_chapter=lambda n, state, note: jobs.item(j, n, state, note))
            outlines, notes, roles = studio.annotation_context(book_id)
            relations, why = studio.relations(book_id)
            if why:
                j.say(f"角色關係表讀不了，這次不帶：{why}")
            done, failed = [], []
            for number in numbers:
                if j.stop_requested:
                    j.say("stopped")
                    break
                jobs.item(j, number, "running")
                result = annotate_chapter_to_disk(config_now, work, number, llm, book_id, lang, outlines, notes, roles,
                                                  force=force, log=j.say, hooks=hooks, chunk_chars=chunk_chars, relations=relations)
                note = f"{len(result.scene_doc['scenes'])} scenes" if result.scene_doc else result.note
                jobs.item(j, number, {"ok": "done", "skip": "skipped", "missing": "error", "error": "error", "stopped": "stopped"}.get(result.status, "error"), note)
                (done if result.status == "ok" else failed if result.status in ("error", "missing") else []).append(number)
            return {"done": done, "failed": failed}

        return jobs.start(book_id, kind, numbers, executor or config_now.llm_default, run,
                          save_record(work, config_now)).summary()

    @app.get("/api/books/{book_id}/jobs/active")
    def active_book_job(book_id: str):
        """重新整理後，讓這一頁接回自己書上還在跑的任務（素材／音樂／語音／輸出頁用）。"""
        job = jobs.latest_for(book_id)
        return {"job": job.summary() if job is not None else None}

    # ---- 任務紀錄
    @app.get("/api/books/{book_id}/job-records")
    def job_records(book_id: str, limit: int = 50):
        return {"records": jobrecords.list_records(ctx.studio.work(book_id), limit)}

    @app.get("/api/books/{book_id}/job-records/{job_id}")
    def job_record(book_id: str, job_id: str):
        record = jobrecords.load_record(ctx.studio.work(book_id), job_id)
        if record is None:
            raise StudioError("job record not found")
        return record

    # ---- 總覽
    @app.get("/api/books/{book_id}/overview")
    def book_overview(book_id: str):
        return overview.book_overview(ctx.studio.work(book_id))

    # ---- 設定集（地點／BGM 註冊表）
    @app.get("/api/books/{book_id}/bible")
    def get_bible(book_id: str):
        work = ctx.studio.work(book_id)
        lib = ctx.studio.library_dir(book_id)
        data = bible.merged_view(work)
        hints = bible.location_title_hints(work)
        for row in data.get("locations") or []:
            if not row.get("label") and row.get("id") in hints:
                row["hint"] = hints[row["id"]]
        wc = art_cards_studio.read_world_context(work, lib)
        data["has_library"] = lib is not None
        data["world_context"] = wc["world_context"]
        data["world_context_fallback"] = wc["fallback"]
        return data

    @app.put("/api/books/{book_id}/bible/world-context")
    async def put_bible_world_context(book_id: str, request: Request):
        body = await request.json()
        work = ctx.studio.work(book_id)
        saved = art_cards_studio.save_world_context(
            ctx.config.assert_writable, work, str(body.get("world_context") or "")
        )
        return {"world_context": saved}

    @app.post("/api/books/{book_id}/bible/sync-library")
    async def sync_bible_library(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        return ctx.studio.sync_library_locations(book_id, overwrite=bool(body.get("overwrite")))

    @app.post("/api/books/{book_id}/bible/{kind}/merge")
    async def merge_bible_entries(book_id: str, kind: str, request: Request):
        body = await request.json()
        work = ctx.studio.work(book_id)
        return bible.merge_entries(
            work,
            kind,
            str(body.get("target") or "").strip(),
            list(body.get("sources") or []),
            assert_writable=ctx.config.assert_writable,
        )

    @app.put("/api/books/{book_id}/bible/{kind}/{entry_id}")
    async def put_bible_entry(book_id: str, kind: str, entry_id: str, request: Request):
        work = ctx.studio.work(book_id)
        ctx.config.assert_writable(work / bible.REGISTRY_FILE)
        entry = bible.set_entry(work, kind, entry_id, await request.json())
        return {"entry": entry}

    @app.delete("/api/books/{book_id}/bible/{kind}/{entry_id}")
    def delete_bible_entry(book_id: str, kind: str, entry_id: str):
        work = ctx.studio.work(book_id)
        ctx.config.assert_writable(work / bible.REGISTRY_FILE)
        return {"removed": bible.remove_entry(work, kind, entry_id)}

    # ---- 原型風格（style.json）
    @app.get("/api/books/{book_id}/style")
    def get_style(book_id: str):
        path = ctx.studio.work(book_id) / STYLE_REL
        if not path.is_file():
            raise StudioError("no style.json yet; build the prototype first")
        return {"style": style_edit.load_style(path)}

    @app.put("/api/books/{book_id}/style")
    async def put_style(book_id: str, request: Request):
        work = ctx.studio.work(book_id)
        path = work / STYLE_REL
        if not path.is_file():
            raise StudioError("no style.json yet; build the prototype first")
        merged = style_edit.merge_style(style_edit.load_style(path), await request.json())
        ctx.config.assert_writable(path)
        ctx.studio._backup(path, path.parent / "_history")
        style_edit.save_style(path, merged)
        return {"style": merged}

    # ---- 場景檔的歷史版本
    def scene_target(book_id: str, number: int) -> Path:
        work = ctx.studio.work(book_id)
        return work / "scenes" / f"ch{number:03d}.json"

    @app.get("/api/books/{book_id}/chapters/{number}/history")
    def scene_history(book_id: str, number: int):
        return {"history": history.list_history(scene_target(book_id, number))}

    @app.post("/api/books/{book_id}/chapters/{number}/history/restore")
    async def scene_restore(book_id: str, number: int, request: Request):
        target = scene_target(book_id, number)
        ctx.config.assert_writable(target)
        ctx.config.assert_writable(target.parent / history.HISTORY_DIR_NAME / "x")
        name = (await request.json()).get("name", "")
        saved = history.restore_history(target, name)
        return {"backup": saved}

    # ---- 素材（美術）
    def art_work(book_id: str) -> Path:
        return ctx.studio.work(book_id)

    def book_lang(book_id: str) -> str:
        return ctx.studio.book_json(book_id).get("lang", "zh-TW")

    @app.get("/api/books/{book_id}/art/assets")
    def art_assets(book_id: str):
        return art_studio.list_assets(art_work(book_id))

    @app.post("/api/books/{book_id}/art/refresh")
    def art_refresh(book_id: str):
        art_gen.refresh_manifest(ctx.config, art_work(book_id), book_id, book_lang(book_id))
        return art_studio.list_assets(art_work(book_id))

    @app.get("/api/books/{book_id}/art/file")
    def art_file(book_id: str, path: str):
        return FileResponse(art_studio.asset_file(art_work(book_id), path))

    @app.get("/api/books/{book_id}/art/style")
    def art_get_style(book_id: str):
        return art_studio.get_style(art_work(book_id), ctx.config)

    @app.put("/api/books/{book_id}/art/style")
    async def art_put_style(book_id: str, request: Request):
        return art_studio.save_style(ctx.config, art_work(book_id), await request.json())

    @app.get("/api/books/{book_id}/art/appearance")
    def art_appearance_list(book_id: str):
        return art_studio.appearance_items(art_work(book_id), ctx.studio.library_dir(book_id), book_lang(book_id))

    @app.put("/api/books/{book_id}/art/appearance/{kind}/{item_id}")
    async def art_appearance_save(book_id: str, kind: str, item_id: str, request: Request):
        return art_studio.save_appearance(ctx.config, art_work(book_id), kind, item_id, await request.json())

    @app.post("/api/books/{book_id}/art/appearance/{kind}/{item_id}/draft")
    async def art_appearance_draft(book_id: str, kind: str, item_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        executor = str(body.get("executor") or "").strip() or None
        try:
            llm = get_llm(executor, stage="art_draft")
        except LlmError as exc:
            raise StudioError(str(exc)) from exc
        try:
            return art_studio.draft_appearance(art_work(book_id), ctx.studio.library_dir(book_id), kind, item_id, llm, book_lang(book_id))
        except LlmError as exc:
            raise StudioError(str(exc)) from exc

    @app.post("/api/books/{book_id}/art/generate")
    async def art_generate(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work = art_work(book_id)
        config_now = ctx.config
        only = [str(x) for x in body["only"]] if body.get("only") else None
        candidates = int(body["candidates"]) if body.get("candidates") else None
        regenerate = bool(body.get("regenerate"))
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            def progress(event: dict[str, Any]) -> None:
                jobs.update(j, phase="streaming", asset=event["asset_id"], index=event["index"], total=event["total"],
                            n=event.get("n"), of=event.get("of"), event=event["event"])
            result = art_studio.run_generation(config_now, work, backend, only=only, regenerate=regenerate, candidates=candidates,
                                               should_stop=lambda: j.stop_requested, on_progress=progress, log=j.say)
            if result.get("stopped"):
                j.request_stop()  # 出圖途中被中斷，任務狀態記為「已停止」
            return result

        return jobs.start(book_id, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    # ---- 視覺實驗室（實驗功能，docs/38）
    @app.get("/api/books/{book_id}/lab")
    def lab_overview(book_id: str):
        return visual_lab.overview(art_work(book_id))

    @app.get("/api/books/{book_id}/lab/file")
    def lab_file(book_id: str, path: str):
        return FileResponse(visual_lab.lab_file(art_work(book_id), path))

    @app.post("/api/books/{book_id}/lab/send")
    async def lab_send(book_id: str, request: Request):
        body = await request.json()
        return visual_lab.send(ctx.config, art_work(book_id), str(body.get("asset_id") or ""))

    @app.put("/api/books/{book_id}/lab/{asset_id}")
    async def lab_update(book_id: str, asset_id: str, request: Request):
        return visual_lab.update(ctx.config, art_work(book_id), asset_id, await request.json())

    @app.post("/api/books/{book_id}/lab/{asset_id}/generate")
    async def lab_generate(book_id: str, asset_id: str, request: Request):
        body = await request.json()
        work = art_work(book_id)
        config_now = ctx.config
        parts = [str(x) for x in body.get("parts") or []]
        if visual_lab.load_state(work, asset_id) is None:
            raise visual_lab.LabError("這張圖還沒送進實驗室")
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            def progress(index: int, total: int, part: str) -> None:
                jobs.update(j, phase="streaming", asset=f"{asset_id}:{part}", index=index, total=total, event="start")
            result = visual_lab.generate(config_now, work, backend, asset_id, parts,
                                         should_stop=lambda: j.stop_requested, progress=progress)
            for part, message in result["failed"].items():
                j.say(f"{part}: {message}")
            if result["stopped"]:
                j.request_stop()
            return result

        return jobs.start(book_id, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    # ---- 視覺實驗室：做成動態場景（立繪＋背景＋粒子，姿勢：站坐臥躺）
    @app.get("/api/books/{book_id}/lab/scene/options")
    def lab_scene_options(book_id: str):
        data = scene_lab.options()
        data["backgrounds"] = scene_lab.backgrounds(art_work(book_id))
        return data

    @app.get("/api/books/{book_id}/lab/{asset_id}/scene")
    def lab_scene_status(book_id: str, asset_id: str):
        return scene_lab.status(art_work(book_id), asset_id)

    @app.post("/api/books/{book_id}/lab/{asset_id}/scene")
    async def lab_scene_build(book_id: str, asset_id: str, request: Request):
        return scene_lab.build(ctx.config, art_work(book_id), asset_id, await request.json())

    @app.get("/api/books/{book_id}/lab/{asset_id}/scene/file")
    def lab_scene_file(book_id: str, asset_id: str):
        return FileResponse(scene_lab.html_file(art_work(book_id), asset_id), media_type="text/html")

    # ---- 視覺實驗室：圖文差分 AVG（單張圖或文字 → LLM 劇本與差分計畫 → 差分圖 → 單檔 HTML，docs/40）
    LAB_ID = "_lab"      # 視覺實驗室的「不屬於任何作品」工作區：works/_lab/

    def lab_work(book_id: str) -> Path:
        if book_id == LAB_ID:
            path = ctx.config.works_dir / LAB_ID
            ctx.config.assert_writable(path / "x")
            path.mkdir(parents=True, exist_ok=True)
            return path
        return art_work(book_id)

    @app.get("/api/books/{book_id}/avg")
    def avg_overview(book_id: str):
        data = avg_lab.overview(lab_work(book_id))
        data["closeup_options"] = {"views": list(avg_lab.CLOSEUP_VIEWS),
                                   "emotions": {k: v[0] for k, v in avg_lab.CLOSEUP_EMOTIONS.items() if ctx.config.adult_mode or k not in avg_lab.CLOSEUP_ADULT_EMOTIONS},
                                   "moods": avg_lab.CLOSEUP_MOODS, "styles": list(avg_lab.CLOSEUP_STYLES), "sizes": list(avg_lab.CLOSEUP_SIZES), "sides": list(avg_lab.CLOSEUP_SIDES)}
        data["expression_presets"] = [{"id": k, "label": v[0], "prompt": v[1]} for k, v in avg_lab.EXPRESSION_PRESETS.items()]
        data["export_project"] = export_studio.load_settings(lab_work(book_id), book_id)["project"] if book_id != LAB_ID else _lab_project()
        try:
            from vendor.novel_studio import providers as _prov
            from . import executors as _exe
            data["executors"] = [{"id": c["id"], "label": f'{c.get("group")} · {c.get("label")}'} for c in
                                 _prov.choices(_exe.build_providers(ctx.config.llm_overrides)) if not c.get("unset")]
            data["default_executor"] = ctx.config.llm_default
        except Exception:  # 設定有問題時照樣讓頁面能開，只是少了選單
            data["executors"], data["default_executor"] = [], ""
        return data

    @app.post("/api/books/{book_id}/avg")
    async def avg_create(book_id: str, request: Request):
        body = await request.json()
        raw = str(body.get("image_b64") or "")
        try:
            image = base64.b64decode(raw.split(",", 1)[-1], validate=False) if raw else None
        except ValueError:
            raise avg_lab.AvgError("圖片資料不是 base64")
        return avg_lab.create(ctx.config, lab_work(book_id), name=str(body.get("name") or ""), image=image, text=str(body.get("text") or ""))

    @app.get("/api/books/{book_id}/avg/file")
    def avg_file(book_id: str, path: str):
        return FileResponse(avg_lab.avg_file(lab_work(book_id), path))

    @app.get("/api/books/{book_id}/avg/{avg_id}")
    def avg_get(book_id: str, avg_id: str):
        return {**avg_lab.load(lab_work(book_id), avg_id), "masks": avg_lab.mask_ids(lab_work(book_id), avg_id), "subject": avg_lab.subject_info(lab_work(book_id), avg_id), "diff_files": avg_lab.diff_ids(lab_work(book_id), avg_id), "closeup_files": avg_lab.closeup_ids(lab_work(book_id), avg_id), "closeup_layout": avg_lab.closeup_layout(lab_work(book_id), avg_id)}

    @app.put("/api/books/{book_id}/avg/{avg_id}/mask/{diff_id}")
    async def avg_diff_mask(book_id: str, avg_id: str, diff_id: str, request: Request):
        raw = str((await request.json()).get("image_b64") or "")
        if not raw:
            raise avg_lab.AvgError("沒有遮罩資料")
        work = lab_work(book_id)
        avg_lab.save_diff_mask(ctx.config, work, avg_id, diff_id, base64.b64decode(raw.split(",", 1)[-1]))
        return {**avg_lab.load(work, avg_id), "masks": avg_lab.mask_ids(work, avg_id)}

    @app.delete("/api/books/{book_id}/avg/{avg_id}/mask/{diff_id}")
    def avg_diff_mask_clear(book_id: str, avg_id: str, diff_id: str):
        work = lab_work(book_id)
        path = avg_lab.mask_file(work, avg_id, diff_id)
        if path.is_file():
            ctx.config.assert_writable(path)
            path.unlink()
        return {"masks": avg_lab.mask_ids(work, avg_id)}

    @app.put("/api/books/{book_id}/avg/{avg_id}/subject/{kind}")
    async def avg_subject_put(book_id: str, avg_id: str, kind: str, request: Request):
        raw = str((await request.json()).get("image_b64") or "")
        if not raw:
            raise avg_lab.AvgError("沒有圖片資料")
        data, work = base64.b64decode(raw.split(",", 1)[-1]), lab_work(book_id)
        if kind == "mask":
            avg_lab.save_subject_mask(ctx.config, work, avg_id, data)
        elif kind in ("mask_weapon", "mask_foe"):
            avg_lab.save_subject_mask(ctx.config, work, avg_id, data, actor=kind[5:])
        else:
            avg_lab.save_pose(ctx.config, work, avg_id, kind, data)
        return avg_lab.subject_info(work, avg_id)

    @app.delete("/api/books/{book_id}/avg/{avg_id}/subject/{kind}")
    def avg_subject_delete(book_id: str, avg_id: str, kind: str):
        work = lab_work(book_id)
        avg_lab.clear_subject(ctx.config, work, avg_id, None if kind == "all" else kind)
        return avg_lab.subject_info(work, avg_id)

    @app.post("/api/books/{book_id}/avg/{avg_id}/subject-auto")
    async def avg_subject_auto(book_id: str, avg_id: str):
        work, config_now = lab_work(book_id), ctx.config
        avg_lab.load(work, avg_id)
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="streaming", asset=f"{avg_id}:subject", index=1, total=1, event="start")
            avg_lab.auto_subject_mask(config_now, work, backend, avg_id, should_stop=lambda: j.stop_requested)
            return {"generated": ["subject"], "failed": {}}
        return jobs.start(book_id, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    @app.post("/api/books/{book_id}/avg/{avg_id}/plan")
    async def avg_plan(book_id: str, avg_id: str, request: Request):
        body = await request.json()
        use_llm = body.get("use_llm", True) is not False
        llm = get_llm(str(body.get("executor") or "") or None, stage="avg_plan") if use_llm else None
        rating = "r18" if (ctx.config.adult_mode and body.get("rating") == "r18") else "all"
        return avg_lab.make_plan(ctx.config, lab_work(book_id), avg_id, llm, rating=rating, with_diffs=body.get("with_diffs", True) is not False)

    @app.put("/api/books/{book_id}/avg/{avg_id}/plan")
    async def avg_plan_edit(book_id: str, avg_id: str, request: Request):
        return avg_lab.update_plan(ctx.config, lab_work(book_id), avg_id, await request.json())

    def avg_comfy_job(book_id: str, avg_id: str, label: str, runner_fn: Callable[..., Any]):
        work = lab_work(book_id)
        config_now = ctx.config
        avg_lab.load(work, avg_id)
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            def progress(index: int, total: int, part: str) -> None:
                jobs.update(j, phase="streaming", asset=f"{avg_id}:{part}", index=index, total=total, event="start")
            return runner_fn(config_now, work, backend, j, progress)

        return jobs.start(book_id, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    @app.post("/api/books/{book_id}/avg/{avg_id}/base")
    async def avg_base(book_id: str, avg_id: str):
        def go(config_now, work, backend, j, progress):
            progress(1, 1, "base")
            return {"size": avg_lab.generate_base(config_now, work, backend, avg_id)["size"]}
        return avg_comfy_job(book_id, avg_id, "base", go)

    @app.post("/api/books/{book_id}/avg/{avg_id}/diffs")
    async def avg_diffs(book_id: str, avg_id: str, request: Request):
        ids = [str(x) for x in ((await request.json()).get("ids") or [])] or None
        if not (avg_lab.load(lab_work(book_id), avg_id).get("plan") or {}).get("boxes_confirmed"):
            raise avg_lab.AvgError("請先在圖上確認每個差分的框位置（框不準會把差分畫到不對的地方）")

        def go(config_now, work, backend, j, progress):
            result = avg_lab.generate_diffs(config_now, work, backend, avg_id, ids, should_stop=lambda: j.stop_requested, progress=progress)
            for name, message in result["failed"].items():
                j.say(f"{name}: {message}")
            if result["stopped"]:
                j.request_stop()
            return result
        return avg_comfy_job(book_id, avg_id, "diffs", go)

    @app.post("/api/books/{book_id}/avg/{avg_id}/closeups")
    async def avg_closeups(book_id: str, avg_id: str, request: Request):
        ids = [str(x) for x in ((await request.json()).get("ids") or [])] or None

        def go(config_now, work, backend, j, progress):
            result = avg_lab.generate_closeups(config_now, work, backend, avg_id, ids, should_stop=lambda: j.stop_requested, progress=progress)
            for name, message in result["failed"].items():
                j.say(f"{name}: {message}")
            if result["stopped"]:
                j.request_stop()
            return result
        return avg_comfy_job(book_id, avg_id, "closeups", go)

    @app.delete("/api/books/{book_id}/avg/{avg_id}/generated/{kind}/{item_id}")
    def avg_generated_delete(book_id: str, avg_id: str, kind: str, item_id: str):
        """棄用差分圖／表情特寫（item_id 為 all 就全清）。"""
        avg_lab.delete_generated(ctx.config, lab_work(book_id), avg_id, kind, None if item_id == "all" else item_id)
        return {"ok": True}

    @app.post("/api/books/{book_id}/avg/{avg_id}/build")
    def avg_build(book_id: str, avg_id: str):
        return avg_lab.build(ctx.config, lab_work(book_id), avg_id)

    @app.post("/api/books/{book_id}/avg/{avg_id}/export")
    async def avg_export_renpy(book_id: str, avg_id: str, request: Request):
        work = lab_work(book_id)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        given = str((body or {}).get("project") or "").strip()
        if given:
            export_studio.save_settings(ctx.config, work, book_id, export_studio.load_settings(work, book_id)["sdk"], given)
        project = Path(export_studio.load_settings(work, book_id)["project"])
        if not export_studio.project_ready(project):
            raise avg_export.AvgExportError(f"找不到 Ren'Py 專案：{project}（資料夾裡要有 game；請填 Ren'Py 專案路徑）")
        return avg_export.export_avg(ctx.config, work, avg_id, project)


    @app.get("/api/books/{book_id}/avg/{avg_id}/html")
    def avg_html(book_id: str, avg_id: str, adult: bool = False, download: bool = False):
        if adult and not ctx.config.adult_mode:
            raise avg_lab.AvgError("目前為一般向模式（SFW），請先到「設定 → 一般與路徑」啟用成人向內容")
        fp = avg_lab.html_file(lab_work(book_id), avg_id, adult)
        hdrs = {"Content-Disposition": f'attachment; filename="{avg_id}{"_r18" if adult else ""}.html"'} if download else None
        return FileResponse(fp, media_type="text/html", headers=hdrs)

    def _lab_project() -> str:
        return str(export_studio.load_settings(lab_work(LAB_ID), LAB_ID).get("project") or "")

    # ---- 單張圖出動圖（不屬於任何作品，存在 works/_lab/single/）
    @app.get("/api/lab/single")
    def single_overview():
        data = single_scene.overview(lab_work(LAB_ID))
        data["options"] = single_scene.options()
        return data

    @app.post("/api/lab/single")
    async def single_create(request: Request):
        body = await request.json()
        raw = str(body.get("image_b64") or "")
        try:
            image = base64.b64decode(raw.split(",", 1)[-1], validate=False) if raw else b""
        except ValueError:
            raise single_scene.SingleError("圖片資料不是 base64")
        return single_scene.create(ctx.config, lab_work(LAB_ID), str(body.get("name") or ""), image)

    @app.get("/api/lab/single/file")
    def single_file(path: str):
        return FileResponse(single_scene.file_path(lab_work(LAB_ID), path))

    @app.get("/api/lab/single/{item_id}")
    def single_get(item_id: str):
        return single_scene.load(lab_work(LAB_ID), item_id)

    @app.put("/api/lab/single/{item_id}/mask/{kind}")
    async def single_mask(item_id: str, kind: str, request: Request):
        body = await request.json()
        raw = str(body.get("image_b64") or "")
        if not raw:
            raise single_scene.SingleError("沒有遮罩資料")
        return single_scene.save_mask(ctx.config, lab_work(LAB_ID), item_id, kind, base64.b64decode(raw.split(",", 1)[-1]))

    @app.delete("/api/lab/single/{item_id}/mask/{kind}")
    def single_mask_clear(item_id: str, kind: str):
        return single_scene.clear_mask(ctx.config, lab_work(LAB_ID), item_id, kind)

    @app.post("/api/lab/single/{item_id}/auto-mask")
    async def single_auto_mask(item_id: str):
        work, config_now = lab_work(LAB_ID), ctx.config
        single_scene.load(work, item_id)
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="streaming", asset=f"{item_id}:mask", index=1, total=1, event="start")
            return {"mask_source": single_scene.auto_mask(config_now, work, backend, item_id, should_stop=lambda: j.stop_requested)["mask_source"]}
        return jobs.start(LAB_ID, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    @app.post("/api/lab/single/{item_id}/faces")
    async def single_faces(item_id: str, request: Request):
        body = await request.json()
        work, config_now = lab_work(LAB_ID), ctx.config
        single_scene.load(work, item_id)
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)
        parts = [str(x) for x in body.get("parts") or []]

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="streaming", asset=f"{item_id}:faces", index=1, total=max(1, len(parts)), event="start")
            res = single_scene.generate_faces(config_now, work, backend, item_id, parts, prompt=str(body.get("prompt") or ""),
                                              strength=float(body.get("strength") or 0.5), should_stop=lambda: j.stop_requested)
            return {"generated": res["generated"], "failed": res["failed"]}
        return jobs.start(LAB_ID, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    @app.post("/api/lab/single/{item_id}/build")
    async def single_build(item_id: str, request: Request):
        return single_scene.build(ctx.config, lab_work(LAB_ID), item_id, await request.json())

    @app.get("/api/lab/single/{item_id}/scene")
    def single_scene_html(item_id: str, download: bool = False):
        fp = single_scene.file_path(lab_work(LAB_ID), f"{item_id}/scene.html")
        hdrs = {"Content-Disposition": f'attachment; filename="{item_id}_scene.html"'} if download else None
        return FileResponse(fp, media_type="text/html", headers=hdrs)

    @app.post("/api/lab/single/{item_id}/render")
    async def single_render(item_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        single_scene.load(work, item_id)
        fmt = str(body.get("format") or "mp4")
        seconds = float(body.get("seconds") or 6.0)
        fps = int(body.get("fps") or 24)
        size = str(body.get("size") or "source")
        crf = int(body.get("crf") or 18)
        software_gl = bool(body.get("software_gl"))

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="streaming", asset=f"{item_id}:render:{fmt}", index=1, total=1, event="start")
            return single_scene.render_video(
                config_now, work, item_id,
                fmt=fmt, seconds=seconds, fps=fps, size=size, crf=crf, software_gl=software_gl,
            )

        return jobs.start(LAB_ID, "render", [], "Playwright+ffmpeg", run, save_record(work, config_now)).summary()

    @app.get("/api/lab/single/{item_id}/video")
    def single_video(item_id: str, name: str, download: bool = False):
        fp = single_scene.render_file_path(lab_work(LAB_ID), item_id, name)
        media = {
            ".mp4": "video/mp4",
            ".webm": "video/webm",
            ".gif": "image/gif",
            ".webp": "image/webp",
        }.get(fp.suffix.lower(), "application/octet-stream")
        hdrs = {"Content-Disposition": f'attachment; filename="{item_id}_{fp.name}"'} if download else None
        return FileResponse(fp, media_type=media, headers=hdrs)

    @app.post("/api/lab/single/{item_id}/anim-pack")
    async def single_anim_pack(item_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        return single_scene.export_anim_pack(
            ctx.config, lab_work(LAB_ID), item_id,
            duration_sec=float(body.get("duration_sec") or 5.0),
            fps=int(body.get("fps") or 24),
            loop_back=bool(body.get("loop_back", True)),
            audio_mode=str(body.get("audio_mode") or "off"),
            motion_preset=str(body.get("motion_preset") or "gentle_idle"),
            motion_pace=str(body.get("motion_pace") or "medium"),
            camera_intensity=str(body.get("camera_intensity") or "subtle"),
            motion_note=str(body.get("motion_note") or ""),
            subject_action=str(body.get("subject_action") or ""),
            camera_note=str(body.get("camera_note") or ""),
            sound_note=str(body.get("sound_note") or ""),
            voice_note=str(body.get("voice_note") or ""),
            voice_lang=str(body.get("voice_lang") or "Chinese"),
            voice_style=str(body.get("voice_style") or ""),
            bgm_style=str(body.get("bgm_style") or "none"),
            bgm_tempo=str(body.get("bgm_tempo") or "medium"),
        )

    @app.get("/api/lab/single/{item_id}/anim-pack.zip")
    def single_anim_pack_zip(item_id: str):
        fp = single_scene.anim_pack_zip_path(lab_work(LAB_ID), item_id)
        return FileResponse(
            fp,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{item_id}_minimax_pack.zip"'},
        )

    @app.post("/api/lab/single/{item_id}/minimax")
    async def single_minimax(item_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        single_scene.load(work, item_id)
        duration_sec = float(body.get("duration_sec") or 5.0)
        fps = int(body.get("fps") or 24)
        loop_back = bool(body.get("loop_back", True))
        size = str(body.get("size") or "auto")
        prompt = str(body.get("prompt") or "")
        turbo = bool(body.get("turbo", False))
        raw_steps = body.get("steps")
        steps = int(raw_steps) if raw_steps not in (None, "") else None
        raw_seed = body.get("seed")
        seed = int(raw_seed) if raw_seed not in (None, "") else None
        ref_image_size = str(body.get("ref_image_size") or "match")
        tiled_vae = bool(body.get("tiled_vae", True))
        audio_mode = str(body.get("audio_mode") or "off")
        motion_preset = str(body.get("motion_preset") or "gentle_idle")
        motion_pace = str(body.get("motion_pace") or "medium")
        camera_intensity = str(body.get("camera_intensity") or "subtle")
        motion_note = str(body.get("motion_note") or "")
        subject_action = str(body.get("subject_action") or "")
        camera_note = str(body.get("camera_note") or "")
        sound_note = str(body.get("sound_note") or "")
        voice_note = str(body.get("voice_note") or "")
        voice_lang = str(body.get("voice_lang") or "Chinese")
        voice_style = str(body.get("voice_style") or "")
        bgm_style = str(body.get("bgm_style") or "none")
        bgm_tempo = str(body.get("bgm_tempo") or "medium")
        models = body.get("models") if isinstance(body.get("models"), dict) else None

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="starting", asset=f"{item_id}:minimax", index=1, total=1, event="start")
            return single_scene.generate_minimax_video(
                config_now,
                work,
                item_id,
                duration_sec=duration_sec,
                fps=fps,
                loop_back=loop_back,
                size=size,
                prompt=prompt,
                steps=steps,
                turbo=turbo,
                seed=seed,
                ref_image_size=ref_image_size,
                tiled_vae=tiled_vae,
                audio_mode=audio_mode,
                motion_preset=motion_preset,
                motion_pace=motion_pace,
                camera_intensity=camera_intensity,
                motion_note=motion_note,
                subject_action=subject_action,
                camera_note=camera_note,
                sound_note=sound_note,
                voice_note=voice_note,
                voice_lang=voice_lang,
                voice_style=voice_style,
                bgm_style=bgm_style,
                bgm_tempo=bgm_tempo,
                models=models,
                should_stop=lambda: j.stop_requested,
                on_progress=lambda msg: jobs.update(j, phase="streaming", note=msg),
            )

        return jobs.start(LAB_ID, "minimax", [], "ComfyUI MiniMax H3", run, save_record(work, config_now)).summary()

    @app.get("/api/lab/single/{item_id}/minimax/chain-suggest")
    def single_minimax_chain_suggest(item_id: str, source_video: str = "", energy_arc: str = "auto"):
        work = lab_work(LAB_ID)
        single_scene.load(work, item_id)
        if not str(source_video or "").strip():
            raise single_scene.SingleError("請指定要續接的來源影片（source_video）")
        return single_scene.get_chain_suggestion(work, item_id, source_video, energy_arc=energy_arc)

    @app.post("/api/lab/single/{item_id}/minimax/chain")
    async def single_minimax_chain(item_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        single_scene.load(work, item_id)
        source_video = str(body.get("source_video") or "").strip()
        if not source_video:
            raise single_scene.SingleError("請指定要續接的來源影片（source_video）")
        single_scene.render_file_path(work, item_id, source_video)
        duration_sec = float(body.get("duration_sec") or 5.0)
        fps = int(body.get("fps") or 24)
        size = str(body.get("size") or "auto")
        prompt = str(body.get("prompt") or "")
        turbo = bool(body.get("turbo", True))
        raw_steps = body.get("steps")
        steps = int(raw_steps) if raw_steps not in (None, "") else None
        raw_seed = body.get("seed")
        seed = int(raw_seed) if raw_seed not in (None, "") else None
        ref_image_size = str(body.get("ref_image_size") or "match")
        tiled_vae = bool(body.get("tiled_vae", True))
        audio_mode = str(body.get("audio_mode") or "off")
        motion_preset = str(body.get("motion_preset") or "gentle_idle")
        motion_pace = str(body.get("motion_pace") or "medium")
        camera_intensity = str(body.get("camera_intensity") or "subtle")
        motion_note = str(body.get("motion_note") or "")
        subject_action = str(body.get("subject_action") or "")
        camera_note = str(body.get("camera_note") or "")
        sound_note = str(body.get("sound_note") or "")
        voice_note = str(body.get("voice_note") or "")
        voice_lang = str(body.get("voice_lang") or "Chinese")
        voice_style = str(body.get("voice_style") or "")
        bgm_style = str(body.get("bgm_style") or "none")
        bgm_tempo = str(body.get("bgm_tempo") or "medium")
        anchor_original = bool(body.get("anchor_original", True))
        loop_back = bool(body.get("loop_back", False))
        auto_concat = bool(body.get("auto_concat", True))
        transition = str(body.get("transition") or "cut")
        crossfade_sec = float(body.get("crossfade_sec") if body.get("crossfade_sec") not in (None, "") else 0.3)
        inherit_previous = bool(body.get("inherit_previous", False))
        energy_arc = str(body.get("energy_arc") or "auto")
        models = body.get("models") if isinstance(body.get("models"), dict) else None

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="starting", asset=f"{item_id}:minimax_chain", index=1, total=1, event="start")
            return single_scene.chain_minimax_video(
                config_now,
                work,
                item_id,
                source_video,
                duration_sec=duration_sec,
                fps=fps,
                size=size,
                prompt=prompt,
                steps=steps,
                turbo=turbo,
                seed=seed,
                ref_image_size=ref_image_size,
                tiled_vae=tiled_vae,
                audio_mode=audio_mode,
                motion_preset=motion_preset,
                motion_pace=motion_pace,
                camera_intensity=camera_intensity,
                motion_note=motion_note,
                subject_action=subject_action,
                camera_note=camera_note,
                sound_note=sound_note,
                voice_note=voice_note,
                voice_lang=voice_lang,
                voice_style=voice_style,
                bgm_style=bgm_style,
                bgm_tempo=bgm_tempo,
                anchor_original=anchor_original,
                loop_back=loop_back,
                auto_concat=auto_concat,
                transition=transition,
                crossfade_sec=crossfade_sec,
                inherit_previous=inherit_previous,
                energy_arc=energy_arc,
                models=models,
                should_stop=lambda: j.stop_requested,
                on_progress=lambda msg: jobs.update(j, phase="streaming", note=msg),
            )

        return jobs.start(LAB_ID, "minimax_chain", [], "ComfyUI MiniMax H3 尾幀續接", run, save_record(work, config_now)).summary()

    @app.post("/api/lab/single/{item_id}/videos/concat")
    async def single_videos_concat(item_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        single_scene.load(work, item_id)
        files = body.get("files")
        if not isinstance(files, list) or len(files) < 2:
            raise single_scene.SingleError("請至少勾選 2 段影片才能合併")
        for f in files:
            single_scene.render_file_path(work, item_id, str(f))
        transition = str(body.get("transition") or "cut")
        crossfade_sec = float(body.get("crossfade_sec") if body.get("crossfade_sec") not in (None, "") else 0.3)
        fps = int(body.get("fps") or 24)

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="starting", asset=f"{item_id}:videos_concat", index=1, total=1, event="start")
            return single_scene.concat_renders(
                config_now,
                work,
                item_id,
                [str(f) for f in files],
                transition=transition,
                crossfade_sec=crossfade_sec,
                fps=fps,
                on_progress=lambda msg: jobs.update(j, phase="streaming", note=msg),
            )

        return jobs.start(LAB_ID, "videos_concat", [], "ffmpeg 影片合併", run, save_record(work, config_now)).summary()

    @app.get("/api/runtime/status")
    def runtime_status(force: bool = False):
        return runtime_probe.status(ctx.config, force=force)

    @app.get("/api/runtime/discover")
    def runtime_discover():
        return runtime_probe.discover_local_runtime(ctx.config.project_root)

    @app.post("/api/runtime/llama/start")
    async def runtime_llama_start(request: Request):
        body = await request.json()
        rt_cfg = getattr(ctx.config, "local_runtime", None) or {}
        eng = str(body.get("engine") or "llama")
        model_path = str(body.get("model_path") or "")
        if model_path.lower().endswith(".basalt"):
            eng = "basalt"
        disc = runtime_probe.discover_local_runtime(ctx.config.project_root)
        allowed_bins = {_path_key(v) for v in (disc.get("bins") or {}).values()}
        allowed_bins |= {_path_key(rt_cfg.get("llama_bin")), _path_key(rt_cfg.get("basalt_bin"))}
        allowed_bats = {_path_key(item.get("path")) for item in (disc.get("launchers") or [])}
        bat_path = str(body.get("bat_path") or "").strip()
        if bat_path and _path_key(bat_path) not in allowed_bats:
            raise ValueError("只能啟動自動偵測到的 .bat 啟動器")
        bin_path = str(body.get("bin_path") or "").strip()
        if bin_path and _path_key(bin_path) not in allowed_bins:
            raise ValueError("只能啟動設定檔（local_runtime.llama_bin／basalt_bin）或自動偵測到的執行檔；改過路徑請先按「儲存設定」")
        if not bin_path and not bat_path:
            bin_path = str(rt_cfg.get("basalt_bin" if eng == "basalt" else "llama_bin") or "").strip()
            if not bin_path:
                bin_path = str((disc.get("bins") or {}).get(eng) or "")
        extra_args = str(body.get("extra_args") or "").strip()
        if not extra_args and model_path:
            stem = Path(model_path).stem
            extra_args = str((rt_cfg.get("model_args") or {}).get(stem) or "").strip()
        port = int(body.get("port") or rt_cfg.get("port") or 8080)
        return runtime_probe.start_local_engine(
            engine=eng,
            bin_path=bin_path,
            model_path=model_path,
            bat_path=bat_path,
            port=port,
            extra_args=extra_args,
        )

    @app.post("/api/runtime/llama/stop")
    def runtime_llama_stop():
        rt_cfg = getattr(ctx.config, "local_runtime", None) or {}
        port = int(rt_cfg.get("port") or 8080)
        return runtime_probe.stop_local_engine(port=port, force_port=True)

    @app.post("/api/runtime/vram/release")
    def runtime_vram_release():
        return runtime_probe.release_vram(ctx.config, include_comfy=True)

    @app.post("/api/runtime/comfy/free")
    def runtime_comfy_free():
        return runtime_probe.free_comfy_vram(ctx.config.comfyui_base_url)

    # ---- 建議安裝模型清單與一鍵下載（部位偵測 ONNX 等）
    @app.get("/api/models/recommended")
    def models_recommended():
        return {"items": part_detect.recommended_status(ctx.config.project_root, adult_mode=ctx.config.adult_mode)}

    @app.post("/api/models/recommended/download")
    async def models_recommended_download(request: Request):
        body = await request.json()
        return part_detect.download_recommended(ctx.config, ctx.config.project_root, str(body.get("id") or ""))

    # ---- 視覺實驗室共用基礎畫風預設
    @app.get("/api/lab/styles")
    def lab_styles_list():
        preset, custom = lab_styles.style_from_config(ctx.config)
        return {"presets": lab_styles.STYLE_PRESETS, "default_preset": preset, "custom_tags": custom}

    # ---- 視覺實驗室共用「插入小分鏡（Cut-in）」素材庫
    @app.get("/api/lab/cutins")
    def lab_cutins_list(short_id: str = ""):
        work = lab_work(LAB_ID)
        ov = (short_lab.short_dir(work, short_id) / "cutins") if short_id else None
        return {"items": cutin_lib.list_cutins(work, adult_mode=ctx.config.adult_mode, override_dir=ov)}

    @app.get("/api/lab/cutins/{cutin_id}/image")
    def lab_cutin_image(cutin_id: str, short_id: str = ""):
        work = lab_work(LAB_ID)
        ov = (short_lab.short_dir(work, short_id) / "cutins") if short_id else None
        return FileResponse(cutin_lib.cutin_file(work, cutin_id, override_dir=ov))

    @app.post("/api/lab/cutins/upload")
    async def lab_cutin_upload(request: Request):
        body = await request.json()
        raw_b64 = str(body.get("image_b64") or "")
        if "," in raw_b64:
            raw_b64 = raw_b64.split(",", 1)[1]
        img_bytes = base64.b64decode(raw_b64)
        return cutin_lib.upload_cutin(
            ctx.config, lab_work(LAB_ID),
            cutin_id=str(body.get("id") or body.get("label") or "custom"),
            label=str(body.get("label") or ""),
            image_bytes=img_bytes,
            adult=bool(body.get("adult")),
            pos=str(body.get("pos") or "tr"),
        )

    @app.post("/api/lab/cutins/{cutin_id}/generate")
    async def lab_cutin_generate(cutin_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            short_id = str(body.get("short_id") or "").strip()
            out_dir = (short_lab.short_dir(work, short_id) / "cutins") if short_id else None
            char_tags = str(body.get("char_tags") or "").strip()
            if short_id and not char_tags:
                try:
                    m = short_lab.load(work, short_id)
                    cast = (m.get("plan") or {}).get("cast") or []
                    lead = next((c for c in cast if c.get("gender") == "female"), cast[0] if cast else None)
                    if lead and lead.get("core_tags"):
                        char_tags = str(lead["core_tags"])
                except Exception:
                    pass
            return cutin_lib.generate_cutin(
                config_now, work, backend, cutin_id,
                prompt_override=str(body.get("prompt") or ""),
                style_id=str(body.get("style_preset") or ""),
                char_tags=char_tags,
                out_dir=out_dir,
                should_stop=lambda: j.stop_requested,
            )

        return jobs.start(LAB_ID, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    @app.delete("/api/lab/cutins/{cutin_id}/local")
    def lab_cutin_delete_local(cutin_id: str, short_id: str):
        work = lab_work(LAB_ID)
        fp = short_lab.short_dir(work, short_id) / "cutins" / f"{cutin_lib._safe_id(cutin_id)}.png"
        if fp.is_file():
            ctx.config.assert_writable(fp)
            fp.unlink()
        return {"ok": True}

    @app.post("/api/lab/cutins/batch-generate")
    async def lab_cutins_batch_generate(request: Request):
        body = await request.json()
        ids = [str(x).strip() for x in (body.get("ids") or []) if str(x).strip()]
        if not ids:
            raise StudioError("請至少勾選一個小分鏡項目")
        scope = str(body.get("scope") or "shared").strip().lower()
        short_id = str(body.get("short_id") or "").strip() if scope == "local" else ""
        style_preset = str(body.get("style_preset") or "").strip()
        work, config_now = lab_work(LAB_ID), ctx.config
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            out_dir = (short_lab.short_dir(work, short_id) / "cutins") if short_id else None
            char_tags = ""
            if short_id:
                try:
                    m = short_lab.load(work, short_id)
                    cast = (m.get("plan") or {}).get("cast") or []
                    lead = next((c for c in cast if c.get("gender") == "female"), cast[0] if cast else None)
                    if lead and lead.get("core_tags"):
                        char_tags = str(lead["core_tags"])
                except Exception:
                    pass
            res: dict[str, Any] = {"generated": [], "failed": {}, "stopped": False}
            for idx, cid in enumerate(ids, 1):
                if j.stop_requested:
                    res["stopped"] = True
                    break
                jobs.update(j, phase="streaming", asset=f"cutin:{cid}", index=idx, total=len(ids), event="start")
                try:
                    cutin_lib.generate_cutin(
                        config_now, work, backend, cid,
                        style_id=style_preset,
                        char_tags=char_tags,
                        out_dir=out_dir,
                        should_stop=lambda: j.stop_requested,
                    )
                    res["generated"].append(cid)
                except Exception as exc:
                    res["failed"][cid] = str(exc)
                    j.say(f"{cid}: {exc}")
            if res["stopped"]:
                j.request_stop()
            return res

        return jobs.start(LAB_ID, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    # ---- 單圖動態場景：部位自動偵測（臉／眼／口／胸／下陰／臀，並可自動產生彈性遮罩）
    @app.post("/api/lab/single/{item_id}/detect-parts")
    async def single_detect_parts(item_id: str, request: Request):
        from PIL import Image as _PILImage
        import io as _io
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work = lab_work(LAB_ID)
        d = single_scene.folder(work, item_id)
        src = d / "source.png"
        if not src.is_file():
            raise StudioError("找不到原圖")
        with _PILImage.open(src) as im:
            rgb = im.convert("RGB")
            det = part_detect.detect_parts(rgb, ctx.config.project_root, adult_mode=ctx.config.adult_mode)
            jiggle_saved = False
            if ctx.config.adult_mode and body.get("make_jiggle", True):
                jmask = part_detect.make_jiggle_mask_from_parts(rgb.size, det["parts"])
                if jmask is not None:
                    buf = _io.BytesIO()
                    jmask.save(buf, "PNG")
                    single_scene.save_mask(ctx.config, work, item_id, "jiggle", buf.getvalue())
                    jiggle_saved = True
        # 將偵測到的錨點與部位結果寫回 single.json，重新整理或重開頁面都不會消失
        meta = single_scene.load(work, item_id)
        opts = dict(meta.get("options") or {})
        merged_anchors = {**(opts.get("fx_anchors") or {}), **(det.get("fx_anchors") or {})}
        opts["fx_anchors"] = merged_anchors
        meta["options"] = opts
        meta["detected_parts"] = det.get("parts") or {}
        single_scene._save(ctx.config, work, meta)
        return {**det, "fx_anchors": merged_anchors, "jiggle_saved": jiggle_saved}

    @app.post("/api/lab/single/{item_id}/wd14-tag")
    def single_wd14_tag(item_id: str):
        from PIL import Image as _PILImage
        work = lab_work(LAB_ID)
        src = single_scene.folder(work, item_id) / "source.png"
        if not src.is_file():
            raise StudioError("找不到原圖")
        with _PILImage.open(src) as im:
            res = part_detect.wd14_tag_image(im, ctx.config.project_root)
        meta = single_scene.load(work, item_id)
        meta["prompt"] = res["prompt"]
        single_scene._save(ctx.config, work, meta)
        return res

    @app.post("/api/lab/single/{item_id}/plan-loop")
    async def single_plan_loop(item_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        use_llm = bool(body.get("use_llm"))
        llm = get_llm(str(body.get("executor") or "") or None, stage="avg_plan") if use_llm else None
        return single_scene.plan_loop(
            ctx.config, lab_work(LAB_ID), item_id,
            prompt_text=str(body.get("prompt") or ""),
            llm=llm,
        )

    # ---- 圖文差分 AVG：部位自動偵測（臉／眼／口／胸／下陰／臀，自動寫入 anchors）
    @app.post("/api/lab/avg/{avg_id}/detect-parts")
    @app.post("/api/books/{book_id}/avg/{avg_id}/detect-parts")
    def avg_detect_parts(avg_id: str, book_id: str = LAB_ID):
        from PIL import Image as _PILImage
        work = lab_work(book_id)
        d = avg_lab.folder(work, avg_id)
        src = d / "source.png"
        if not src.is_file():
            raise StudioError("找不到原圖")
        with _PILImage.open(src) as im:
            det = part_detect.detect_parts(im.convert("RGB"), ctx.config.project_root, adult_mode=ctx.config.adult_mode)
        meta = avg_lab.load(work, avg_id)
        plan = meta.get("plan")
        if isinstance(plan, dict):
            existing = {a["id"]: a for a in (plan.get("anchors") or []) if isinstance(a, dict) and a.get("id")}
            for ak, pt in (det.get("fx_anchors") or {}).items():
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    existing[ak] = {"id": ak, "x": float(pt[0]), "y": float(pt[1])}
            plan["anchors"] = list(existing.values())
            avg_lab.update_plan(ctx.config, work, avg_id, {"anchors": plan["anchors"]})
        return det

    # ---- 短篇小說匯入（CS JSON／MD／純文字 → 簡易人物卡＋多幕分鏡 → 多幕 HTML → 一鍵轉路線 A）
    @app.get("/api/lab/short")
    def short_overview():
        return short_lab.overview(lab_work(LAB_ID), adult_mode=ctx.config.adult_mode)

    @app.post("/api/lab/short")
    async def short_create(request: Request):
        body = await request.json()
        return short_lab.create(
            ctx.config, lab_work(LAB_ID),
            title=str(body.get("title") or ""),
            raw_text=str(body.get("raw_text") or ""),
            filename=str(body.get("filename") or ""),
        )

    @app.get("/api/lab/short/file")
    def short_file_route(path: str):
        return FileResponse(short_lab.short_file(lab_work(LAB_ID), path))

    @app.get("/api/lab/short/{short_id}")
    def short_get(short_id: str):
        work = lab_work(LAB_ID)
        meta = short_lab.load(work, short_id)
        meta["videos"] = short_lab.list_videos(work, short_id)
        folder = short_lab.short_dir(work, short_id)
        plan = meta.get("plan")
        if isinstance(plan, dict):
            for sc in plan.get("scenes") or []:
                if isinstance(sc, dict) and sc.get("id"):
                    sc["has_image"] = (folder / f"scene_{sc['id']}.png").is_file()
                    sc["negative_prompt"] = short_lab.compose_scene_negative(sc)
        return meta

    @app.post("/api/lab/short/{short_id}/plan")
    async def short_plan(short_id: str, request: Request):
        body = await request.json()
        use_llm = body.get("use_llm", True) is not False
        llm = get_llm(str(body.get("executor") or "") or None, stage="short_plan") if use_llm else None
        rating = "r18" if (ctx.config.adult_mode and body.get("rating") == "r18") else "all"
        scene_count = int(body.get("scene_count") or 5)
        prompt_engine = str(body.get("prompt_engine") or "").strip().lower() or None
        style_preset = body.get("style_preset")
        res = short_lab.make_plan(
            ctx.config, lab_work(LAB_ID), short_id, llm,
            rating=rating, scene_count=scene_count, prompt_engine=prompt_engine,
            style_preset=str(style_preset).strip() if style_preset is not None else None,
        )
        asp = str(body.get("aspect") or "")
        if asp in ("landscape", "portrait") and res.get("plan"):
            res = short_lab.update_plan(ctx.config, lab_work(LAB_ID), short_id, {"aspect": asp})
        return res

    @app.get("/api/lab/short/{short_id}/markdown")
    def short_markdown(short_id: str):
        meta = short_lab.load(lab_work(LAB_ID), short_id)
        md = short_lab.export_markdown(meta)
        return PlainTextResponse(md, media_type="text/markdown; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="{short_id}_storyboard.md"',
        })

    @app.put("/api/lab/short/{short_id}/plan")
    async def short_plan_edit(short_id: str, request: Request):
        return short_lab.update_plan(ctx.config, lab_work(LAB_ID), short_id, await request.json())

    @app.post("/api/lab/short/{short_id}/images")
    async def short_images(short_id: str, request: Request):
        body = await request.json()
        ids = [str(x) for x in (body.get("ids") or [])] or None
        work, config_now = lab_work(LAB_ID), ctx.config
        short_lab.load(work, short_id)
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            def progress(index: int, total: int, sid: str) -> None:
                jobs.update(j, phase="streaming", asset=f"{short_id}:{sid}", index=index, total=total, event="start")
            res = short_lab.generate_images(config_now, work, backend, short_id, ids, should_stop=lambda: j.stop_requested, progress=progress)
            for name, message in res["failed"].items():
                j.say(f"{name}: {message}")
            if res["stopped"]:
                j.request_stop()
            return res
        return jobs.start(LAB_ID, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    @app.post("/api/lab/short/{short_id}/to-avg/{scene_id}")
    def short_to_avg(short_id: str, scene_id: str):
        return short_lab.send_scene_to_avg(ctx.config, lab_work(LAB_ID), short_id, scene_id)

    @app.post("/api/lab/short/{short_id}/scene/{scene_id}/image/upload")
    async def short_scene_image_upload(short_id: str, scene_id: str, request: Request):
        raw_ctype = request.headers.get("content-type") or ""
        ctype = raw_ctype.lower()
        filename = ""
        if ctype.startswith("multipart/form-data"):
            from email import policy as email_policy
            from email.parser import BytesParser

            raw_body = await request.body()
            msg = BytesParser(policy=email_policy.default).parsebytes(
                f"Content-Type: {raw_ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1") + raw_body
            )
            data = b""
            if msg.is_multipart():
                for part in msg.iter_parts():
                    fname = part.get_filename()
                    field = part.get_param("name", header="content-disposition")
                    if fname or field in ("file", "image"):
                        filename = str(fname or "")
                        data = part.get_payload(decode=True) or b""
                        break
            if not data:
                raise short_lab.ShortError("未收到上傳的圖片檔案")
        else:
            body = await request.json()
            filename = str(body.get("filename") or "")
            raw = str(body.get("image_b64") or body.get("data_b64") or "")
            if not raw:
                raise short_lab.ShortError("沒有圖片資料")
            if "," in raw:
                raw = raw.split(",", 1)[1]
            try:
                data = base64.b64decode(raw, validate=False)
            except ValueError as exc:
                raise short_lab.ShortError("圖片資料不是合法的 base64") from exc
        return short_lab.replace_scene_image(ctx.config, lab_work(LAB_ID), short_id, scene_id, data, filename=filename)

    @app.post("/api/lab/short/{short_id}/scene/{scene_id}/send-single")
    def short_scene_send_single(short_id: str, scene_id: str):
        return short_lab.send_scene_to_single(ctx.config, lab_work(LAB_ID), short_id, scene_id)

    @app.post("/api/lab/single/{item_id}/push-to-short")
    async def single_push_to_short(item_id: str, request: Request):
        try:
            body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        except ValueError:
            body = {}
        work = lab_work(LAB_ID)
        meta = single_scene.load(work, item_id)
        origin = meta.get("origin")
        if not isinstance(origin, dict) or not origin.get("short_id") or not origin.get("scene_id"):
            raise single_scene.SingleError("此單張動態專案沒有來源短篇資訊（origin），無法回填")
        clip = str((body or {}).get("clip") or "").strip()
        if clip:
            mp4_path = single_scene.render_file_path(work, item_id, clip)
        else:
            renders = meta.get("renders") or []
            chosen = next((r for r in renders if r.get("format") == "mp4"), None) or next(
                (r for r in renders if r.get("format") in single_scene.VIDEO_CHAIN_FORMATS), None
            )
            if not chosen:
                raise single_scene.SingleError("尚未產出可回填的 MP4 影片，請先在 ④ 產出影片")
            mp4_path = single_scene.render_file_path(work, item_id, str(chosen["name"]))
        return short_lab.import_scene_video_from_single(
            ctx.config,
            work,
            str(origin["short_id"]),
            str(origin["scene_id"]),
            mp4_path,
            single_id=item_id,
            clip_name=mp4_path.name,
        )

    @app.post("/api/lab/short/{short_id}/detect-parts")
    async def short_detect_parts(short_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        ids = [str(x) for x in (body.get("ids") or [])] or None
        return short_lab.detect_scene_parts(ctx.config, lab_work(LAB_ID), short_id, ids)

    @app.put("/api/lab/short/{short_id}/scene/{scene_id}/anchors")
    async def short_scene_anchors(short_id: str, scene_id: str, request: Request):
        body = await request.json()
        return short_lab.update_scene_anchors(ctx.config, lab_work(LAB_ID), short_id, scene_id, body.get("fx_anchors") or {})

    @app.put("/api/lab/short/{short_id}/scene/{scene_id}/prompt")
    async def short_scene_prompt(short_id: str, scene_id: str, request: Request):
        body = await request.json()
        return short_lab.update_scene_prompt(
            ctx.config, lab_work(LAB_ID), short_id, scene_id,
            prompt=body.get("prompt"),
            clothing_state=body.get("clothing_state"),
        )

    @app.post("/api/lab/short/{short_id}/build")
    def short_build(short_id: str):
        return short_lab.build_html(ctx.config, lab_work(LAB_ID), short_id)

    @app.get("/api/lab/short/{short_id}/html")
    def short_html(short_id: str, adult: bool = False, download: bool = False):
        if adult and not ctx.config.adult_mode:
            raise short_lab.ShortError("目前為一般向模式（SFW），請先到「設定 → 一般與路徑」啟用成人向內容")
        fp = short_lab.html_file(lab_work(LAB_ID), short_id, adult)
        hdrs = {"Content-Disposition": f'attachment; filename="{short_id}{"_r18" if adult else "_preview"}.html"'} if download else None
        return FileResponse(fp, media_type="text/html", headers=hdrs)

    @app.post("/api/lab/short/{short_id}/promote")
    async def short_promote(short_id: str, request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = {}
        return short_lab.promote_to_book(ctx.config, lab_work(LAB_ID), short_id, book_id=str((body or {}).get("book_id") or "") or None)

    @app.post("/api/lab/short/{short_id}/export-renpy")
    async def short_export_renpy(short_id: str, request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = {}
        return short_lab.export_renpy_short(
            ctx.config, lab_work(LAB_ID), short_id,
            project_dir=str((body or {}).get("project") or "").strip() or None,
        )

    @app.post("/api/lab/short/{short_id}/scene/{scene_id}/video-config")
    async def short_scene_video_config(short_id: str, scene_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        return short_lab.save_scene_video_config(ctx.config, lab_work(LAB_ID), short_id, scene_id, body or {})

    @app.get("/api/lab/short/{short_id}/scene/{scene_id}/video-suggest")
    def short_scene_video_suggest(short_id: str, scene_id: str):
        meta = short_lab.load(lab_work(LAB_ID), short_id)
        plan = meta.get("plan") or {}
        sc = next((x for x in plan.get("scenes") or [] if x["id"] == scene_id), None)
        if sc is None:
            raise short_lab.ShortError("找不到幕次：%s" % scene_id)
        return {"scene_id": scene_id, "suggestion": short_lab.suggest_scene_motion(sc)}

    @app.post("/api/lab/short/{short_id}/scene/{scene_id}/video-extend")
    async def short_scene_video_extend(short_id: str, scene_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        short_lab.load(work, short_id)
        mode = str(body.get("mode") or "pingpong").strip().lower()
        raw_target = body.get("target_sec")
        target_sec = float(raw_target) if raw_target not in (None, "") else None
        raw_pad = body.get("pad_sec")
        pad_sec = float(raw_pad) if raw_pad not in (None, "") else 0.5
        voice_wav = str(body.get("voice_wav") or "").strip() or None
        reuse_voice = bool(body.get("reuse_voice"))

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="starting", asset=f"{short_id}:{scene_id}:extend", index=1, total=1, event="start")
            return short_lab.extend_scene_video(
                config_now,
                work,
                short_id,
                scene_id,
                mode=mode,
                target_sec=target_sec,
                voice_wav=voice_wav,
                pad_sec=pad_sec,
                reuse_voice=reuse_voice,
                on_progress=lambda msg: jobs.update(j, phase="streaming", note=msg),
            )

        return jobs.start(LAB_ID, "short_video_extend", [], f"延展 {scene_id} 影片（{mode}）", run, save_record(work, config_now)).summary()

    @app.get("/api/lab/short/tts-models")
    def short_tts_models():
        return {"models": sherpa_tts.list_models(), "default": sherpa_tts.DEFAULT_MODEL_DIR.name}

    @app.post("/api/lab/short/{short_id}/scene/{scene_id}/video-tts-extend")
    async def short_scene_video_tts_extend(short_id: str, scene_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        short_lab.load(work, short_id)
        engine = str(body.get("engine") or "cosyvoice3").strip().lower()
        mode = str(body.get("mode") or "pingpong").strip().lower()
        speaker_id = int(body.get("speaker_id") or 0)
        speed = float(body.get("speed") if body.get("speed") not in (None, "") else 1.0)
        raw_model = str(body.get("model") or "").strip()
        model_dir = (sherpa_tts.MODELS_ROOT / raw_model) if raw_model else None
        raw_pad = body.get("pad_sec")
        pad_sec = float(raw_pad) if raw_pad not in (None, "") else 0.5
        raw_gap = body.get("gap_sec")
        gap_sec = float(raw_gap) if raw_gap not in (None, "") else 0.35

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="starting", asset=f"{short_id}:{scene_id}:tts_extend", index=1, total=1, event="start")
            return short_lab.generate_scene_tts_and_extend(
                config_now,
                work,
                short_id,
                scene_id,
                engine=engine,
                speaker_id=speaker_id,
                speed=speed,
                model_dir=model_dir,
                mode=mode,
                pad_sec=pad_sec,
                gap_sec=gap_sec,
                should_stop=lambda: j.stop_requested,
                on_progress=lambda msg: jobs.update(j, phase="streaming", note=msg),
            )

        return jobs.start(LAB_ID, "short_tts_extend", [], f"生成 {scene_id} 語音並延展混音（{engine}）", run, save_record(work, config_now)).summary()

    @app.post("/api/lab/short/{short_id}/videos/tts-extend-all")
    async def short_videos_tts_extend_all(short_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        short_lab.load(work, short_id)
        engine = str(body.get("engine") or "cosyvoice3").strip().lower()
        mode = str(body.get("mode") or "pingpong").strip().lower()
        speed = float(body.get("speed") if body.get("speed") not in (None, "") else 1.0)
        pad_sec = float(body.get("pad_sec") if body.get("pad_sec") not in (None, "") else 0.5)
        gap_sec = float(body.get("gap_sec") if body.get("gap_sec") not in (None, "") else 0.35)
        force = bool(body.get("force"))

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="starting", asset=f"{short_id}:tts_extend_all", index=1, total=1, event="start")
            return short_lab.generate_all_scenes_tts_and_extend(
                config_now,
                work,
                short_id,
                engine=engine,
                speed=speed,
                mode=mode,
                pad_sec=pad_sec,
                gap_sec=gap_sec,
                force=force,
                should_stop=lambda: j.stop_requested,
                on_progress=lambda msg: jobs.update(j, phase="streaming", note=msg),
            )

        return jobs.start(LAB_ID, "short_tts_extend_all", [], f"一鍵全篇語音生成（{engine}）", run, save_record(work, config_now)).summary()

    @app.get("/api/lab/short/{short_id}/scene/{scene_id}/voice-lines")
    def short_scene_voice_lines(short_id: str, scene_id: str):
        return short_lab.list_scene_voice_lines(lab_work(LAB_ID), short_id, scene_id)

    @app.get("/api/lab/short/{short_id}/scene/{scene_id}/voice-line/file")
    def short_scene_voice_line_file(short_id: str, scene_id: str, index: int):
        work = lab_work(LAB_ID)
        target = short_lab.short_dir(work, short_id) / short_lab.VIDEOS_DIR / "lines" / f"scene_{scene_id}_{int(index):02d}.wav"
        if not target.is_file():
            raise StudioError(f"找不到第 {index} 句快取音檔")
        return FileResponse(target, media_type="audio/wav")

    @app.post("/api/lab/short/{short_id}/scene/{scene_id}/voice-line/regenerate")
    async def short_scene_voice_line_regen(short_id: str, scene_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        short_lab.load(work, short_id)
        line_index = int(body.get("index") or 0)
        mode = str(body.get("mode") or "pingpong").strip().lower()
        speed = float(body["speed"]) if body.get("speed") not in (None, "") else None
        pad_sec = float(body.get("pad_sec") if body.get("pad_sec") not in (None, "") else 0.5)
        gap_sec = float(body.get("gap_sec") if body.get("gap_sec") not in (None, "") else 0.35)

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="starting", asset=f"{short_id}:{scene_id}:line_{line_index}", index=1, total=1, event="start")
            return short_lab.regenerate_scene_voice_line(
                config_now,
                work,
                short_id,
                scene_id,
                line_index,
                mode=mode,
                pad_sec=pad_sec,
                gap_sec=gap_sec,
                speed=speed,
                should_stop=lambda: j.stop_requested,
                on_progress=lambda msg: jobs.update(j, phase="streaming", note=msg),
            )

        return jobs.start(LAB_ID, "short_tts_line_regen", [], f"重算 {scene_id} 第 {line_index} 句語音", run, save_record(work, config_now)).summary()

    @app.get("/api/lab/short/{short_id}/voice-refs")
    def short_voice_refs_list(short_id: str):
        return {"items": short_lab.list_voice_refs(lab_work(LAB_ID), short_id)}

    @app.get("/api/lab/short/{short_id}/voice-roster")
    def short_voice_roster(short_id: str):
        return short_lab.build_voice_roster(lab_work(LAB_ID), short_id)

    @app.post("/api/lab/short/{short_id}/voice-cast")
    async def short_voice_cast_save(short_id: str, request: Request):
        body = await request.json()
        return short_lab.save_voice_cast(
            ctx.config, lab_work(LAB_ID), short_id, body.get("cast") or body.get("voice_cast") or {},
        )

    @app.get("/api/lab/short/{short_id}/voice-ref/file")
    def short_voice_ref_file(short_id: str, name: str):
        fp = short_lab.voice_ref_file_path(lab_work(LAB_ID), short_id, name)
        media = {".wav": "audio/wav", ".ogg": "audio/ogg", ".flac": "audio/flac", ".mp3": "audio/mpeg", ".m4a": "audio/mp4"}.get(fp.suffix.lower(), "application/octet-stream")
        return FileResponse(fp, media_type=media)

    @app.post("/api/lab/short/{short_id}/voice-ref/upload")
    async def short_voice_ref_upload(short_id: str, request: Request):
        body = await request.json()
        raw_b64 = str(body.get("data_b64") or "")
        if "," in raw_b64:
            raw_b64 = raw_b64.split(",", 1)[1]
        data = base64.b64decode(raw_b64)
        return short_lab.save_voice_ref(
            ctx.config, lab_work(LAB_ID), short_id,
            speaker=str(body.get("speaker") or ""),
            filename=str(body.get("filename") or "ref.flac"),
            data=data,
            shared=bool(body.get("shared", True)),
        )

    @app.post("/api/lab/short/{short_id}/voice-ref/sherpa-sample")
    async def short_voice_ref_sherpa_sample(short_id: str, request: Request):
        """比照 VN 試聽功能：用本機 Sherpa-TTS (0 VRAM) 即時生成範例 .wav 供試聽，選擇性直接存進共用參考音庫。"""
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        text = str(body.get("text") or "").strip()
        if not text:
            raise StudioError("請輸入試聽文字")
        try:
            speaker_id = max(0, int(body.get("speaker_id") or 0))
            speed = max(0.5, min(2.0, float(body.get("speed") if body.get("speed") not in (None, "") else 1.0)))
            raw_model = str(body.get("model") or "").strip()
            model_dir = (sherpa_tts.MODELS_ROOT / raw_model) if raw_model else None
            wav = sherpa_tts.SherpaTts(model_dir).wav_bytes(text, speaker_id=speaker_id, speed=speed)
        except (TypeError, ValueError, sherpa_tts.SherpaTtsError) as exc:
            raise StudioError(f"Sherpa 範例語音失敗：{exc}") from exc
        resp: dict[str, Any] = {
            "audio": "data:audio/wav;base64," + base64.b64encode(wav).decode("ascii"),
            "speaker_id": speaker_id,
            "speed": speed,
        }
        if bool(body.get("save")):
            short_tag = (raw_model or sherpa_tts.DEFAULT_MODEL_DIR.name).replace("vits-zh-hf-", "").replace("vits-", "")
            label = str(body.get("label") or "").strip() or f"{short_tag}_{speaker_id}"
            resp["saved"] = short_lab.save_voice_ref(
                ctx.config, lab_work(LAB_ID), short_id,
                speaker=label,
                filename=f"{label}.wav",
                data=wav,
                shared=True,
            )
        return resp

    @app.get("/api/lab/short/{short_id}/audio")
    def short_audio_file(short_id: str, name: str, download: bool = False):
        fp = short_lab.audio_file_path(lab_work(LAB_ID), short_id, name)
        media = {".wav": "audio/wav", ".ogg": "audio/ogg", ".flac": "audio/flac", ".mp3": "audio/mpeg"}.get(fp.suffix.lower(), "application/octet-stream")
        hdrs = {"Content-Disposition": f'attachment; filename="{short_id}_{fp.name}"'} if download else None
        return FileResponse(fp, media_type=media, headers=hdrs)

    @app.post("/api/lab/short/{short_id}/videos/generate")
    async def short_videos_generate(short_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        short_lab.load(work, short_id)
        raw_ids = body.get("scene_ids") or body.get("ids")
        scene_ids = [str(x) for x in raw_ids if str(x).strip()] if isinstance(raw_ids, list) else None
        fps = int(body.get("fps") or 24)
        turbo = bool(body.get("turbo", True))
        tiled_vae = bool(body.get("tiled_vae", True))
        raw_steps = body.get("steps")
        steps = int(raw_steps) if raw_steps not in (None, "") else None
        force = bool(body.get("force", False))
        models = body.get("models") if isinstance(body.get("models"), dict) else None

        def run(j: Any) -> dict[str, Any]:
            def on_prog(index: int, total: int, sid: str, note: str) -> None:
                jobs.update(j, phase="streaming", asset=f"{short_id}:{sid}", index=index, total=total, note=note, event="start")

            res = short_lab.generate_scene_videos(
                config_now,
                work,
                short_id,
                scene_ids or None,
                fps=fps,
                turbo=turbo,
                tiled_vae=tiled_vae,
                steps=steps,
                force=force,
                models=models,
                should_stop=lambda: j.stop_requested,
                on_progress=on_prog,
            )
            for name, message in res["failed"].items():
                j.say(f"{name}: {message}")
            if res["stopped"]:
                j.request_stop()
            return res

        return jobs.start(LAB_ID, "short_video", [], "ComfyUI MiniMax H3 多幕動態", run, save_record(work, config_now)).summary()

    @app.post("/api/lab/short/{short_id}/bgm/upload")
    async def short_bgm_upload(short_id: str, request: Request):
        body = await request.json()
        work, config_now = lab_work(LAB_ID), ctx.config
        short_lab.load(work, short_id)
        raw_name = str(body.get("filename") or "bgm.mp3").strip()
        ext = Path(raw_name).suffix.lower()
        if ext not in (".mp3", ".wav", ".ogg", ".flac", ".m4a"):
            raise short_lab.ShortError(f"不支援的 BGM 格式：{ext or '(無副檔名)'}")
        raw_b64 = str(body.get("data_b64") or "")
        if "," in raw_b64:
            raw_b64 = raw_b64.split(",", 1)[1]
        data = base64.b64decode(raw_b64)
        out_name = f"bgm_{int(time.time())}{ext}"
        out_path = short_lab.short_dir(work, short_id) / short_lab.VIDEOS_DIR / out_name
        art_gen._write_bytes(config_now, out_path, data)
        return {"name": out_name, "original": raw_name, "size_kb": max(1, round(len(data) / 1024))}

    @app.post("/api/lab/short/{short_id}/videos/concat")
    async def short_videos_concat(short_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work, config_now = lab_work(LAB_ID), ctx.config
        short_lab.load(work, short_id)
        raw_ids = body.get("scene_ids")
        scene_ids = [str(x) for x in raw_ids if str(x).strip()] if isinstance(raw_ids, list) else None
        transition = str(body.get("transition") or "crossfade")
        crossfade_sec = float(body.get("crossfade_sec") if body.get("crossfade_sec") not in (None, "") else 0.35)
        target_size = str(body.get("target_size") or "auto")
        fps = int(body.get("fps") or 24)
        bgm_name = str(body.get("bgm_name") or "").strip()
        bgm_path = None
        if bgm_name:
            if "/" in bgm_name or "\\" in bgm_name or ".." in bgm_name:
                raise short_lab.ShortError("不合法的 BGM 檔名")
            cand = short_lab.short_dir(work, short_id) / short_lab.VIDEOS_DIR / bgm_name
            if not cand.is_file():
                raise short_lab.ShortError(f"找不到 BGM 檔案：{bgm_name}")
            bgm_path = cand
        bgm_volume = float(body.get("bgm_volume") if body.get("bgm_volume") not in (None, "") else 0.25)

        def run(j: Any) -> dict[str, Any]:
            jobs.update(j, phase="starting", asset=f"{short_id}:videos_concat", index=1, total=1, event="start")
            return short_lab.concat_short_video(
                config_now,
                work,
                short_id,
                scene_ids=scene_ids or None,
                transition=transition,
                crossfade_sec=crossfade_sec,
                target_size=target_size,
                fps=fps,
                bgm_audio=bgm_path,
                bgm_volume=bgm_volume,
                on_progress=lambda msg: jobs.update(j, phase="streaming", note=msg),
            )

        return jobs.start(LAB_ID, "short_concat", [], "ffmpeg 短篇串接", run, save_record(work, config_now)).summary()

    @app.get("/api/lab/short/{short_id}/video")
    def short_video_file(short_id: str, name: str, download: bool = False):
        fp = short_lab.video_file_path(lab_work(LAB_ID), short_id, name)
        media = {".mp4": "video/mp4", ".webm": "video/webm"}.get(fp.suffix.lower(), "application/octet-stream")
        hdrs = {"Content-Disposition": f'attachment; filename="{short_id}_{fp.name}"'} if download else None
        return FileResponse(fp, media_type=media, headers=hdrs)


    # ---- 外觀（外型卡、頭像、畫風庫、wildcard）
    def wild_library() -> dict[str, list[str]]:
        return art_cards_studio.load_wildcards(wild_dir)[0]

    @app.get("/api/books/{book_id}/art/cards")
    def cards_list(book_id: str):
        lib = ctx.studio.library_dir(book_id)
        data = art_cards_studio.overview(art_work(book_id), lib, book_lang(book_id))
        data["has_library"] = lib is not None
        return data

    @app.post("/api/books/{book_id}/art/cards/sync-library")
    async def cards_sync_library(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        report = ctx.studio.sync_library_visual_cards(book_id, overwrite=bool(body.get("overwrite")))
        try:
            art_gen.refresh_manifest(ctx.config, art_work(book_id), book_id, book_lang(book_id))
        except art_gen.ArtGenError:
            pass
        return report

    @app.put("/api/books/{book_id}/art/cards/{char_id}")
    async def cards_save(book_id: str, char_id: str, request: Request):
        work = art_work(book_id)
        card = art_cards.save_card(ctx.config.assert_writable, work, char_id, await request.json())
        try:  # 勾選的頭像表情要在素材清單裡有對應的列；還沒標註場景時不能掃描，略過即可
            art_gen.refresh_manifest(ctx.config, work, book_id, book_lang(book_id))
        except art_gen.ArtGenError:
            pass
        return card

    @app.get("/api/books/{book_id}/art/cards/{char_id}/check")
    def cards_check(book_id: str, char_id: str):
        return comic.appearance_card_check(book_id, char_id, ctx.config)

    @app.post("/api/books/{book_id}/art/cards/roll")
    async def cards_roll(book_id: str, request: Request):
        body = await request.json()
        work = art_work(book_id)
        card, warnings = art_cards.roll_card(body.get("card") or {}, wild_library(), art_cards.load_enabled(work))
        return {"card": card, "warnings": warnings}

    @app.post("/api/books/{book_id}/art/cards/generate")
    async def cards_generate(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work = art_work(book_id)
        config_now = ctx.config
        lang = book_lang(book_id)
        char_id = str(body.get("char_id") or "")
        headshot, sprite = bool(body.get("headshot")), bool(body.get("sprite"))
        candidates = int(body.get("candidates") or 1)
        if not char_id:
            raise StudioError("沒有選角色")
        if not (headshot or sprite):
            raise StudioError("頭像與立繪至少要勾一個")
        if not 1 <= candidates <= 16:
            raise StudioError("張數必須在 1 到 16 之間")
        wild, enabled = wild_library(), art_cards.load_enabled(work)
        backend = comfy_factory() if comfy_factory else art_gen.VendorBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            def progress(event: dict[str, Any]) -> None:
                jobs.update(j, phase="streaming", asset=event.get("asset_id") or event.get("char_id"), index=event["index"],
                            total=event["total"], n=event.get("n"), of=event.get("of"), event=event["event"])
            result = art_cards_studio.run_cards_generation(
                config_now, work, backend, book_id=book_id, lang=lang, char_id=char_id, headshot=headshot, sprite=sprite,
                candidates=candidates, wild=wild, enabled=enabled, should_stop=lambda: j.stop_requested,
                on_progress=progress, log=j.say)
            if result.get("stopped"):
                j.request_stop()
            return result

        return jobs.start(book_id, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    @app.post("/api/books/{book_id}/art/cards/{char_id}/draft")
    async def cards_draft(book_id: str, char_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        executor = str(body.get("executor") or "").strip() or None
        try:
            llm = get_llm(executor, stage="art_draft")
        except LlmError as exc:
            raise StudioError(str(exc)) from exc
        work = art_work(book_id)
        try:
            return art_cards_studio.draft(work, ctx.studio.library_dir(book_id), book_lang(book_id), char_id, wild_library(),
                                          art_cards.load_enabled(work), llm)
        except LlmError as exc:
            raise StudioError(str(exc)) from exc

    @app.get("/api/books/{book_id}/art/wildcards")
    def wildcards_list(book_id: str):
        library, warnings = art_cards_studio.load_wildcards(wild_dir)
        return {"wildcards": art_cards.wildcard_overview(library, art_cards.load_enabled(art_work(book_id))), "warnings": warnings}

    @app.put("/api/books/{book_id}/art/wildcards/enabled")
    async def wildcards_enable(book_id: str, request: Request):
        names = [str(x) for x in (await request.json()).get("names") or []]
        library = wild_library()
        enabled = art_cards.save_enabled(ctx.config.assert_writable, art_work(book_id), names, library)
        return {"enabled": enabled, "wildcards": art_cards.wildcard_overview(library, enabled)}

    @app.get("/api/books/{book_id}/art/styles")
    def styles_list(book_id: str):
        return {"styles": art_cards_studio.load_catalog(ctx.config.project_root),
                "current": art_cards.style_state(art_work(book_id))["style_id"]}

    @app.post("/api/books/{book_id}/art/styles/import")
    async def styles_import(book_id: str, request: Request):
        path = str((await request.json()).get("path", "")).strip().strip('"')
        if not path.lower().endswith(art_cards_studio.XLSX_SUFFIXES):
            raise StudioError("只能匯入 .xlsx 畫風表")
        count = art_cards.import_styles(ctx.config.assert_writable, path, art_cards_studio.catalog_path(ctx.config.project_root))
        return {"count": count}

    @app.post("/api/books/{book_id}/art/styles/upload")
    async def styles_upload(book_id: str, request: Request):
        """上傳畫風表：請求本體就是 .xlsx 檔案內容，檔名在 ``X-Filename`` 標頭。

        大小上限走 fekit 的 ``save_upload``：先看 ``Content-Length``，再邊收邊算，
        超標回 413 而不是把整個本體讀進記憶體（計畫 §10.1）。
        """
        folder = ctx.config.assert_writable(ctx.config.project_root / "config")
        folder.mkdir(parents=True, exist_ok=True)
        saved = await save_upload(request, folder, max_bytes=STYLES_MAX_BYTES, exts=art_cards_studio.XLSX_SUFFIXES)
        try:
            count = art_cards.import_styles(ctx.config.assert_writable, saved.path, art_cards_studio.catalog_path(ctx.config.project_root))
        except zipfile.BadZipFile as exc:
            raise StudioError("這不是有效的 xlsx 檔案") from exc
        finally:
            saved.path.unlink(missing_ok=True)
        return {"count": count}

    @app.post("/api/books/{book_id}/art/candidates/delete")
    async def art_candidates_delete(book_id: str, request: Request):
        body = await request.json()
        asset_id = str(body.get("asset_id", ""))
        work = art_work(book_id)
        manifest = art_gen.load_manifest(work)
        asset = next((a for a in (manifest or {}).get("assets", []) if a["asset_id"] == asset_id), None)
        if asset is None or asset["kind"] not in art_gen.GEN_KINDS:
            raise StudioError(f"找不到素材：{asset_id}")
        protect = [c["name"] for c in art_studio.candidates_with_selected(work, asset) if c["selected"]]
        try:
            result = candidate_files.delete_candidates(ctx.config.assert_writable, art_gen.candidate_dir(work, asset_id),
                                                       [str(n) for n in body.get("names") or []], protect)
        except ValueError as exc:
            raise StudioError(str(exc)) from exc
        if asset["status"] == "generated" and not art_gen.list_candidates(work, asset_id):
            art_gen.set_status(ctx.config, work, asset_id, "planned")  # 全刪光 → 回到「規劃中」
        return result

    @app.post("/api/books/{book_id}/art/styles/apply")
    async def styles_apply(book_id: str, request: Request):
        style_id = str((await request.json()).get("style_id", ""))
        return art_cards.apply_style(ctx.config.assert_writable, art_work(book_id), art_cards_studio.load_catalog(ctx.config.project_root), style_id)

    @app.post("/api/books/{book_id}/art/styles/clear")
    def styles_clear(book_id: str):
        return art_cards.clear_style(ctx.config.assert_writable, art_work(book_id))

    @app.get("/api/books/{book_id}/art/candidates/{asset_id}")
    def art_candidates(book_id: str, asset_id: str):
        return {"candidates": art_gen.list_candidates(art_work(book_id), asset_id)}

    @app.post("/api/books/{book_id}/art/select")
    async def art_select(book_id: str, request: Request):
        body = await request.json()
        return art_gen.select_candidate(ctx.config, art_work(book_id), str(body.get("asset_id", "")), str(body.get("name", "")))

    # ---- 音樂（BGM／環境音：YuE2）
    @app.get("/api/books/{book_id}/art/audio")
    def audio_overview(book_id: str):
        return audio_gen.overview(art_work(book_id))

    @app.get("/api/books/{book_id}/art/audio/file")
    def audio_file(book_id: str, path: str):
        return FileResponse(audio_gen.audio_file(art_work(book_id), path))

    @app.put("/api/books/{book_id}/art/audio/{asset_id}/prompt")
    async def audio_save_prompt(book_id: str, asset_id: str, request: Request):
        body = await request.json()
        audio_gen.save_prompt(ctx.config, art_work(book_id), asset_id, str(body.get("style", "")).strip(), str(body.get("lyrics", "")).strip())
        return {"ok": True}

    @app.post("/api/books/{book_id}/art/audio/{asset_id}/draft")
    async def audio_draft(book_id: str, asset_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        try:
            llm = get_llm(str(body.get("executor") or "").strip() or None, stage="art_draft")
            fields, warnings = audio_gen.draft_prompt(ctx.config, art_work(book_id), asset_id, llm)
        except LlmError as exc:
            raise StudioError(str(exc)) from exc
        return {"prompt": fields, "warnings": warnings}

    @app.post("/api/books/{book_id}/art/audio/generate")
    async def audio_generate(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work = art_work(book_id)
        config_now = ctx.config
        only = [str(x) for x in body["only"]] if body.get("only") else None
        candidates = int(body.get("candidates") or 1)
        regenerate = bool(body.get("regenerate"))
        backend = audio_backend_factory() if audio_backend_factory else audio_gen.VendorAudioBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            def progress(event: dict[str, Any]) -> None:
                jobs.update(j, phase="streaming", asset=event["asset_id"], index=event["index"], total=event["total"],
                            n=event.get("n"), of=event.get("of"), event=event["event"])
            report = audio_gen.generate(config_now, work, backend, candidates=candidates, only=only, regenerate=regenerate,
                                        should_stop=lambda: j.stop_requested, progress=progress)
            for asset_id, reason in report.failed.items():
                j.say(f"failed: {asset_id}: {reason}")
            if report.stopped:
                j.request_stop()
            return {"generated": report.generated, "skipped": report.skipped, "failed": report.failed, "stopped": report.stopped}

        return jobs.start(book_id, ART_JOB_KIND, [], "ComfyUI", run, save_record(work, config_now)).summary()

    @app.post("/api/books/{book_id}/art/audio/select")
    async def audio_select(book_id: str, request: Request):
        body = await request.json()
        return audio_gen.select_candidate(ctx.config, art_work(book_id), str(body.get("asset_id", "")), str(body.get("name", "")),
                                          runner=audio_runner or audio_gen.run_ffmpeg, loop=bool(body.get("loop", True)))

    @app.post("/api/books/{book_id}/art/audio/scan")
    def audio_scan_route(book_id: str):
        return audio_gen.scan(ctx.config, art_work(book_id))

    # ---- 語音（MOSS-TTS：聲線設定、逐句生成、VoiceMap）
    def tts_cast_doc(work: Path) -> dict[str, Any] | None:
        path = work / "cast.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def tts_chapters(work: Path, body: dict[str, Any]) -> list[int]:
        chosen = body.get("chapters")
        if chosen:
            return sorted({int(x) for x in chosen})
        return sorted({voice_lines.chapter_number(str(doc.get("chapter_id") or ""))
                       for doc in voice_lines.load_scene_docs(work)})

    def start_tts(book_id: str, body: dict[str, Any]) -> dict[str, Any]:
        work = art_work(book_id)
        chapters = tts_chapters(work, body)
        if not chapters:
            raise StudioError("這本書還沒有 scene graph，先標註章節")
        doc = voice_lines.load_cast_voice(work)
        if doc is None:
            raise StudioError("還沒有 voice/cast_voice.json，先替角色設定聲線")
        errors = voice_lines.validate_cast_voice(doc, work, tts_cast_doc(work))
        if errors:
            raise StudioError("cast_voice.json 有問題：\n" + "\n".join(errors))
        only = [str(x) for x in body["only"]] if body.get("only") else None
        regenerate = bool(body.get("regenerate"))
        design_only = bool(body.get("design_only"))
        config_now = ctx.config
        backend = tts_backend_factory() if tts_backend_factory else voice_gen.VendorTtsBackend(config_now.comfyui_base_url)

        def run(j: Any) -> dict[str, Any]:
            def progress(event: dict[str, Any]) -> None:
                update = {"phase": "streaming", "event": event.get("event"), "index": event.get("index"),
                          "total": event.get("total"), "line_id": event.get("line_id"),
                          "speaker": event.get("speaker"), "char_id": event.get("char_id")}
                jobs.update(j, {k: v for k, v in update.items() if v is not None})
                line_id = event.get("line_id")
                if not line_id:
                    return
                chapter = int(voice_lines.chapter_of(line_id)[2:])
                if chapter not in chapters:
                    return
                jobs.item(j, chapter, note=line_id)
                if event.get("event") == "voice":
                    jobs.item(j, chapter, "running")
            report = voice_gen.generate(
                config_now, work, backend, chapters=chapters, only=only, regenerate=regenerate,
                include_narration=bool(body.get("include_narration")), design_only=design_only,
                should_stop=lambda: j.stop_requested, progress=progress,
                runner=tts_runner or voice_gen.run_ffmpeg)
            for line_id, reason in report.failed.items():
                j.say(f"failed: {line_id}: {reason}")
            for chapter in chapters:
                prefix = f"ch{chapter:03d}_"
                jobs.item(j, chapter, "error" if any(x.startswith(prefix) for x in report.failed) else "done")
            if report.stopped:
                j.request_stop()
            return {"generated": report.generated, "skipped": report.skipped, "failed": report.failed,
                    "designed": report.designed, "unvoiced": report.unvoiced, "stopped": report.stopped}

        return jobs.start(book_id, "tts", chapters, tts_executor(doc), run, save_record(work, config_now)).summary()

    @app.get("/api/books/{book_id}/tts")
    def tts_overview(book_id: str):
        work = art_work(book_id)
        return voice_gen.overview(work, tts_cast_doc(work))

    @app.get("/api/books/{book_id}/tts/cast")
    def tts_get_cast(book_id: str):
        work = art_work(book_id)
        doc = voice_lines.load_cast_voice(work)
        if doc is None:
            doc = {"schema_version": voice_lines.SCHEMA_VERSION, "book_id": book_id,
                   "engine": voice_lines.DEFAULT_ENGINE, "characters": {}}
            return {"exists": False, "cast_voice": doc, "path": None}
        return {"exists": True, "cast_voice": doc,
                "path": voice_lines.cast_voice_path(work).relative_to(work).as_posix()}

    @app.get("/api/books/{book_id}/tts/models")
    def tts_models(book_id: str):
        work = art_work(book_id)
        doc = voice_lines.load_cast_voice(work) or {}
        return {"models": sherpa_tts.list_models(),
                "current": doc.get("sherpa_model") or "",
                "root": "models/sherpa"}

    @app.get("/api/books/{book_id}/tts/speakers")
    def tts_speakers(book_id: str, model: str = ""):
        work = art_work(book_id)
        doc = voice_lines.load_cast_voice(work) or {}
        return sherpa_tts.speaker_catalog(model or doc.get("sherpa_model"))

    @app.put("/api/books/{book_id}/tts/cast")
    async def tts_put_cast(book_id: str, request: Request):
        work = art_work(book_id)
        body = await request.json()
        doc = body.get("cast_voice") if isinstance(body.get("cast_voice"), dict) else body
        errors = voice_lines.validate_cast_voice(doc, work, tts_cast_doc(work))
        if errors:
            raise StudioError("cast_voice.json 有問題：\n" + "\n".join(errors))
        path = voice_lines.save_cast_voice(ctx.config, work, doc)
        return {"ok": True, "path": path.relative_to(work).as_posix()}

    @app.get("/api/books/{book_id}/tts/voice-refs")
    def tts_shared_voice_refs(book_id: str):
        """列出共用參考音庫（works/_lab/short/voice_refs/）供書架 VN 語音頁使用 CosyVoice 3。"""
        work = art_work(book_id)
        shared_dir = work.parent / "_lab" / "short" / "voice_refs"
        items: list[dict[str, Any]] = []
        if shared_dir.is_dir():
            for p in sorted(shared_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in voice_lines.AUDIO_EXTS and p.stat().st_size > 0:
                    items.append({"file": p.name, "speaker": p.stem, "ref": f"@shared/{p.name}",
                                  "size_kb": round(p.stat().st_size / 1024, 1)})
        return {"items": items, "dir": str(shared_dir)}

    @app.get("/api/books/{book_id}/tts/voice-ref/file")
    def tts_shared_voice_ref_file(book_id: str, name: str):
        work = art_work(book_id)
        clean = Path(str(name or "")).name
        if not clean or Path(clean).suffix.lower() not in voice_lines.AUDIO_EXTS:
            raise StudioError("不支援的參考音檔名")
        target = work.parent / "_lab" / "short" / "voice_refs" / clean
        if not target.is_file():
            raise StudioError(f"找不到參考音檔：{clean}")
        return FileResponse(target)

    @app.get("/api/books/{book_id}/tts/file")
    def tts_file(book_id: str, path: str):
        return FileResponse(voice_gen.audio_file(art_work(book_id), path))

    @app.post("/api/books/{book_id}/tts/sample")
    async def tts_sample(book_id: str, request: Request):
        """用目前模型即時生成一句範例（不寫 VoiceMap），回傳 data URL 供試聽。"""
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        work = art_work(book_id)
        doc = voice_lines.load_cast_voice(work) or {}
        text = str((body or {}).get("text") or "").strip()
        if not text:
            raise StudioError("text is required")
        try:
            speaker_id = int((body or {}).get("speaker_id") or 0)
            speed = float((body or {}).get("speed") or 1.0)
            model = str((body or {}).get("model") or doc.get("sherpa_model") or "").strip() or None
            wav = sherpa_tts.SherpaTts(model).wav_bytes(text, speaker_id=speaker_id, speed=speed)
        except (TypeError, ValueError, sherpa_tts.SherpaTtsError) as exc:
            raise StudioError(f"範例語音失敗：{exc}") from exc
        return {"audio": "data:audio/wav;base64," + base64.b64encode(wav).decode("ascii")}

    @app.post("/api/books/{book_id}/tts/generate")
    async def tts_generate(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        return start_tts(book_id, body or {})

    @app.post("/api/books/{book_id}/tts/design")
    async def tts_design(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        return start_tts(book_id, {**(body or {}), "design_only": True})

    @app.post("/tts/generate")
    async def tts_generate_compat(request: Request):
        """任務卡指定的端點；book_id 放在 body。"""
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        book_id = str((body or {}).get("book_id") or "").strip()
        if not book_id:
            raise StudioError("book_id is required")
        payload = {k: v for k, v in body.items() if k != "book_id"}
        return start_tts(book_id, payload)

    # ---- 輸出：標題素材、匯出、自動驗收
    @app.get("/api/books/{book_id}/export")
    def export_overview(book_id: str):
        return export_studio.overview(art_work(book_id), book_id, ctx.studio.chapters(book_id), config=ctx.config)

    @app.put("/api/books/{book_id}/export/settings")
    async def export_save_settings(book_id: str, request: Request):
        body = await request.json()
        return export_studio.save_settings(ctx.config, art_work(book_id), book_id, str(body.get("sdk", "")),
                                           str(body.get("project", "")), font=body.get("font"))

    @app.put("/api/books/{book_id}/export/title")
    async def export_save_title(book_id: str, request: Request):
        body = await request.json()
        return export_studio.save_title_prompt(ctx.config, art_work(book_id), str(body.get("tags", "")), str(body.get("description", "")))

    def start_export_job(book_id: str, label: str, work_fn: Callable[[], dict[str, Any]]):
        work = art_work(book_id)
        config_now = ctx.config

        def run(_job: Any) -> dict[str, Any]:
            return work_fn()

        return jobs.start(book_id, label, [], "Ren'Py", run, save_record(work, config_now)).summary()

    @app.post("/api/books/{book_id}/export/run")
    async def export_run(book_id: str, request: Request):
        body = await request.json()
        numbers = [int(n) for n in body.get("chapters") or []]
        work = art_work(book_id)
        return start_export_job(book_id, "export", lambda: export_studio.run_export(
            ctx.config, work, book_id, numbers, placeholders=bool(body.get("placeholders")), clean=bool(body.get("clean"))))

    @app.post("/api/books/{book_id}/export/verify")
    def export_verify(book_id: str):
        work = art_work(book_id)
        return start_export_job(book_id, "verify", lambda: export_studio.run_verify(ctx.config, work, book_id))

    @app.post("/api/books/{book_id}/export/package")
    def export_package(book_id: str):
        work = art_work(book_id)
        return start_export_job(book_id, "package", lambda: export_studio.run_package(ctx.config, work, book_id))

    @app.get("/api/books/{book_id}/export/report")
    def export_report(book_id: str, name: str):
        return {"name": name, "text": export_studio.read_report(art_work(book_id), name)}

    @app.get("/api/books/{book_id}/export/shot")
    def export_shot(book_id: str, report: str, name: str):
        return FileResponse(export_studio.report_shot(art_work(book_id), report, name))

    @app.post("/api/books/{book_id}/art/status")
    async def art_set_status(book_id: str, request: Request):
        body = await request.json()
        return art_gen.set_status(ctx.config, art_work(book_id), str(body.get("asset_id", "")), str(body.get("status", "")), body.get("license"))

    # ---- 原型
    @app.post("/api/books/{book_id}/prototype")
    async def build_prototype(book_id: str, request: Request):
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        return ctx.studio.build_prototype(book_id, [int(n) for n in body.get("chapters") or []])

    @app.get("/api/books/{book_id}/prototype/{name}")
    def prototype_file(book_id: str, name: str):
        work = ctx.studio.work(book_id)
        if "/" in name or "\\" in name or not name.endswith((".html", ".json")):
            raise StudioError("invalid file name")
        path = work / "prototype" / name
        if not path.is_file():
            raise StudioError("not built yet")
        return FileResponse(path)

    @app.get("/")
    def index():
        return fe.page(TEMPLATES / "index.html")

    app.mount("/ui", StaticFiles(directory=UI_DIR), name="ui")
    for sub in ("css", "fe", "vendor"):
        if (FEKIT_DIR / sub).is_dir():
            app.mount("/fekit/" + sub, StaticFiles(directory=FEKIT_DIR / sub), name="fekit-" + sub)
    return app


def _payload(body: dict[str, Any]) -> dict[str, Any]:
    """前端送來的 {files:[{name,data}], text, path}；path 是本機路徑（服務只在本機，讀取只限副檔名白名單）。"""
    payload: dict[str, Any] = {"files": list(body.get("files") or []), "text": body.get("text") or ""}
    for raw in body.get("paths") or []:
        path = Path(raw).expanduser()
        if path.suffix.lower() not in ALLOWED_EXTS or not path.is_file():
            raise StudioError(f"not a supported file: {raw}")
        payload["files"].append({"name": path.name, "data": base64.b64encode(path.read_bytes()).decode("ascii")})
    return payload


def main(argv: list[str] | None = None) -> int:
    """``python -m t2vn.server [--config config.yaml] [--port 7866] [--no-browser]``"""
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Local web studio for reviewing and editing visual-novel annotations.")
    parser.add_argument("--config", default=None)
    parser.add_argument("--port", type=int, default=None, help="default: server.port in config.yaml (7866)")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
    except T2vnError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    import uvicorn

    port = args.port or config.server_port
    url = f"http://127.0.0.1:{port}/"
    print(f"studio: {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        import webbrowser

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    from .config import DEFAULT_CONFIG_PATH

    config_path = Path(args.config) if args.config else DEFAULT_CONFIG_PATH
    app = create_app(config, config_path=config_path, port=port)
    uv_config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    uv_server = uvicorn.Server(uv_config)
    app.state.uvicorn_server = uv_server
    app.state.update_requested = False
    try:
        uv_server.run()
    finally:
        runtime_probe._cleanup_proc()
    return 42 if getattr(app.state, "update_requested", False) else 0


if __name__ == "__main__":
    raise SystemExit(main())
