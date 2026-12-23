"""網頁「設定」頁的後端：讀取、驗證、寫回 config.yaml，並管理金鑰與連線測試。

- 可以從網頁改的：AI 執行者（供應商、模型、預設執行者，見 ``executors.py``）、``book_library.path``、``works_dir``、
  ``comfyui.base_url``、``server.port``。其他欄位（books、reference_sources…）原樣保留。
- 寫回時會重寫整個檔案（YAML 註解不保留），舊檔先備份成 ``config.yaml.bak``。
- 金鑰不寫進 config.yaml，只存系統 keyring（沿用 novel-studio 的 service 名稱）；API 從不回傳金鑰本身。

API 形狀（``read_settings`` 的回傳）：

- ``executors``（新）：``{"default", "providers": [完整供應商設定＋key 狀態], "choices", "adapters", "efforts"}``
- ``llm``（舊，給舊版設定頁用，之後會拿掉）：``{"provider", "model", "thinking", "max_output", "key_found", "key_where", ...}``

寫入（``apply_settings`` 的 changes）：

- ``changes["executors"] = {"default": "deepseek/deepseek-v4-pro", "providers": {"llamacpp": {"base_url": "...", "model": "..."}},
  "remove": ["my_server"]}``。providers 裡每個欄位只寫要改的；值為 ``null`` 表示「回到預設」（自訂供應商的必要欄位除外）。
- ``changes["llm"] = {"provider", "model", "thinking", "max_output"}``（舊寫法，仍可用）。
"""
from __future__ import annotations

import copy
import os
import shutil
from pathlib import Path
from typing import Any

import yaml

from . import executors
from .config import Config, ConfigError, parse_config
from .errors import T2vnError
from .llm import LlmError, key_status_for, make_llm_from, set_key

THINKING = ["off", "low", "medium", "high", "max"]


class SettingsError(T2vnError):
    """設定值不合格式或無法寫入。"""


def _provider_rows(config: Config) -> list[dict[str, Any]]:
    rows = []
    for prov in executors.build_providers(config.llm_overrides):
        row = copy.deepcopy(prov)
        row["reasoning"] = {"adapter": (prov.get("reasoning") or {}).get("adapter", "none"), executors.STAGE: executors.structured_effort(prov)}
        row["key"] = key_status_for(prov)
        rows.append(row)
    return rows


def read_settings(config: Config, config_path: Path | None, running_port: int | None = None) -> dict[str, Any]:
    from vendor.novel_studio import providers as vendor_providers

    rows = _provider_rows(config)
    current = next((r for r in rows if r["id"] == config.llm_provider), rows[0])
    default_choices = executors.choices(executors.build_providers(config.llm_overrides))
    legacy_providers = [{"id": r["id"], "label": r["name"], "needs_key": r["key"]["needed"],
                         "models": list(dict.fromkeys([m for m in [r.get("model")] + [x["id"] for x in r.get("models") or []] if m]))}
                        for r in rows]
    return {
        "config_path": str(config_path) if config_path else "",
        "executors": {"default": config.llm_default, "providers": rows, "choices": default_choices,
                      "adapters": dict(vendor_providers.ADAPTERS), "efforts": list(vendor_providers.EFFORTS)},
        "llm": {"provider": config.llm_provider, "model": config.llm_model, "thinking": config.llm_thinking,
                "max_output": config.llm_max_output, "key_found": current["key"]["found"] or not current["key"]["needed"],
                "key_where": current["key"]["where"], "providers": legacy_providers, "thinking_values": THINKING},
        "paths": {"project_root": str(config.project_root), "works_dir": str(config.works_dir),
                  "works_dir_is_default": config.works_dir_override is None,
                  "book_library": str(config.book_library), "library_exists": config.book_library.is_dir()},
        "comfyui": {"base_url": config.comfyui_base_url,
                     "default_profile": config.comfy_default_profile,
                     "profiles": config.comfy_profiles},
        "tagcomplete": _tagcomplete_view(config),
        "suite": {
            "ns_url": os.environ.get("NS_URL", "").strip().rstrip("/"),
            "suite_url": os.environ.get("SUITE_URL", "").strip().rstrip("/"),
            "ms_url": os.environ.get("MS_URL", "").strip().rstrip("/"),   # Manga Studio（漫畫已移出 T2VN）
        },
        "features": {"legacy_comic": config.legacy_comic, "adult_mode": config.adult_mode},
        "stage_llm": copy.deepcopy(config.stage_llm),
        "local_runtime": copy.deepcopy(config.local_runtime),
        "lab_style": copy.deepcopy(config.lab_style),
        "updates": copy.deepcopy(config.updates),
        "server": {"port": config.server_port, "running_port": running_port},
    }


