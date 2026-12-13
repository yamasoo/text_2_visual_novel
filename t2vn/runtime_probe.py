"""本機推論引擎、ComfyUI 與 GPU VRAM 狀態探測（供頂列狀態膠囊與設定頁儀表板使用）。

純標準函式庫（urllib + nvidia-smi），無額外依賴，探測皆設短超時並做 4 秒快取。
"""
from __future__ import annotations

import atexit
import json
import os
import shlex
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_CACHE_TTL = 4.0
_LOCAL_PROC: dict[str, Any] = {"proc": None, "engine": "", "model": "", "port": 8080}


def _cleanup_proc() -> None:
    p = _LOCAL_PROC.get("proc")
    port = int(_LOCAL_PROC.get("port") or 0)
    had = p is not None
    if p is not None and p.poll() is None:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(p.pid), "/F", "/T"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=8,
                )
            except Exception:
                pass
        try:
            p.terminate()
            p.wait(timeout=3)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    _LOCAL_PROC["proc"] = None
    # 若曾由工作台啟動過（含 .bat 或 Basalt 子行程樹），同步確認該埠已清空不殘留 GPU 行程
    if had and port:
        try:
            _kill_llm_on_port(port)
        except Exception:
            pass


atexit.register(_cleanup_proc)


def probe_gpus() -> list[dict[str, Any]]:
    """透過 nvidia-smi 讀取 GPU 名稱、VRAM 使用量（GB）與使用率。無 NVIDIA GPU 時回空陣列。"""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2.5,
        )
        if r.returncode != 0:
            return []
        gpus: list[dict[str, Any]] = []
        for line in r.stdout.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 4:
                continue
            try:
                used = round(float(parts[1]) / 1024.0, 1)
                total = round(float(parts[2]) / 1024.0, 1)
                util = int(round(float(parts[3])))
            except ValueError:
                continue
            gpus.append({
                "name": parts[0],
                "vram_used_gb": used,
                "vram_total_gb": total,
                "util_pct": util,
            })
        return gpus
    except Exception:
        return []


def _get_json(url: str, timeout: float = 1.5) -> dict[str, Any] | None:
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return None


def probe_local_llm(base_url: str) -> dict[str, Any]:
    """探測本機 OpenAI 相容伺服器（llama.cpp / Basalt / LM Studio / Ollama）目前載入的模型。"""
    clean = (base_url or "").strip().rstrip("/")
    if not clean:
        return {"ready": False, "base_url": "", "loaded_model": "", "models": []}
    url = clean + ("/models" if clean.endswith("/v1") else "/v1/models")
    data = _get_json(url, timeout=1.2)
    if not isinstance(data, dict):
        return {"ready": False, "base_url": clean, "loaded_model": "", "models": []}
    raw_list = data.get("data") or data.get("models") or []
    models = [str(m.get("id") or m.get("name") or "") for m in raw_list if isinstance(m, dict)]
    models = [m for m in models if m]
    return {
        "ready": True,
        "base_url": clean,
        "loaded_model": models[0] if models else "已連線",
        "models": models[:12],
    }


def probe_comfyui(base_url: str) -> dict[str, Any]:
    """探測 ComfyUI /system_stats，確認是否上線與 VRAM 狀態。"""
    clean = (base_url or "").strip().rstrip("/")
    if not clean:
        return {"ready": False, "base_url": ""}
    data = _get_json(f"{clean}/system_stats", timeout=1.2)
    if not isinstance(data, dict):
        return {"ready": False, "base_url": clean}
    devs = data.get("devices") or []
    vram_free = vram_total = 0.0
    if devs and isinstance(devs[0], dict):
        vram_free = round(float(devs[0].get("vram_free") or 0) / (1024 ** 3), 1)
        vram_total = round(float(devs[0].get("vram_total") or 0) / (1024 ** 3), 1)
    return {
        "ready": True,
        "base_url": clean,
        "vram_free_gb": vram_free,
        "vram_total_gb": vram_total,
    }


def free_comfy_vram(base_url: str) -> dict[str, Any]:
    """呼叫 ComfyUI /free 卸載模型並釋放顯存。"""
    clean = (base_url or "").strip().rstrip("/")
    if not clean:
        return {"ok": False, "message": "未設定 ComfyUI 位址"}
    payload = json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8")
    req = urllib.request.Request(f"{clean}/free", data=payload, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            ok = 200 <= resp.status < 300
        _CACHE["at"] = 0.0
        return {"ok": ok, "message": "已請求 ComfyUI 卸載模型並釋放 VRAM" if ok else f"HTTP {resp.status}"}
    except Exception as exc:
        return {"ok": False, "message": f"無法連線 ComfyUI：{exc}"}


def status(config: Any, *, force: bool = False) -> dict[str, Any]:
    now = time.time()
    if not force and _CACHE["data"] is not None and (now - _CACHE["at"]) < _CACHE_TTL:
        return _CACHE["data"]
    overrides = getattr(config, "llm_overrides", None) or {}
    ll_cfg = overrides.get("llamacpp") if isinstance(overrides, dict) else {}
    ll_url = (ll_cfg or {}).get("base_url") or "http://127.0.0.1:8080/v1"
    comfy_url = getattr(config, "comfyui_base_url", "") or "http://127.0.0.1:8188"
    ll_probe = probe_local_llm(ll_url)
    proc = _LOCAL_PROC.get("proc")
    managed = bool(proc is not None and proc.poll() is None)
    last_error = ""
    if not ll_probe.get("ready") and proc is not None and proc.poll() is not None and _LOCAL_PROC.get("log"):
        try:
            lines = [ln.strip() for ln in Path(_LOCAL_PROC["log"]).read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            err_lines = [ln for ln in lines if "error" in ln.lower() or "unknown" in ln.lower()]
            last_error = " | ".join((err_lines or lines)[-2:])[:240]
        except Exception:
            pass
    data = {
        "gpu": {"gpus": probe_gpus()},
        "llama": {
            **ll_probe,
            "managed": managed,
            "engine": _LOCAL_PROC.get("engine") or "",
            "last_error": last_error,
        },
        "comfyui": probe_comfyui(comfy_url),
        "default_executor": getattr(config, "llm_default", ""),
        "checked_at": int(now),
    }
    _CACHE["at"] = now
    _CACHE["data"] = data
    return data


def discover_local_runtime(project_root: Path) -> dict[str, Any]:
    """自動掃描同層 t2x-suite／novel-studio 的本機引擎設定與可用模型（.gguf／.basalt），不寫死私人路徑。"""
    parent = project_root.parent
    bins: dict[str, str] = {"llama": "", "basalt": ""}
    models: list[dict[str, str]] = []
    seen: set[str] = set()

    # 1. 讀取同層 novel-studio 的本機執行設定（若存在）
    for cfg_name in ("runtime_config.json", ".studio/runtime.json"):
        p = parent / "novel-studio" / cfg_name
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if raw.get("server_bin") and Path(raw["server_bin"]).is_file():
                    bins["llama"] = raw["server_bin"]
                if raw.get("basalt_bin") and Path(raw["basalt_bin"]).is_file():
                    bins["basalt"] = raw["basalt_bin"]
            except Exception:
                pass

    # 2. 掃描同層 t2x-suite 的 BASALT_*.bat / LLAMA_*.bat 作為一鍵啟動清單與執行檔線索
    launchers: list[dict[str, str]] = []
    suite_dir = parent / "t2x-suite"
    if suite_dir.is_dir():
        for bat in sorted(suite_dir.glob("*.bat")):
            nm = bat.name
            if not (nm.startswith("BASALT_") or nm.startswith("LLAMA_")):
                continue
            eng = "basalt" if nm.startswith("BASALT_") else "llama"
            label = bat.stem.replace("BASALT_", "[Basalt] ").replace("LLAMA_", "[llama] ")
            launchers.append({"id": bat.stem, "label": label, "engine": eng, "path": str(bat)})
            try:
                txt = bat.read_text(encoding="utf-8", errors="ignore")
                for line in txt.splitlines():
                    if not bins["basalt"] and "BASALT_BIN=" in line:
                        cand = line.split("=", 1)[1].strip().strip('"')
                        if Path(cand).is_file():
                            bins["basalt"] = cand
                    if not bins["llama"] and ("LLAMA_BIN=" in line or "SERVER_BIN=" in line):
                        cand = line.split("=", 1)[1].strip().strip('"')
                        if Path(cand).is_file():
                            bins["llama"] = cand
            except OSError:
                pass

    # 3. 掃描常見模型目錄（專案 models/ 與同層 novel-studio/models/）
    for mdir in (project_root / "models", parent / "novel-studio" / "models"):
        if not mdir.is_dir():
            continue
        for ext, eng in ((".basalt", "basalt"), (".gguf", "llama")):
            for fp in sorted(mdir.rglob(f"*{ext}")):
                key = str(fp).lower()
                if key in seen or "mmproj" in fp.name.lower():
                    continue
                seen.add(key)
                models.append({"name": fp.stem, "engine": eng, "path": str(fp)})

    return {"bins": bins, "models": models[:40], "launchers": launchers[:24]}


_LLAMA_ONLY_VAL_FLAGS = {
    "-ngl", "--n-gpu-layers", "-c", "--ctx-size", "-fa", "--flash-attn",
    "-ctk", "--cache-type-k", "-ctv", "--cache-type-v", "-np", "--parallel",
    "--mmproj", "-m", "--model", "--host", "--port",
}


def _filter_basalt_args(extra_args: str) -> list[str]:
    """比照 novel-studio：過濾掉 llama-server 專用參數，將 -c 轉成 --max-context，保留 Basalt 原生參數。"""
    if not extra_args.strip():
        return []
    tokens = shlex.split(extra_args, posix=(os.name != "nt"))
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        low = tok.lower()
        if low in ("-c", "--ctx-size"):
            if i < len(tokens):
                out.extend(["--max-context", tokens[i]])
                i += 1
            continue
        if low.startswith(("-c=", "--ctx-size=")):
            val = tok.split("=", 1)[1]
            if val:
                out.extend(["--max-context", val])
            continue
        if low in _LLAMA_ONLY_VAL_FLAGS:
            if i < len(tokens) and not tokens[i].startswith("-"):
                i += 1
            continue
        if any(low.startswith(flag + "=") for flag in _LLAMA_ONLY_VAL_FLAGS):
            continue
        out.append(tok)
    return out


def start_local_engine(
    *,
    engine: str = "llama",
    bin_path: str = "",
    model_path: str = "",
    bat_path: str = "",
    port: int = 8080,
    extra_args: str = "",
) -> dict[str, Any]:
    """啟動本機 llama-server 或 Basalt（比照 novel-studio CLI 語法與工作目錄，並偵測立即失敗）。"""
    import tempfile

    use_port = int(port or 8080)
    _cleanup_proc()
    _kill_llm_on_port(use_port)
    creation = (subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)) if os.name == "nt" else 0
    if bat_path and Path(bat_path).is_file():
        cmd = ["cmd.exe", "/c", str(bat_path), str(use_port)]
        cwd = str(Path(bat_path).parent)
        eng_name = "basalt" if "BASALT_" in Path(bat_path).name.upper() else "llama"
        model_label = Path(bat_path).stem
    else:
        if not bin_path or not Path(bin_path).is_file():
            return {"ok": False, "message": f"找不到 {engine} 執行檔：{bin_path or '（未填寫）'}"}
        if not model_path or not Path(model_path).is_file():
            return {"ok": False, "message": f"找不到模型檔：{model_path or '（未填寫）'}"}
        if engine == "basalt" or model_path.lower().endswith(".basalt"):
            eng_name = "basalt"
            extra = _filter_basalt_args(extra_args)
            extra_low = {t.split("=", 1)[0].lower() for t in extra}
            cmd = [bin_path, "serve", model_path, "--host", "127.0.0.1", "--port", str(use_port)]
            if "--max-context" not in extra_low:
                cmd.extend(["--max-context", "32768"])
            if "--fit-max-tokens" not in extra_low:
                cmd.append("--fit-max-tokens")
            cmd.extend(extra)
            bp = Path(bin_path).resolve()
            cwd = str(bp.parent.parent if bp.parent.name.lower() == "bin" else bp.parent)
        else:
            eng_name = "llama"
            extra = shlex.split(extra_args, posix=(os.name != "nt")) if extra_args.strip() else []
            cmd = [bin_path, "-m", model_path, "--host", "127.0.0.1", "--port", str(use_port), *(extra or ["-ngl", "99", "-c", "16384", "-fa", "on"])]
            cwd = str(Path(bin_path).resolve().parent)
        model_label = Path(model_path).stem

    log_path = Path(tempfile.gettempdir()) / f"t2vn_local_llm_{use_port}.log"
    try:
        log_fp = open(log_path, "w", encoding="utf-8", errors="replace")
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=log_fp, stderr=subprocess.STDOUT, creationflags=creation)
    except Exception as exc:
        return {"ok": False, "message": f"啟動失敗：{exc}"}

    # 等待 1.5 秒確認沒有因參數錯誤（例如 Basalt 旗標檢查）立即閃退
    time.sleep(1.5)
    rc = proc.poll()
    if rc is not None:
        try:
            log_fp.close()
        except Exception:
            pass
        tail = ""
        try:
            lines = [ln.strip() for ln in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            tail = " | ".join(lines[-3:])[:240]
        except Exception:
            pass
        return {"ok": False, "message": f"{eng_name} 啟動後立即結束（代碼 {rc}）：{tail or '請檢查啟動參數與執行檔路徑'}"}

    _LOCAL_PROC.update({"proc": proc, "engine": eng_name, "model": model_label, "port": use_port, "log": str(log_path)})
    _CACHE["at"] = 0.0
    return {"ok": True, "engine": eng_name, "model": model_label, "port": use_port, "message": f"已啟動 {eng_name}：{model_label}（埠 {use_port}，載入模型約需 10–30 秒）"}


def _port_from_url(base_url: str, default: int = 8080) -> int:
    try:
        from urllib.parse import urlparse
        p = urlparse((base_url or "").strip())
        return int(p.port or default)
    except Exception:
        return default


def _find_llm_pids_on_port(port: int) -> list[int]:
    """安全查找佔用指定 port 的本機 LLM 行程（僅限映像名含 llama / basalt，絕不誤殺其他程式）。"""
    if os.name != "nt" or not port:
        return []
    pids: set[int] = set()
    try:
        out = subprocess.check_output(
            ["netstat", "-ano", "-p", "TCP"],
            text=True, errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5,
        )
        needle = f":{int(port)}"
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[3].upper() == "LISTENING" and parts[1].endswith(needle):
                try:
                    pids.add(int(parts[4]))
                except ValueError:
                    pass
    except Exception:
        return []
    verified: list[int] = []
    for pid in pids:
        try:
            info = subprocess.check_output(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                text=True, errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=5,
            )
            img = info.strip().split(",")[0].strip('"').lower()
            if "llama" in img or img.startswith("basalt"):
                verified.append(pid)
        except Exception:
            continue
    return verified


def _kill_llm_on_port(port: int) -> int:
    pids = _find_llm_pids_on_port(port)
    killed = 0
    for pid in pids:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F", "/T"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=8,
            )
            killed += 1
        except Exception:
            continue
    return killed