def _tagcomplete_view(config: Config) -> dict[str, Any]:
    from . import tagcomplete

    resolved_tag, resolved_zh = tagcomplete.resolve_dict_paths(config.tag_csv, config.tag_zh_csv, config.forge_dir)
    return {
        "tag_csv": config.tag_csv,
        "tag_zh_csv": config.tag_zh_csv,
        "forge_dir": config.forge_dir,
        "resolved": {"tag_csv": resolved_tag, "tag_zh_csv": resolved_zh},
    }


def _merge_llm_changes(raw: dict[str, Any], changes: dict[str, Any]) -> None:
    """把 changes 裡的 llm／executors 變更合併進 raw["llm"]（寫成新寫法，舊的 provider/model/thinking/max_output 鍵會被轉換掉）。"""
    section = executors.normalize_llm_section(raw.get("llm"))
    overrides: dict[str, dict[str, Any]] = section["providers"]
    default = section["default"]

    legacy = changes.get("llm") or {}
    if legacy:
        provider = str(legacy.get("provider") or "").strip() or None
        target = overrides.setdefault(provider or default.partition("/")[0], {})
        if provider:
            default = provider
        if "model" in legacy and str(legacy["model"]).strip():
            target["model"] = str(legacy["model"]).strip()
        if "max_output" in legacy:
            target["max_output"] = int(legacy["max_output"])
        if "thinking" in legacy:
            target.setdefault("reasoning", {})[executors.STAGE] = str(legacy["thinking"]).strip()

    new = changes.get("executors") or {}
    for pid in new.get("remove") or []:
        if any(p["id"] == pid and p.get("builtin") for p in executors.build_providers({})):
            overrides.pop(pid, None)  # 內建的不能刪，只能回到預設
        else:
            overrides.pop(pid, None)
            if default.partition("/")[0] == pid:
                default = executors.DEFAULT_EXECUTOR
    for pid, fields in (new.get("providers") or {}).items():
        if not isinstance(fields, dict):
            raise SettingsError(f"executors.providers.{pid} must be an object")
        entry = overrides.setdefault(pid, {})
        for key, value in fields.items():
            if value is None:
                entry.pop(key, None)
            elif key == "reasoning" and isinstance(value, dict) and isinstance(entry.get("reasoning"), dict):
                entry["reasoning"] = {**entry["reasoning"], **value}
            else:
                entry[key] = value
        if not entry:
            overrides.pop(pid, None)
    if new.get("default"):
        default = str(new["default"]).strip()
    raw["llm"] = {"default": default, "providers": overrides}


def apply_settings(config_path: Path, changes: dict[str, Any]) -> Config:
    """把網頁送來的變更寫進 config.yaml。先用 ``parse_config`` 驗證，通過才寫檔。回傳新的 Config。"""
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise SettingsError(f"cannot read {config_path.name}: {exc}") from exc

    if changes.get("llm") or changes.get("executors"):
        try:
            _merge_llm_changes(raw, changes)
        except (ConfigError, ValueError, TypeError) as exc:
            raise SettingsError(str(exc)) from exc

    paths = changes.get("paths") or {}
    if paths.get("book_library"):
        library = Path(str(paths["book_library"]).strip()).expanduser()
        if not library.is_dir():
            raise SettingsError(f"book library folder not found: {library}")
        raw["book_library"] = {**(raw.get("book_library") or {}), "path": str(library), "access": "read_only"}
    if "works_dir" in paths:
        value = str(paths["works_dir"] or "").strip()
        if value:
            raw["works_dir"] = str(Path(value).expanduser())
        else:
            raw.pop("works_dir", None)
    comfy_changes = changes.get("comfyui") or {}
    if comfy_changes:
        section = dict(raw.get("comfyui") or {})
        if "base_url" in comfy_changes:
            section["base_url"] = str(comfy_changes["base_url"] or "").strip()
        if "default_profile" in comfy_changes:
            section["default_profile"] = str(comfy_changes["default_profile"] or "").strip()
        profiles = dict(section.get("profiles") or {})
        for name in comfy_changes.get("remove_profiles") or []:
            profiles.pop(str(name), None)
        for name, spec in (comfy_changes.get("profiles") or {}).items():
            if not isinstance(spec, dict):
                raise SettingsError("comfyui.profiles.%s must be a mapping" % name)
            key = str(name)
            old = dict(profiles.get(key) or {})
            entry = dict(old)
            entry.update(spec)
            # models 合併（空字串＝自動挑，不刪鍵）；presets 與 loras 整份取代——介面一次送整組，
            # 只有取代才刪得掉某一列，合併會讓「刪除列」看起來沒作用。
            if isinstance(spec.get("models"), dict):
                entry["models"] = dict(dict(old.get("models") or {}), **spec["models"])
            if isinstance(spec.get("loras"), list):
                entry["loras"] = [
                    item for item in spec["loras"]
                    if isinstance(item, dict) and str(item.get("name") or "").strip()
                ]
            profiles[key] = entry
        # 換掉 presets 之後，原本的 default_preset 可能已經不存在：清成空字串（＝用 workflow 內建），
        # 不要讓它變成「指向不存在的 preset」——那會讓之後的出圖整批失敗（2026-11-12 的實際案例）。
        for name, entry in list(profiles.items()):
            if not isinstance(entry, dict):
                continue
            presets = entry.get("presets") if isinstance(entry.get("presets"), dict) else {}
            if entry.get("default_preset") and entry["default_preset"] not in presets:
                entry["default_preset"] = ""
        if profiles:
            section["profiles"] = profiles
        raw["comfyui"] = section
    if (changes.get("server") or {}).get("port"):
        raw["server"] = {**(raw.get("server") or {}), "port": int(changes["server"]["port"])}
    features_in = changes.get("features")
    if isinstance(features_in, dict):
        feats = dict(raw.get("features") or {})
        for fk in ("legacy_comic", "adult_mode"):
            if fk in features_in:
                if features_in[fk]:
                    feats[fk] = True
                else:
                    feats.pop(fk, None)       # 預設就是關閉，不寫進檔案
        if feats:
            raw["features"] = feats
        else:
            raw.pop("features", None)
    stage_in = changes.get("stage_llm")
    if isinstance(stage_in, dict):
        stages = dict(raw.get("stage_llm") or {})
        for sk, spec in stage_in.items():
            if spec is None or spec == {}:
                stages.pop(sk, None)
                continue
            if not isinstance(spec, dict):
                raise SettingsError(f"stage_llm.{sk} must be an object")
            entry: dict[str, Any] = {}
            ex_val = str(spec.get("executor") or "").strip()
            if ex_val:
                entry["executor"] = ex_val
            if spec.get("temperature") not in (None, ""):
                entry["temperature"] = float(spec["temperature"])
            if entry:
                stages[sk] = entry
            else:
                stages.pop(sk, None)
        if stages:
            raw["stage_llm"] = stages
        else:
            raw.pop("stage_llm", None)
    rt_in = changes.get("local_runtime")
    if isinstance(rt_in, dict):
        rt = dict(raw.get("local_runtime") or {})
        for k in ("llama_bin", "basalt_bin"):
            if k in rt_in:
                v = str(rt_in[k] or "").strip()
                if v:
                    rt[k] = v
                else:
                    rt.pop(k, None)
        if "port" in rt_in:
            if rt_in["port"] in (None, ""):
                rt.pop("port", None)
            else:
                rt["port"] = int(rt_in["port"])
        if isinstance(rt_in.get("model_args"), dict):
            margs = dict(rt.get("model_args") or {})
            for mk, mv in rt_in["model_args"].items():
                key = str(mk).strip()
                if not key or not key.isascii():
                    continue
                val = str(mv or "").strip()
                if val:
                    margs[key] = val
                else:
                    margs.pop(key, None)
            if margs:
                rt["model_args"] = margs
            else:
                rt.pop("model_args", None)
        if rt:
            raw["local_runtime"] = rt
        else:
            raw.pop("local_runtime", None)
    ls_in = changes.get("lab_style")
    if isinstance(ls_in, dict):
        ls = {k: str(ls_in.get(k) or "").strip() for k in ("preset", "custom_tags") if str(ls_in.get(k) or "").strip()}
        if ls:
            raw["lab_style"] = ls
        else:
            raw.pop("lab_style", None)
    upd_in = changes.get("updates")
    if isinstance(upd_in, dict):
        upd = dict(raw.get("updates") or {})
        if "auto_check" in upd_in:
            if bool(upd_in["auto_check"]):
                upd.pop("auto_check", None)   # 預設 true，省去冗餘欄位
            else:
                upd["auto_check"] = False
        if "channel" in upd_in:
            ch = str(upd_in["channel"] or "stable").strip().lower()
            if ch not in ("stable", "dev"):
                raise SettingsError("updates.channel must be 'stable' or 'dev'")
            if ch == "stable":
                upd.pop("channel", None)      # 預設 stable
            else:
                upd["channel"] = ch
        if "repo" in upd_in:
            rp = str(upd_in["repo"] or "").strip()
            if rp:
                upd["repo"] = rp
            else:
                upd.pop("repo", None)
        if upd:
            raw["updates"] = upd
        else:
            raw.pop("updates", None)
    if isinstance(changes.get("tagcomplete"), dict):
        tc = dict(raw.get("tagcomplete") or {})
        for key in ("tag_csv", "tag_zh_csv", "forge_dir"):
            if key in changes["tagcomplete"]:
                val = str(changes["tagcomplete"][key] or "").strip()
                if val:
                    tc[key] = val
                else:
                    tc.pop(key, None)
        if tc:
            raw["tagcomplete"] = tc
        else:
            raw.pop("tagcomplete", None)

    try:
        config = parse_config(raw, base_dir=config_path.parent)
    except (ConfigError, ValueError) as exc:
        raise SettingsError(str(exc)) from exc
    works = config.works_dir
    try:
        works.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SettingsError(f"cannot create works folder {works}: {exc}") from exc

    from .atomic import write_atomic

    backup = config_path.with_name(config_path.name + ".bak")
    shutil.copyfile(config_path, backup)
    write_atomic(config_path, yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))
    return config