def stop_local_engine(*, port: int = 8080, force_port: bool = True) -> dict[str, Any]:
    """停止本機 LLM（含工作台託管行程與同埠外部 llama-server / Basalt）並釋放 VRAM。"""
    had = _LOCAL_PROC.get("proc") is not None and _LOCAL_PROC["proc"].poll() is None
    use_port = int(port or _LOCAL_PROC.get("port") or 8080)
    _cleanup_proc()
    killed_ext = _kill_llm_on_port(use_port) if force_port else 0
    _CACHE["at"] = 0.0
    stopped = had or killed_ext > 0
    msg = (
        f"已停止本機 LLM（埠 {use_port}）並釋放 VRAM"
        if stopped else f"埠 {use_port} 目前沒有執行中的 llama-server／Basalt 行程"
    )
    return {"ok": True, "stopped": stopped, "killed_external": killed_ext, "message": msg}


def release_vram(config: Any, *, include_comfy: bool = True) -> dict[str, Any]:
    """一鍵釋放 VRAM：優先卸載／停止本機 LLM（llama.cpp / Basalt），若 ComfyUI 在線也順手釋放。"""
    overrides = getattr(config, "llm_overrides", None) or {}
    ll_cfg = overrides.get("llamacpp") if isinstance(overrides, dict) else {}
    ll_url = (ll_cfg or {}).get("base_url") or "http://127.0.0.1:8080/v1"
    rt_cfg = getattr(config, "local_runtime", None) or {}
    port = int(rt_cfg.get("port") or _port_from_url(ll_url, 8080))
    ll_res = stop_local_engine(port=port, force_port=True)

    msgs: list[str] = []
    if ll_res["stopped"]:
        msgs.append(f"已停止本機 LLM（埠 {port}）釋放顯存")
    comfy_res: dict[str, Any] = {"ok": False}
    if include_comfy:
        comfy_url = getattr(config, "comfyui_base_url", "") or "http://127.0.0.1:8188"
        if probe_comfyui(comfy_url).get("ready"):
            comfy_res = free_comfy_vram(comfy_url)
            if comfy_res.get("ok"):
                msgs.append("已同步釋放 ComfyUI VRAM")
    _CACHE["at"] = 0.0
    if not msgs:
        msgs.append(ll_res["message"])
    return {
        "ok": bool(ll_res["stopped"] or comfy_res.get("ok")),
        "llm_stopped": bool(ll_res["stopped"]),
        "comfy_freed": bool(comfy_res.get("ok")),
        "message": "；".join(msgs),
    }