def store_key(provider: str, key: str, config: Config | None = None) -> str:
    """存金鑰到系統 keyring。供應商必須存在於設定裡（內建或自訂）。"""
    known = {p["id"] for p in executors.build_providers(config.llm_overrides if config else {})}
    if provider not in known:
        raise SettingsError(f"unknown provider {provider!r}")
    try:
        return set_key(provider, key)
    except LlmError as exc:
        raise SettingsError(str(exc)) from exc


def check_connection(config: Config, executor: str | None = None, secrets_home: str | None = None) -> dict[str, Any]:
    """確認連線。回傳 ``{ok, message, model, tokens, models}``。

    - 先向服務要模型清單（``/models``）；要不到不算失敗（有些服務沒有這個端點）。
    - 還沒填模型名稱（本機 llama.cpp 常見）：有拿到清單就回報清單，請使用者挑一個；不打聊天請求。
    - 有模型名稱：打一個最小的聊天請求，確認金鑰、模型名稱與網路都可用。
    """
    from vendor.novel_studio import providers as vendor_providers

    try:
        prov = executors.resolve_executor(executors.build_providers(config.llm_overrides), executor or config.llm_default)
    except ConfigError as exc:
        return {"ok": False, "message": str(exc), "models": []}
    home = secrets_home or str(Path.home() / ".t2vn")
    models: list[str] = []
    list_error = ""
    try:
        models = vendor_providers.list_models(home, prov)
    except vendor_providers.ProviderError as exc:
        list_error = str(exc)
    if not prov.get("model"):
        if models:
            return {"ok": True, "message": f"連線成功，找到 {len(models)} 個模型；請選一個填進「模型名稱」。", "model": "",
                    "tokens": 0, "models": models}
        return {"ok": False, "message": list_error or "沒有取得模型清單，也還沒填模型名稱。", "models": []}
    try:
        llm = make_llm_from(prov, home, timeout=60)
        result = llm([{"role": "system", "content": "Reply with the JSON object {\"ok\": true} and nothing else."},
                      {"role": "user", "content": "ping"}])
    except LlmError as exc:
        return {"ok": False, "message": str(exc), "models": models}
    usage = result.usage or {}
    return {"ok": True, "message": result.text.strip()[:80], "model": result.model,
            "tokens": usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0), "models": models}
