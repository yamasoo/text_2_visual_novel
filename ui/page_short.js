/* 視覺實驗室「短篇小說匯入」：CS JSON／MD／純文字 → 簡易人物卡＋多幕分鏡 → 產圖 → 多幕 AVG HTML → 一鍵轉路線 A。
   #/lab/short[/<short_id>] */
"use strict";

const shortTrackers = new Set();

FE.PAGES["lab/short"] = async (ctx) => {
  const base = "/api/lab/short";
  const stopAll = () => { for (const t of shortTrackers) t.close(); shortTrackers.clear(); };
  stopAll();
  ctx.signal.addEventListener("abort", stopAll, { once: true });
  ctx.crumbs([{ label: "書架", href: "#/" }, { label: "短篇小說匯入" }]);

  const data = await api(base, { signal: ctx.signal });
  const adultEnabled = Boolean(data.adult_mode || (window.T2VN_FEATURES || {}).adult_mode);
  const go = (id) => {
    const target = id ? `#/lab/short/${id}` : "#/lab/short";
    if (location.hash === target) FE.route(); else FE.go(target);
  };

  /* ---- 新增短篇卡片（支援 .json / .md / .txt 上傳或貼上） ---- */
  const titleIn = h("input", { placeholder: "短篇標題（留空會自動從檔案讀取）", style: "width:min(360px,100%)" });
  const textIn = h("textarea", { rows: 6, placeholder: "貼上 Chat Studio 匯出的 JSON／Markdown，或純文字小說正文…", style: "width:100%" });
  let pickedName = "";
  const fileIn = h("input", {
    type: "file",
    accept: ".json,.md,.txt,text/plain,application/json",
    onchange: async (e) => {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      pickedName = f.name;
      textIn.value = await f.text();
      if (!titleIn.value.trim()) titleIn.value = f.name.replace(/\.[^.]+$/, "");
      toast("已讀入 " + f.name);
    },
  });
  const createCard = h("div", { class: "card stack" },
    h("h2", { style: "margin:0" }, "匯入新短篇"),
    h("div", { class: "small muted" }, "支援 Chat Studio 匯出的 .json／.md（自動濾除對話標頭與選項、抽取角色設定與 PIXIV 標籤）或純文字正文。"),
    h("div", { class: "row", style: "flex-wrap:wrap;gap:8px" }, titleIn, fileIn),
    textIn,
    h("div", { class: "row" }, h("button", {
      class: "primary",
      onclick: async () => {
        try {
          const created = await api(base, { body: { title: titleIn.value.trim(), raw_text: textIn.value, filename: pickedName } });
          toast("已匯入：" + created.title);
          go(created.id);
        } catch (err) { fail(err); }
      },
    }, "建立短篇專案")));

  const wanted = (ctx.args && ctx.args[0]) || "";
  const listCard = h("div", { class: "card stack" },
    h("h2", { style: "margin:0" }, `已有短篇（${data.items.length}）`),
    data.items.length
      ? h("div", { class: "stack" }, data.items.map((it) => h("div", { class: "row", style: "justify-content:space-between;gap:8px;flex-wrap:wrap" },
          h("a", { href: `#/lab/short/${it.id}` }, h("strong", {}, it.title), " ", h("span", { class: "small muted" }, `（${it.chars} 字 · ${it.scenes || it.segments} 幕）`)),
          h("div", { class: "row" },
            badge(it.source_format || "plain", ""),
            it.images_ready ? badge(`圖 ${it.images_ready}/${it.scenes}`, "ok") : "",
            it.html ? badge("HTML", "ok") : "",
            it.promoted_book ? badge("已進路線 A", "info") : ""))))
      : h("div", { class: "small muted" }, "還沒有匯入任何短篇。"));

  // 沒帶 ID（#/lab/short）時只顯示「已有短篇清單」與「匯入新短篇」；點進任一篇（#/lab/short/<id>）才開啟工作區
  if (!wanted) {
    ctx.view(h("h1", {}, "短篇小說匯入"), listCard, createCard);
    return;
  }

  let meta;
  try {
    meta = await api(`${base}/${wanted}`, { signal: ctx.signal });
  } catch (err) {
    ctx.view(h("h1", {}, "短篇小說匯入"), listCard, createCard);
    return;
  }
  ctx.crumbs([{ label: "書架", href: "#/" }, { label: "短篇小說匯入", href: "#/lab/short" }, { label: meta.title }]);

  const plan = meta.plan;
  const statusEl = h("div", { class: "small muted" }, "");
  const say = (t) => { statusEl.textContent = t; };
  const busy = (f) => { for (const b of document.querySelectorAll(".sh-btn")) b.disabled = f; };
  const btn = (label, fn, cls) => h("button", {
    class: `sm sh-btn ${cls || ""}`,
    onclick: async () => { busy(true); try { await fn(); } catch (err) { fail(err); } finally { busy(false); } },
  }, label);

  function track(job, doneText, onDone) {
    Panel.attach(job.id);
    busy(true);
    say("任務進行中…");
    const tracker = FE.jobs.watch(job.id, {
      base: "/api/fe-jobs",
      onupdate: () => {},
      onend: (ended) => {
        shortTrackers.delete(tracker);
        busy(false);
        if (ended.status === "done") {
          toast(doneText);
          if (onDone) onDone(ended);
          else FE.route();
        } else {
          say(ended.error || "任務已結束");
        }
      },
    });
    shortTrackers.add(tracker);
  }

  /* ---- 步驟 ①：清洗後正文與參考標籤 ---- */
  const s1 = foldCard(`① 匯入正文（${meta.prose.length} 字 · ${meta.prose_segments.length} 段 · ${meta.source_format}）`, { tone: "main", open: !plan },
    meta.setup_text ? h("div", {}, h("div", { class: "small muted" }, "抽取出的角色／背景設定"), h("pre", { class: "log", style: "max-height:140px;overflow:auto" }, meta.setup_text)) : "",
    meta.reference_tags && meta.reference_tags.length ? h("div", { class: "small" }, "參考標籤：", h("code", {}, meta.reference_tags.slice(0, 30).join(", "))) : "",
    h("pre", { class: "log", style: "max-height:200px;overflow:auto" }, meta.prose));

  /* ---- 步驟 ②：簡易人物卡＋多幕分鏡 ---- */
  const llmFlag = h("input", { type: "checkbox", checked: true });
  const r18Flag = h("input", { type: "checkbox", checked: adultEnabled });
  const countIn = h("input", { type: "number", min: 2, max: 8, value: (plan && plan.scenes && plan.scenes.length) || Math.min(6, Math.max(3, meta.prose_segments.length)), style: "width:68px" });
  const aspectSel = h("select", {},
    h("option", { value: "landscape", selected: !plan || plan.aspect !== "portrait" }, "橫幅 16:9（1344×768，VN 全畫面標準）"),
    h("option", { value: "portrait", selected: Boolean(plan && plan.aspect === "portrait") }, "直幅 3:4（896×1152，手機／海報）"));
  const engineSel = h("select", {},
    h("option", { value: "", selected: !plan || !plan.prompt_engine }, "自動（依 ComfyUI 預設 profile）"),
    h("option", { value: "anima", selected: Boolean(plan && plan.prompt_engine === "anima") }, "Anima（精算性別標籤＋自然語言）"),
    h("option", { value: "moss", selected: Boolean(plan && plan.prompt_engine === "moss") }, "MOSS-Image（Layout JSON 多人防混）"));
  const styleSel = h("select", {}, h("option", { value: "" }, "依設定頁預設畫風"));
  api("/api/lab/styles").then((r) => {
    const curSt = (plan && plan.style_preset) || (r && r.default_preset) || "";
    styleSel.replaceChildren(...((r && r.presets) || []).map((p) => h("option", { value: p.id, selected: p.id === curSt }, p.label)));
  }).catch(() => {});
  const castBox = h("textarea", { rows: 6, style: "width:100%;font-family:monospace;font-size:12px" }, plan ? JSON.stringify(plan.cast || [], null, 2) : "[]");
  const scenesBox = h("textarea", { rows: 10, style: "width:100%;font-family:monospace;font-size:12px" }, plan ? JSON.stringify(plan.scenes || [], null, 2) : "[]");
  const recomposeFlag = h("input", { type: "checkbox", checked: true });

  const totalBeats = plan ? (plan.scenes || []).reduce((n, sc) => n + ((sc.script || []).length), 0) : 0;
  const s2 = foldCard(`② 簡易人物卡＋多幕分鏡（${plan ? `${plan.cast.length} 角 · ${plan.scenes.length} 幕 · ${totalBeats} 句 · ${(plan.prompt_engine || "anima").toUpperCase()} · ${plan.source}` : "尚未產生"}）`, { tone: "ai", open: !plan },
    h("div", { class: "row", style: "flex-wrap:wrap;gap:12px;align-items:center" },
      h("label", { class: "small" }, llmFlag, " 用 AI 兩階段分段分鏡（先抽資產表→逐幕展開完整台詞）"),
      h("label", { class: "small" }, "提示詞格式 ", engineSel),
      h("label", { class: "small" }, "基礎畫風 ", styleSel),
      h("label", { class: "small" }, "畫面比例 ", aspectSel),
      h("label", { class: "small" }, "目標幕數 ", countIn),
      adultEnabled ? h("label", { class: "small" }, r18Flag, " 成人向（NSFW，建議右側選本機無審查模型）") : "",
      btn(plan ? "重新產生分鏡" : "產生人物卡與分鏡", async () => {
        say(llmFlag.checked ? "AI 正在兩階段分段分鏡（先抽資產表，再逐幕展開台詞與構圖，請稍候）…" : "產生規則版分幕…");
        const r = await api(`${base}/${meta.id}/plan`, {
          body: {
            use_llm: llmFlag.checked,
            aspect: aspectSel.value,
            prompt_engine: engineSel.value,
            style_preset: styleSel.value,
            rating: (adultEnabled && r18Flag.checked) ? "r18" : "all",
            scene_count: Number(countIn.value) || 5,
            executor: window.Executors ? Executors.value() : "",
          },
        });
        if (r.plan && r.plan.llm_error) toast("AI 失敗已退回規則版：" + r.plan.llm_error, "bad");
        else toast("分段分鏡完成");
        FE.route();
      }, "primary")),
    plan ? h("div", { class: "stack" },
      (plan.source === "rules" || plan.llm_error) ? h("div", { class: "card", style: "margin:0;padding:8px 12px;border-color:#d63031;background:var(--bad-soft)" },
        h("strong", { style: "color:#d63031" }, "⚠ 目前為規則版分鏡" + (plan.llm_error ? `（AI 失敗：${plan.llm_error}）` : "")),
        h("div", { class: "small muted" }, "若為成人向文本遭雲端模型拒絕、或本機模型尚未啟動，請先啟動本機無審查模型並在右側「執行者」切換後按「重新產生分鏡」。")) : "",
      h("div", { class: "small muted" }, "簡易人物卡 JSON（core_tags 鎖定外貌、default_outfit 為預設服裝，可在各幕 outfit_overrides 覆寫）："),
      castBox,
      h("div", { class: "small muted" }, "多幕分鏡 JSON（多人圍觀請寫 crowd_tags，如 faceless male, background people）："),
      scenesBox,
      h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;align-items:center" },
        h("label", { class: "small" }, recomposeFlag, " 存檔時依人物卡與所選引擎重組每幕 prompt"),
        btn("儲存人物卡與分鏡", async () => {
          await api(`${base}/${meta.id}/plan`, {
            method: "PUT",
            body: {
              aspect: aspectSel.value,
              prompt_engine: engineSel.value || (plan && plan.prompt_engine) || "anima",
              style_preset: styleSel.value,
              cast: JSON.parse(castBox.value),
              scenes: JSON.parse(scenesBox.value),
              recompose_prompts: recomposeFlag.checked,
            },
          });
          toast("已儲存分鏡");
          FE.route();
        }, "primary"),
        h("a", { class: "sm", href: `${base}/${meta.id}/markdown`, target: "_blank", style: "margin-left:auto" }, "下載 Markdown 分鏡表"))) : "");

  /* ---- 步驟 ③：批次產圖、部位偵測定位檢視／微調與送進圖文差分 AVG ---- */
  const anchorEditorHost = h("div", { style: "margin-top:10px" });
  const ANCHOR_META = {
    blush: { label: "臉紅", color: "#ff5c93" },
    splash: { label: "飛濺", color: "#38bdf8" },
    loupe: { label: "放大鏡", color: "#f59e0b" },
  };
  function openAnchorEditor(sc) {
    const curAnchors = JSON.parse(JSON.stringify(sc.fx_anchors || {}));
    const detParts = sc.detected_parts || {};
    let pickTarget = "";
    const overlay = h("div", { style: "position:absolute;inset:0;pointer-events:none" });
    const infoTxt = h("span", { class: "small muted" }, "");
    const redrawDots = () => {
      const nodes = [];
      // 畫偵測到的部位淺框（臉／胸／下陰等）方便參考
      for (const [pk, boxes] of Object.entries(detParts)) {
        for (const b of (boxes || [])) {
          if (!Array.isArray(b) || b.length < 4) continue;
          nodes.push(h("div", {
            style: `position:absolute;left:${(b[0] * 100).toFixed(2)}%;top:${(b[1] * 100).toFixed(2)}%;width:${((b[2] - b[0]) * 100).toFixed(2)}%;height:${((b[3] - b[1]) * 100).toFixed(2)}%;border:1.5px dashed rgba(255,255,255,0.75);box-sizing:border-box;background:rgba(255,255,255,0.06)`,
          }, h("span", { style: "position:absolute;left:2px;top:0;font-size:10px;color:#fff;background:rgba(0,0,0,0.55);padding:0 3px;border-radius:2px" }, pk)));
        }
      }
      // 畫實際特效定位點（臉紅／飛濺／放大鏡）
      const summary = [];
      for (const [k, m] of Object.entries(ANCHOR_META)) {
        const pt = curAnchors[k];
        if (!Array.isArray(pt) || pt.length < 2) continue;
        const x = Math.max(0, Math.min(1, Number(pt[0])));
        const y = Math.max(0, Math.min(1, Number(pt[1])));
        summary.push(`${m.label}(${Math.round(x * 100)}%,${Math.round(y * 100)}%)`);
        nodes.push(h("div", {
          style: `position:absolute;left:${(x * 100).toFixed(2)}%;top:${(y * 100).toFixed(2)}%;transform:translate(-50%,-50%);width:14px;height:14px;border-radius:50%;background:${m.color};border:2px solid #fff;box-shadow:0 0 6px rgba(0,0,0,.7)`,
        }, h("span", {
          style: `position:absolute;left:16px;top:-4px;white-space:nowrap;font-size:11px;font-weight:700;color:#fff;background:${m.color};padding:1px 5px;border-radius:4px`,
        }, m.label)));
      }
      overlay.replaceChildren(...nodes);
      infoTxt.textContent = pickTarget
        ? `請點擊圖片指定「${ANCHOR_META[pickTarget].label}」位置`
        : (summary.length ? `目前定位：${summary.join(" · ")}` : "尚未偵測或指定定位點");
    };
    const imgEl = h("img", {
      src: `${base}/file?path=${encodeURIComponent(`${meta.id}/scene_${sc.id}.png`)}&t=${Date.now()}`,
      style: "display:block;width:auto;height:auto;max-width:100%;max-height:420px;object-fit:contain;border-radius:6px",
      onclick: (e) => {
        if (!pickTarget) return;
        const r = imgEl.getBoundingClientRect();
        if (!r.width || !r.height) return;
        curAnchors[pickTarget] = [
          Math.max(0, Math.min(1, Number(((e.clientX - r.left) / r.width).toFixed(3)))),
          Math.max(0, Math.min(1, Number(((e.clientY - r.top) / r.height).toFixed(3)))),
        ];
        pickTarget = "";
        imgEl.style.cursor = "";
        redrawDots();
      },
    });
    const pickBtn = (key, cls) => h("button", {
      class: `sm ${cls || ""}`,
      onclick: () => {
        pickTarget = pickTarget === key ? "" : key;
        imgEl.style.cursor = pickTarget ? "crosshair" : "";
        redrawDots();
      },
    }, `點圖改「${ANCHOR_META[key].label}」`);
    redrawDots();
    anchorEditorHost.replaceChildren(h("div", { class: "card stack", style: "border-color:var(--accent,#3b82f6)" },
      h("div", { class: "row", style: "justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px" },
        h("strong", {}, `定位檢視與微調 · ${sc.id} ${sc.title}`),
        h("button", { class: "sm ghost", onclick: () => anchorEditorHost.replaceChildren() }, "關閉")),
      h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center" },
        btn("重新自動偵測這幕", async () => {
          const r = await api(`${base}/${meta.id}/detect-parts`, { body: { ids: [sc.id] } });
          const next = (r.scenes || []).find((x) => x.id === sc.id);
          if (next) {
            sc.detected_parts = next.detected_parts || {};
            sc.fx_anchors = next.fx_anchors || {};
            sc.face_box = next.face_box;
          }
          toast(`${sc.id} 偵測完成：${(r.updated && r.updated[sc.id] && r.updated[sc.id].length) ? r.updated[sc.id].join("、") : "未偵測到部位"}`, "ok");
          openAnchorEditor(sc);
        }, "primary"),
        pickBtn("blush", "adult"),
        adultEnabled ? pickBtn("splash", "adult") : "",
        pickBtn("loupe", "primary"),
        btn("儲存這幕定位", async () => {
          const r = await api(`${base}/${meta.id}/scene/${sc.id}/anchors`, { method: "PUT", body: { fx_anchors: curAnchors } });
          sc.fx_anchors = r.fx_anchors;
          toast(`已儲存 ${sc.id} 定位（記得重新封裝 HTML 生效）`, "ok");
        }, "ok"),
        infoTxt),
      h("div", { style: "position:relative;display:inline-block;align-self:flex-start;max-width:100%" }, imgEl, overlay)));
  }

  function openPromptEditor(sc) {
    const pTa = h("textarea", { rows: 6, style: "width:100%;font-family:monospace;font-size:12px" }, sc.prompt || "");
    if (window.attachTagComplete) window.attachTagComplete(pTa);
    const csSel = h("select", {}, [
      ["", "自動判斷"], ["clothed", "正常著衣 (clothed)"], ["disheveled", "衣衫凌亂 (disheveled)"],
      ["half_nude", "半裸脫卸 (half_nude)"], ["nude", "全裸 (nude)"],
    ].map(([v, l]) => h("option", { value: v, selected: (sc.clothing_state || "") === v }, l)));
    const saveOnly = async () => {
      const r = await api(`${base}/${meta.id}/scene/${sc.id}/prompt`, {
        method: "PUT",
        body: { prompt: pTa.value.trim(), clothing_state: csSel.value },
      });
      sc.prompt = r.prompt;
      sc.clothing_state = r.clothing_state;
      toast(`已儲存 ${sc.id} 的出圖 Prompt`, "ok");
    };
    anchorEditorHost.replaceChildren(h("div", { class: "card stack", style: "border-color:#e67e22" },
      h("div", { class: "row", style: "justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px" },
        h("strong", {}, `修改單幕 Prompt 並重畫 · ${sc.id} ${sc.title}`),
        h("button", { class: "sm ghost", onclick: () => anchorEditorHost.replaceChildren() }, "關閉")),
      h("div", { class: "small muted" }, "直接修改下方送給 ComfyUI 的正向提示詞（若為 MOSS-Image 請維持 JSON 格式）；服裝階段也會影響負向提示詞（nude 會自動壓掉衣物）。"),
      pTa,
      h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;align-items:center" },
        h("label", { class: "small" }, "服裝階段 ", csSel),
        btn("僅儲存 Prompt", saveOnly, "primary"),
        btn("儲存並重畫這幕（ComfyUI）", async () => {
          await saveOnly();
          track(await api(`${base}/${meta.id}/images`, { body: { ids: [sc.id] } }), `${sc.id} 重畫完成`);
        }, "gen"))));
  }

  const videoList = meta.videos || [];
  const videoSet = new Set(videoList.map((v) => v.name));
  const fullVideos = videoList.filter((v) => v.kind === "full");
  const sceneVideoCount = videoList.filter((v) => v.kind === "scene").length;
  const vTurbo = h("input", { type: "checkbox", checked: true });
  const vTiledVae = h("input", { type: "checkbox", checked: true });
  const vForce = h("input", { type: "checkbox", checked: false });
  const vTrans = h("select", {}, [
    ["crossfade", "淡化轉場 (crossfade)"],
    ["cut", "無縫硬切 (cut)"],
  ].map(([v, l]) => h("option", { value: v }, l)));
  const vFade = h("input", { type: "number", min: 0.1, max: 2.0, step: 0.05, value: 0.35, style: "width:58px" });

  // 共用晶片工具（與單圖頁面一致）
  const appendAnimTag = (inputEl, text) => {
    const cur = String(inputEl.value || "").trim();
    if (!cur) { inputEl.value = text; return; }
    const parts = cur.split(",").map((s) => s.trim()).filter(Boolean);
    if (parts.includes(text)) {
      inputEl.value = parts.filter((s) => s !== text).join(", ");
    } else {
      parts.push(text);
      inputEl.value = parts.join(", ");
    }
  };
  const animChipRow = (label, chips, targetEl) => h("div", { class: "row", style: "flex-wrap:wrap;gap:4px;align-items:center" },
    h("span", { class: "small muted", style: "min-width:60px" }, label),
    ...chips.map(([lbl, val]) => h("button", {
      type: "button",
      class: "btn small",
      style: "padding:1px 6px;font-size:11px",
      onclick: () => appendAnimTag(targetEl, val),
    }, lbl)));

  const estimateSceneDuration = (sc) => {
    const lines = sc.script || [];
    const totalChars = lines.reduce((sum, ln) => {
      const text = typeof ln === "string" ? ln : String(ln.text || ln.line || "");
      return sum + text.replace(/\s+/g, "").length;
    }, 0);
    if (totalChars <= 0) return 5;
    return Math.max(3, Math.min(15, Math.ceil(totalChars / 4.0 + 0.5)));
  };

  let activeAnimSceneId = (plan && plan.scenes && plan.scenes[0]) ? plan.scenes[0].id : "";
  const animTabHost = h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center" });
  const animBodyHost = h("div", {});

  const buildSceneAnimWorkbench = (sc, idx) => {
    const vc = sc.video || {};
    const clipName = `scene_${sc.id}.mp4`;
    const hasClip = videoSet.has(clipName);
    const prevSc = idx > 0 && plan && plan.scenes ? plan.scenes[idx - 1] : null;

    const durIn = h("input", { type: "number", min: 2, max: 15, step: 1, value: vc.duration_sec ?? 5, style: "width:60px" });
    const sizeSel = h("select", {}, [
      ["auto", "自動安全畫布 (~0.44MP)"],
      ["auto_hd", "自動進階畫布 (~0.60MP)"],
      ["832x480", "832×480 (16:9)"],
      ["736x576", "736×576 (4:3)"],
      ["576x736", "576×736 (3:4)"],
      ["480x832", "480×832 (9:16)"],
      ["640x640", "640×640 (1:1)"],
    ].map(([v, l]) => h("option", { value: v, selected: (vc.size || "auto") === v }, l)));
    const audSel = h("select", {}, [
      ["off", "靜音（推薦：後製接 TTS/配樂）"],
      ["ambient", "僅環境音"],
      ["full", "原生影音"],
    ].map(([v, l]) => h("option", { value: v, selected: (vc.audio_mode || "off") === v }, l)));
    const presetSel = h("select", {}, [
      ["gentle_idle", "輕微呼吸／髮絲飄動"],
      ["forward_back", "前後律動／推進往復"],
      ["vertical_bounce", "上下起伏／垂直律動"],
      ["side_sway", "左右搖擺／橫向律動"],
      ["lean_in", "向前傾身／靠近鏡頭"],
      ["lean_back", "向後仰身／遠離鏡頭"],
      ["circular_roll", "環狀起伏／柔波轉動"],
      ["custom", "自訂動作描述"],
    ].map(([v, l]) => h("option", { value: v, selected: (vc.motion_preset || "gentle_idle") === v }, l)));
    const paceSel = h("select", {}, [
      ["slow", "緩慢／輕柔"],
      ["medium", "適中／自然"],
      ["fast", "急促／強烈"],
    ].map(([v, l]) => h("option", { value: v, selected: (vc.motion_pace || "medium") === v }, l)));
    const camSel = h("select", {}, [
      ["locked", "鎖定機位"],
      ["subtle", "微幅呼吸"],
      ["handheld", "手持跟拍"],
      ["intense", "劇烈運鏡"],
    ].map(([v, l]) => h("option", { value: v, selected: (vc.camera_intensity || "subtle") === v }, l)));

    const actIn = h("input", {
      type: "text",
      value: vc.subject_action || "",
      placeholder: "主體動作敘述（建議英文，如 blinks gently and brushes hair aside）",
      style: "flex:1;min-width:220px",
    });
    const camIn = h("input", {
      type: "text",
      value: vc.camera_note || "",
      placeholder: "鏡頭／運鏡細節（建議英文，如 the camera pushes in with small amplitude at slow speed）",
      style: "flex:1;min-width:220px",
    });
    const sndIn = h("input", {
      type: "text",
      value: vc.sound_note || "",
      placeholder: "聲音／環境音（建議英文，對應 overall_soundscape）",
      style: "flex:1;min-width:220px",
    });
    const voiceLangSel = h("select", {}, [
      ["Chinese", "中文 [Chinese]"],
      ["Japanese", "日文 [Japanese]"],
      ["English", "英文 [English]"],
      ["Korean", "韓文 [Korean]"],
    ].map(([v, l]) => h("option", { value: v, selected: (vc.voice_lang || "Chinese") === v }, l)));
    const voiceStyleIn = h("input", {
      type: "text",
      value: vc.voice_style || "",
      placeholder: "語氣／音色（英文，如 in a soft whisper）",
      style: "width:180px",
    });
    const voiceNoteIn = h("input", {
      type: "text",
      value: vc.voice_note || "",
      placeholder: "選填台詞（直接填原文或從左側點「填入 <d>」）",
      style: "flex:1;min-width:200px",
    });
    const bgmSel = h("select", {}, [
      ["none", "無配樂（N/A）"],
      ["jazz", "Jazz 爵士"],
      ["blues", "藍調 Blues"],
      ["rock", "Rock 搖滾"],
      ["piano", "鋼琴 Piano"],
      ["violin", "提琴 Violin"],
    ].map(([v, l]) => h("option", { value: v, selected: (vc.bgm_style || "none") === v }, l)));
    const bgmTempoSel = h("select", {}, [
      ["slow", "慢"],
      ["medium", "中"],
      ["fast", "快"],
    ].map(([v, l]) => h("option", { value: v, selected: (vc.bgm_tempo || "medium") === v }, l)));
    const promptTa = h("textarea", {
      rows: 2,
      placeholder: "選填：自訂英文 Prompt（留空則依上述設定與本幕分鏡自動組裝）",
      style: "width:100%;font-family:var(--mono,monospace);font-size:12px",
    }, vc.prompt || "");

    const extModeSel = h("select", {}, [
      ["pingpong", "來回無縫（pingpong）"],
      ["loop", "單向循環（loop）"],
    ].map(([v, l]) => h("option", { value: v, selected: (vc.extended_mode || "pingpong") === v }, l)));
    const extSecIn = h("input", {
      type: "number",
      min: 2,
      max: 120,
      step: 1,
      value: vc.extended_duration_sec || estimateSceneDuration(sc),
      style: "width:62px",
    });

    const saveCfg = async () => {
      const r = await api(`${base}/${meta.id}/scene/${sc.id}/video-config`, {
        body: {
          duration_sec: Number(durIn.value) || 5,
          size: sizeSel.value,
          motion_preset: presetSel.value,
          motion_pace: paceSel.value,
          camera_intensity: camSel.value,
          audio_mode: audSel.value,
          subject_action: actIn.value.trim(),
          camera_note: camIn.value.trim(),
          sound_note: sndIn.value.trim(),
          voice_lang: voiceLangSel.value,
          voice_style: voiceStyleIn.value.trim(),
          voice_note: voiceNoteIn.value.trim(),
          bgm_style: bgmSel.value,
          bgm_tempo: bgmTempoSel.value,
          prompt: promptTa.value.trim(),
        },
      });
      sc.video = r.video;
      return r.video;
    };

    const scriptLines = sc.script || [];
    const extClipName = `scene_${sc.id}_ext.mp4`;
    const hasExtClip = videoSet.has(extClipName);
    const scriptPanel = scriptLines.length
      ? h("details", { open: "", style: "border:1px solid var(--line);border-radius:6px;padding:6px 8px" },
          h("summary", { class: "small", style: "cursor:pointer;font-weight:600" }, `本幕台詞（${scriptLines.length} 句）`),
          h("div", { class: "stack", style: "gap:5px;max-height:220px;overflow-y:auto;margin-top:6px" },
            ...scriptLines.map((ln) => {
              const speaker = (ln && typeof ln === "object") ? String(ln.speaker || "旁白") : "旁白";
              const text = (ln && typeof ln === "object") ? String(ln.text || ln.line || "") : String(ln || "");
              if (!text.trim()) return "";
              return h("div", { class: "row small", style: "gap:6px;align-items:flex-start;border-bottom:1px dashed var(--line);padding-bottom:4px" },
                h("div", { style: "flex:1;line-height:1.4" },
                  h("strong", {}, `${speaker}：`),
                  text),
                h("button", {
                  type: "button",
                  class: "btn small",
                  style: "padding:1px 6px;font-size:11px;white-space:nowrap",
                  onclick: () => {
                    voiceNoteIn.value = text.trim();
                    toast("已填入 <d> 台詞欄", "ok");
                  },
                }, "填入 <d>"));
            })))
      : h("div", { class: "small muted" }, "本幕無對白資料。");

    const leftPreview = h("div", { class: "stack", style: "flex:1;min-width:240px;max-width:340px;gap:8px" },
      h("div", { class: "row small", style: "gap:6px;flex-wrap:wrap;align-items:center" },
        h("strong", {}, `${sc.id} · ${sc.title}`),
        badge(`${scriptLines.length} 句`, "info"),
        hasClip ? badge("已有 MP4", "ok") : (vc.status === "error" ? badge("失敗", "bad") : badge("待產出", "")),
        hasExtClip ? badge(`已延展 ${vc.extended_duration_sec || ""}s`, "info") : "",
        vc.needs_reextend ? badge("底片已更新，請重跑延展／混音", "warn") : ""),
      hasClip
        ? h("video", {
            src: `${base}/${meta.id}/video?name=${encodeURIComponent(hasExtClip ? extClipName : clipName)}&t=${Date.now()}`,
            controls: true, loop: true, playsinline: true,
            style: "width:100%;border-radius:6px;background:#000",
          })
        : h("img", {
            src: `${base}/file?path=${encodeURIComponent(`${meta.id}/scene_${sc.id}.png`)}&t=${Date.now()}`,
            style: "width:100%;border-radius:6px;background:#181822;min-height:140px;object-fit:cover",
            onerror: (e) => { e.target.replaceWith(h("div", { class: "small muted", style: "padding:32px 8px;text-align:center;background:#15161f;border-radius:6px" }, "尚未產圖")); },
          }),
      hasClip || vc.source_single_id ? h("div", { class: "row small", style: "gap:8px;flex-wrap:wrap" },
        hasClip ? h("a", { href: `${base}/${meta.id}/video?name=${encodeURIComponent(clipName)}&download=1` }, `⬇ 下載底片`) : "",
        hasExtClip ? h("a", { href: `${base}/${meta.id}/video?name=${encodeURIComponent(extClipName)}&download=1` }, `⬇ 下載延展版`) : "",
        vc.source_single_id ? h("a", { href: `#/lab/single/${vc.source_single_id}` }, `開啟精修專案`) : "") : "",
      h("div", { class: "small muted" }, sc.summary || ""),
      scriptPanel);

    const rightControls = h("div", { class: "stack", style: "flex:2;min-width:320px;gap:8px" },
      h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center" },
        h("label", {}, "底片秒數 ", durIn),
        h("label", {}, "畫布 ", sizeSel),
        h("label", {}, "音訊 ", audSel)),
      h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center" },
        h("label", {}, "動作方向 ", presetSel),
        h("label", {}, "節奏 ", paceSel),
        h("label", {}, "運鏡 ", camSel)),
      h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center" },
        h("span", { class: "small muted", style: "min-width:60px" }, "主體動作"), actIn),
      animChipRow("預設動作", [
        ["眨眼微笑", "blinks gently with a warm subtle smile"],
        ["撩髮甩髮", "hair sways and lifts naturally while brushing strands aside"],
        ["呼吸起伏", "chest rises and falls softly with calm steady breathing"],
        ["轉頭看鏡頭", "turns head slightly toward the camera with eye contact"],
        ["輕咬下唇", "lightly bites lower lip with a shy expression"],
        ["身體前傾", "leans upper body forward smoothly shifting weight"],
        ["身體後仰", "leans back arching shoulders smoothly"],
        ["揮手致意", "waves hand gently toward the viewer"],
        ["輕輕點頭", "nods softly in agreement"],
        ["雙手抱胸", "rests arms comfortably across the chest"],
      ], actIn),
      h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center" },
        h("span", { class: "small muted", style: "min-width:60px" }, "鏡頭/運鏡"), camIn),
      animChipRow("快捷運鏡", [
        ["慢推 Push In", "the camera pushes in with small amplitude at slow speed"],
        ["慢拉 Pull Out", "the camera pulls out with small amplitude at slow speed"],
        ["左搖 Pan Left", "the camera pans left smoothly"],
        ["上仰 Tilt Up", "the camera tilts up gently"],
        ["變焦 Zoom In", "the camera zooms in slightly"],
        ["環繞 Arc", "smooth arc shot around the subject"],
        ["第一人稱 POV", "first-person POV perspective"],
        ["微晃", "the camera shakes slightly"],
        ["強晃", "the camera shakes strongly"],
        ["鎖定機位", "static shot on a tripod"],
      ], camIn),
      h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center" },
        h("span", { class: "small muted", style: "min-width:60px" }, "聲音/環境"), sndIn),
      animChipRow("快捷音景", [
        ["室內安靜", "quiet indoor room tone"],
        ["衣料摩擦", "gentle cloth rustle"],
        ["輕微呼吸", "soft subtle breathing"],
        ["微風聲", "soft breeze rustling"],
        ["窗外雨聲", "gentle rain tapping outside the window"],
        ["完全靜音 N/A", "N/A"],
      ], sndIn),
      h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center" },
        h("span", { class: "small muted", style: "min-width:60px" }, "語音/台詞"), voiceLangSel, voiceStyleIn, voiceNoteIn),
      animChipRow("語氣快捷", [
        ["溫柔低語", "in a soft gentle whisper"],
        ["輕喘氣音", "in a breathless quiet tone"],
        ["平靜旁白(閉嘴)", "in an off-screen voiceover while lips stay closed"],
        ["緊張急促", "in a hurried tense voice"],
      ], voiceStyleIn),
      h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center" },
        h("span", { class: "muted", style: "min-width:60px" }, "BGM 配樂"),
        bgmSel,
        h("label", {}, "節奏 ", bgmTempoSel)),
      promptTa,
      h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center" },
        btn("自動帶入本幕建議", async () => {
          const r = await api(`${base}/${meta.id}/scene/${sc.id}/video-suggest`);
          const sug = (r && r.suggestion) || {};
          if (sug.motion_preset) presetSel.value = sug.motion_preset;
          if (sug.motion_pace) paceSel.value = sug.motion_pace;
          if (sug.camera_intensity) camSel.value = sug.camera_intensity;
          if (sug.subject_action) actIn.value = sug.subject_action;
          if (sug.camera_note) camIn.value = sug.camera_note;
          toast(`已帶入 ${sc.id} 建議動作與運鏡`, "ok");
        }, ""),
        prevSc ? btn(`套用上一幕（${prevSc.id}）設定`, () => {
          const pv = prevSc.video || {};
          if (pv.size) sizeSel.value = pv.size;
          if (pv.audio_mode) audSel.value = pv.audio_mode;
          if (pv.motion_preset) presetSel.value = pv.motion_preset;
          if (pv.motion_pace) paceSel.value = pv.motion_pace;
          if (pv.camera_intensity) camSel.value = pv.camera_intensity;
          if (typeof pv.subject_action === "string") actIn.value = pv.subject_action;
          if (typeof pv.camera_note === "string") camIn.value = pv.camera_note;
          if (typeof pv.sound_note === "string") sndIn.value = pv.sound_note;
          if (pv.voice_lang) voiceLangSel.value = pv.voice_lang;
          if (typeof pv.voice_style === "string") voiceStyleIn.value = pv.voice_style;
          voiceNoteIn.value = "";
          if (pv.bgm_style) bgmSel.value = pv.bgm_style;
          if (pv.bgm_tempo) bgmTempoSel.value = pv.bgm_tempo;
          toast(`已套用 ${prevSc.id} 設定（台詞欄已清空避免重複）`, "ok");
        }, "") : "",
        h("button", {
          type: "button",
          class: "sm",
          title: "依本幕對白字數估算建議秒數（約 4 字／秒 + 0.5 秒留白）",
          onclick: () => {
            const est = estimateSceneDuration(sc);
            extSecIn.value = est;
            toast(`已依對白字數估算 ${sc.id} 延展秒數：${est} 秒`, "ok");
          },
        }, "依對白估算秒數"),
        btn("存設定", async () => {
          await saveCfg();
          toast(`已儲存 ${sc.id} 動畫設定`, "ok");
        }, ""),
        btn("產出本幕 MP4", async () => {
          await saveCfg();
          const j = await api(`${base}/${meta.id}/videos/generate`, {
            body: {
              scene_ids: [sc.id],
              turbo: vTurbo.checked,
              tiled_vae: vTiledVae.checked,
              force: true,
            },
          });
          track(j, `${sc.id} MP4 產出完成`);
        }, "primary")),
      h("div", { class: "stack", style: "gap:6px;padding:8px 10px;border-radius:6px;background:color-mix(in srgb,var(--accent,#3b82f6) 8%,transparent);border-top:1px dashed var(--line)" },
        vc.needs_reextend ? h("div", {
          class: "row small",
          style: "flex-wrap:wrap;gap:8px;align-items:center;padding:6px 8px;border-radius:6px;background:color-mix(in srgb,#f59e0b 18%,transparent);border:1px solid color-mix(in srgb,#f59e0b 55%,transparent)",
        },
          badge("底片已更新，請重跑延展／混音", "warn"),
          hasClip && vc.voice_file ? btn("重跑延展混音（重用既有語音，免重算 TTS）", async () => {
            const j = await api(`${base}/${meta.id}/scene/${sc.id}/video-extend`, {
              body: { mode: extModeSel.value, reuse_voice: true },
            });
            track(j, `${sc.id} 已重用既有語音重新延展混音`);
          }, "primary") : "") : "",
        h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center" },
          h("span", { style: "font-weight:600" }, "省 VRAM 延展＋語音混音（方案 1）："),
          extModeSel,
          h("label", {}, "目標秒數 ", extSecIn),
          hasClip ? btn("延展本幕底片", async () => {
            const j = await api(`${base}/${meta.id}/scene/${sc.id}/video-extend`, {
              body: {
                mode: extModeSel.value,
                target_sec: Number(extSecIn.value) || null,
              },
            });
            track(j, `${sc.id} 延展影片產出完成（合併短片時會自動優先採用）`);
          }, "") : ""),
        (() => {
          const curEng = (vc.voice_engine && vc.voice_engine !== "moss") ? vc.voice_engine : "cosyvoice3";
          const engSel = h("select", {},
            h("option", { value: "cosyvoice3", selected: curEng === "cosyvoice3" }, "CosyVoice 3（ComfyUI 本機，推薦／鎖聲線＋穩語速）"),
            h("option", { value: "edge_tts", selected: curEng === "edge_tts" }, "edge-tts（微軟線上，須連網）"),
            h("option", { value: "sherpa", selected: curEng === "sherpa" }, "Sherpa-TTS（純離線 0 VRAM）"));
          const spkIn = h("input", {
            type: "number", min: 0, max: 999, step: 1,
            value: vc.voice_speaker_id != null ? vc.voice_speaker_id : 0,
            style: "width:54px",
            title: "Sherpa-TTS 聲線 Speaker ID（預設 0）",
          });
          const spkWrap = h("label", { style: engSel.value === "sherpa" ? "" : "display:none" }, "聲線 ID ", spkIn);
          const autoHint = h("span", { class: "small muted", style: engSel.value === "cosyvoice3" ? "" : "display:none" }, "依上方「全篇角色聲線表」對應");
          const hintText = h("div", { class: "small muted" });
          const spdIn = h("input", {
            type: "number", min: 0.5, max: 2.0, step: 0.1,
            value: vc.voice_speed != null ? vc.voice_speed : 1.0,
            style: "width:54px",
            title: "語速（0.5–2.0）",
          });
          const spdWrap = h("label", {}, "預設語速 ", spdIn);
          const syncEng = () => {
            const eng = engSel.value;
            spkWrap.style.display = eng === "sherpa" ? "" : "none";
            autoHint.style.display = eng === "cosyvoice3" ? "" : "none";
            spdWrap.style.display = eng === "cosyvoice3" ? "none" : "";
            if (eng === "cosyvoice3") {
              hintText.textContent = "建議底片「音訊」選「靜音」、「<d>」留空；CosyVoice 3 會套用上方「全篇角色聲線表」的參考音與個別語速，合成 .wav 再延展混音。";
            } else if (eng === "edge_tts") {
              hintText.textContent = "建議底片「音訊」選「靜音」、「<d>」留空；edge-tts 會依男女與旁白自動分派聲線合成 .wav 再延展混音（需連網，文字會送往微軟）。";
            } else {
              hintText.textContent = "建議底片「音訊」選「靜音」、「<d>」留空；Sherpa-TTS 為純 CPU 離線合成（0 VRAM），單一聲線較平淡。";
            }
          };
          engSel.onchange = syncEng;
          syncEng();
          const voiceUrl = vc.voice_file
            ? `${base}/${meta.id}/audio?name=${encodeURIComponent(vc.voice_file)}&t=${Date.now()}`
            : "";
          const mapEntries = vc.voice_map && typeof vc.voice_map === "object" ? Object.entries(vc.voice_map) : [];
          return h("div", { class: "stack", style: "gap:5px" },
            h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center" },
              h("label", {}, "引擎 ", engSel),
              spkWrap,
              autoHint,
              spdWrap,
              scriptLines.length ? btn(`一鍵生成本幕語音（${scriptLines.length} 句）並延展混音`, async () => {
                const j = await api(`${base}/${meta.id}/scene/${sc.id}/video-tts-extend`, {
                  body: {
                    engine: engSel.value,
                    mode: extModeSel.value,
                    speaker_id: Number(spkIn.value) || 0,
                    speed: Number(spdIn.value) || 1.0,
                  },
                });
                track(j, `${sc.id} 語音與延展混音完成`);
              }, "gen") : h("span", { class: "muted" }, "本幕無台詞可合成")),
            hintText,
            mapEntries.length ? h("div", { class: "row small muted", style: "flex-wrap:wrap;gap:6px" },
              "聲線對應：",
              ...mapEntries.map(([spk, vname]) => badge(`${spk} → ${String(vname).replace(/^[a-z]{2}-[A-Z]{2}-/, "").replace(/Neural$/, "")}`, "info"))) : "",
            voiceUrl ? h("div", { class: "row small", style: "gap:8px;align-items:center;flex-wrap:wrap" },
              h("audio", { src: voiceUrl, controls: true, style: "height:28px;max-width:260px" }),
              badge(`${vc.voice_duration_sec || ""}s`, "info"),
              h("a", { href: `${voiceUrl}&download=1` }, "⬇ 下載 .wav")) : "",
            scriptLines.length ? (() => {
              const lineBox = h("div", { class: "stack small", style: "gap:4px;margin-top:6px" }, "展開後載入逐句狀態…");
              const lineAudio = h("audio", { controls: true, style: "height:26px;max-width:240px;display:none" });
              let loaded = false;
              const loadLines = async () => {
                if (loaded) return;
                loaded = true;
                try {
                  const res = await api(`${base}/${meta.id}/scene/${sc.id}/voice-lines`);
                  const items = res.lines || [];
                  if (!items.length) {
                    lineBox.replaceChildren(h("div", { class: "muted" }, "本幕無台詞。"));
                    return;
                  }
                  lineBox.replaceChildren(
                    lineAudio,
                    ...items.map((ln) => h("div", { class: "row", style: "gap:6px;align-items:center;flex-wrap:wrap;padding:3px 6px;border:1px solid var(--line);border-radius:5px" },
                      badge(`#${ln.index}`, "info"),
                      h("strong", {}, ln.speaker),
                      h("span", { style: "flex:1;min-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap", title: ln.text }, ln.text),
                      ln.cached ? h("button", {
                        type: "button", class: "sm ghost", style: "border:1px solid var(--line);padding:1px 6px",
                        onclick: () => {
                          lineAudio.src = `${base}/${meta.id}/scene/${sc.id}/voice-line/file?index=${ln.index}&t=${Date.now()}`;
                          lineAudio.style.display = "";
                          lineAudio.play().catch(() => {});
                        },
                      }, "▶") : badge("無快取", "warn"),
                      h("button", {
                        type: "button", class: "sm", style: "padding:1px 8px",
                        onclick: async () => {
                          const j = await api(`${base}/${meta.id}/scene/${sc.id}/voice-line/regenerate`, {
                            body: { index: ln.index, mode: extModeSel.value, pad_sec: 0.5, gap_sec: 0.35 },
                          });
                          track(j, `${sc.id} 第 ${ln.index} 句已重算並重混`);
                        },
                      }, "重算此句"))));
                } catch (err) {
                  lineBox.replaceChildren(h("div", { class: "bad" }, `讀取逐句快取失敗：${err && err.message ? err.message : err}`));
                }
              };
              const det = h("details", { class: "small", style: "margin-top:4px;padding:6px 8px;border-radius:6px;border:1px dashed var(--line)" },
                h("summary", { style: "cursor:pointer;font-weight:600" }, `逐句語音微調（試聽／單句重算，共 ${scriptLines.length} 句）`),
                h("div", { class: "muted", style: "margin-top:4px" }, "重算某一句會使用新隨機種子覆蓋該句快取，並自動重接本幕語音與延展混音（需先跑過一次本幕完整語音建立快取）。"),
                lineBox);
              det.addEventListener("toggle", () => { if (det.open) loadLines(); });
              return det;
            })() : "");
        })()));

    return h("div", {
      class: "row",
      style: "flex-wrap:wrap;gap:16px;align-items:flex-start;padding:12px;border-radius:8px;background:color-mix(in srgb,var(--card,#fff) 92%,transparent);border:1px solid var(--line)",
    }, leftPreview, rightControls);
  };

  let sAnim = "";
  const renderAnimStudio = (sceneId) => {
    if (!plan || !plan.scenes || !plan.scenes.length) return;
    if (sceneId) activeAnimSceneId = sceneId;
    const idx = Math.max(0, plan.scenes.findIndex((s) => s.id === activeAnimSceneId));
    const curSc = plan.scenes[idx];
    activeAnimSceneId = curSc.id;

    animTabHost.replaceChildren(...plan.scenes.map((sc) => {
      const hasClip = videoSet.has(`scene_${sc.id}.mp4`);
      const needsRe = Boolean(sc.video && sc.video.needs_reextend);
      const isActive = sc.id === activeAnimSceneId;
      return h("button", {
        type: "button",
        class: isActive ? "sm primary" : "sm ghost",
        style: isActive ? "" : (needsRe ? "border:1px solid #f59e0b" : "border:1px solid var(--line)"),
        title: needsRe ? "底片已更新，請重跑延展／混音" : "",
        onclick: () => renderAnimStudio(sc.id),
      }, `${sc.id}${sc.title ? ` · ${sc.title}` : ""}${hasClip ? " ✓" : ""}${needsRe ? " ⚠" : ""}`);
    }));
    animBodyHost.replaceChildren(buildSceneAnimWorkbench(curSc, idx));
  };

  const copyPromptText = async (text) => {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try { await navigator.clipboard.writeText(text); return; } catch (_) {}
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  };

  const sceneCards = plan ? plan.scenes.map((sc) => {
    const pKeys = Object.keys(sc.detected_parts || {});
    const vc = sc.video || {};
    const hasClip = videoSet.has(`scene_${sc.id}.mp4`);
    let hasImg = Boolean(sc.has_image);

    const makeThumb = (ts) => h("img", {
      src: `${base}/file?path=${encodeURIComponent(`${meta.id}/scene_${sc.id}.png`)}&t=${ts}`,
      style: "width:100%;border-radius:6px;background:#181822;min-height:120px;object-fit:cover",
      onerror: (e) => {
        hasImg = false;
        sendSingleBtn.disabled = true;
        sendSingleBtn.title = "請先產圖或上傳底圖";
        e.target.replaceWith(h("div", { class: "small muted", style: "padding:24px 8px;text-align:center;background:#15161f;border-radius:6px" }, "尚未產圖"));
      },
    });

    const thumbHost = h("div", {}, hasImg
      ? makeThumb(Date.now())
      : h("div", { class: "small muted", style: "padding:24px 8px;text-align:center;background:#15161f;border-radius:6px" }, "尚未產圖"));

    const sendSingleBtn = h("button", {
      type: "button",
      class: "sm sh-btn primary",
      disabled: !hasImg,
      title: hasImg ? "將本幕底圖與 Prompt 送至單張動態工作台精修" : "請先產圖或上傳底圖",
      onclick: async () => {
        busy(true);
        try {
          const res = await api(`${base}/${meta.id}/scene/${sc.id}/send-single`, { body: {} });
          toast(`已送至單張動態：${res.single_id}`, "ok");
          FE.go(res.url);
        } catch (err) { fail(err); } finally { busy(false); }
      },
    }, "送單張動態");

    const upImgIn = h("input", {
      type: "file",
      accept: "image/png,image/jpeg,image/webp",
      style: "display:none",
      onchange: async (e) => {
        const f = e.target.files && e.target.files[0];
        if (!f) return;
        busy(true);
        try {
          const b64 = await new Promise((ok, no) => {
            const fr = new FileReader();
            fr.onload = () => ok(String(fr.result || ""));
            fr.onerror = () => no(fr.error || new Error("讀取圖片失敗"));
            fr.readAsDataURL(f);
          });
          const res = await api(`${base}/${meta.id}/scene/${sc.id}/image/upload`, {
            body: { filename: f.name, image_b64: b64 },
          });
          hasImg = true;
          sc.has_image = true;
          sendSingleBtn.disabled = false;
          sendSingleBtn.title = "將本幕底圖與 Prompt 送至單張動態工作台精修";
          thumbHost.replaceChildren(makeThumb(Date.now()));
          toast(`已替換 ${sc.id} 底圖（${res.width}×${res.height}）${res.parts_cleared ? "，已清除舊部位定位" : ""}`, "ok");
        } catch (err) { fail(err); } finally {
          upImgIn.value = "";
          busy(false);
        }
      },
    });

    return h("div", { class: "card stack", style: "width:250px" },
      thumbHost,
      upImgIn,
      h("div", { class: "small" },
        h("strong", {}, `${sc.id} · ${sc.title}`), " ",
        badge(`${(sc.script || []).length} 句`, "info"), " ",
        sc.rating === "r18" ? badge("R18", "warn") : "", " ",
        hasClip ? badge("MP4", "ok") : ""),
      vc.needs_reextend ? h("div", { class: "small" }, badge("底片已更新，請重跑延展／混音", "warn")) : "",
      pKeys.length ? h("div", { class: "small" }, badge(`定位：${pKeys.join("/")}`, "ok")) : "",
      h("div", { class: "small muted", style: "max-height:40px;overflow:hidden" }, sc.summary || ""),
      h("div", { class: "row", style: "flex-wrap:wrap;gap:6px" },
        btn("畫這幕", async () => track(await api(`${base}/${meta.id}/images`, { body: { ids: [sc.id] } }), `${sc.id} 出圖完成`), ""),
        h("button", { class: "sm", onclick: () => openPromptEditor(sc) }, "改 Prompt"),
        h("button", {
          type: "button",
          class: "sm",
          onclick: async () => {
            const pos = String(sc.prompt || "").trim();
            if (!pos) { toast("本幕尚無 Prompt，請先產生分鏡或編輯 Prompt", "warn"); return; }
            const neg = String(sc.negative_prompt || "").trim();
            await copyPromptText(neg ? `${pos}\n\nNegative prompt: ${neg}` : pos);
            toast(`已複製 ${sc.id} 正／負向 Prompt`, "ok");
          },
        }, "複製 Prompt"),
        h("button", { type: "button", class: "sm", onclick: () => upImgIn.click() }, "上傳／替換圖"),
        h("button", { class: "sm primary", onclick: () => openAnchorEditor(sc) }, "定位檢視"),
        h("button", {
          class: "sm ghost",
          onclick: () => {
            renderAnimStudio(sc.id);
            if (sAnim && !sAnim.open) sAnim.open = true;
            if (sAnim && sAnim.scrollIntoView) sAnim.scrollIntoView({ behavior: "smooth", block: "start" });
          },
        }, "動畫設定 →"),
        sendSingleBtn,
        vc.source_single_id ? h("a", { class: "sm", href: `#/lab/single/${vc.source_single_id}` }, "開啟精修專案") : "",
        btn("進圖文差分精修", async () => {
          const res = await api(`${base}/${meta.id}/to-avg/${sc.id}`, { body: {} });
          toast("已送進圖文差分 AVG：" + res.avg_id);
          FE.go(`#/lab/avg/${res.avg_id}`);
        }, "")));
  }) : [];

  const fullVideoPreview = fullVideos.length
    ? h("div", { class: "stack", style: "gap:6px;margin-top:8px" },
        h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center" },
          h("span", { class: "muted" }, "已合併完整短片："),
          ...fullVideos.slice(0, 6).map((fv) => h("a", {
            href: `${base}/${meta.id}/video?name=${encodeURIComponent(fv.name)}&download=1`,
          }, `⬇ ${fv.name}（${fv.size_kb} KB）`))),
        h("video", {
          src: `${base}/${meta.id}/video?name=${encodeURIComponent(fullVideos[0].name)}&t=${Date.now()}`,
          controls: true, loop: true, playsinline: true,
          style: "display:block;max-width:100%;max-height:360px;border-radius:6px;background:#000",
        }))
    : "";

  const s3 = plan ? foldCard(`③ 批次產圖與單幕精修（${plan.scenes.length} 幕）`, { tone: "gen", open: true },
    h("div", { class: "row", style: "flex-wrap:wrap;gap:8px" },
      btn("全部幕次產圖（ComfyUI）", async () => track(await api(`${base}/${meta.id}/images`, { body: {} }), "全部幕次產圖完成"), "gen"),
      btn("一鍵偵測全部幕次部位（臉／眼／口／胸／下陰）", async () => {
        say("正在偵測所有幕次部位…");
        const r = await api(`${base}/${meta.id}/detect-parts`, { body: {} });
        const cnt = Object.keys(r.updated || {}).length;
        toast(`已完成 ${cnt} 幕部位偵測，可點各幕「定位檢視」查看與微調`, "ok");
        FE.route();
      }, "primary"),
      h("button", {
        type: "button",
        class: "sm ghost",
        onclick: () => {
          if (sAnim && !sAnim.open) sAnim.open = true;
          if (sAnim && sAnim.scrollIntoView) sAnim.scrollIntoView({ behavior: "smooth", block: "start" });
        },
      }, `前往 ⑥ 動畫專區（影片 ${sceneVideoCount}/${plan.scenes.length}）↓`)),
    h("div", { class: "row", style: "flex-wrap:wrap;gap:10px;align-items:stretch" }, sceneCards),
    anchorEditorHost) : "";

  if (plan) {
    renderAnimStudio(activeAnimSceneId);
    let bgmName = "";
    const bgmLabel = h("span", { class: "small muted" }, "未選 BGM");
    const bgmVolIn = h("input", {
      type: "number", min: 0.05, max: 1.5, step: 0.05, value: 0.25,
      style: "width:54px", title: "BGM 音量倍率（建議 0.15–0.35）",
    });
    const bgmFileIn = h("input", {
      type: "file", accept: ".mp3,.wav,.ogg,.flac,.m4a,audio/*",
      style: "display:none",
      onchange: async (e) => {
        const f = e.target.files && e.target.files[0];
        if (!f) return;
        const reader = new FileReader();
        reader.onload = async () => {
          try {
            const res = await api(`${base}/${meta.id}/bgm/upload`, {
              body: { filename: f.name, data_b64: String(reader.result || "") },
            });
            bgmName = res.name;
            bgmLabel.textContent = `♪ ${f.name}`;
            toast(`已載入 BGM：${f.name}`, "ok");
          } catch (err) {
            toast(`BGM 上傳失敗：${err.message || err}`, "bad");
          }
        };
        reader.readAsDataURL(f);
      },
    });
    sAnim = foldCard(`⑥ 多幕 MiniMax 動畫專區（影片 ${sceneVideoCount}/${plan.scenes.length}）`, {
      tone: "ai",
      open: true,
      hint: "上方點幕次分頁一次編輯一幕，全寬參數比照單圖頁面，不會拉長頁面",
    },
      h("div", { class: "stack", style: "gap:6px;padding:8px 10px;border-radius:6px;background:color-mix(in srgb,var(--accent,#3b82f6) 8%,transparent)" },
        h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center" },
          btn("批次產出全部幕次 MP4（靜音）", async () => {
            const j = await api(`${base}/${meta.id}/videos/generate`, {
              body: { turbo: vTurbo.checked, tiled_vae: vTiledVae.checked, force: vForce.checked },
            });
            track(j, "多幕 MiniMax MP4 批次產出完成");
          }, "gen"),
          btn("一鍵全篇語音生成（CosyVoice 3）", async () => {
            const j = await api(`${base}/${meta.id}/videos/tts-extend-all`, {
              body: { engine: "cosyvoice3", mode: "pingpong", force: vForce.checked },
            });
            track(j, "全篇 CosyVoice 3 語音生成與延展完成");
          }, "primary"),
          h("label", {}, vTurbo, " Turbo LoRA"),
          h("label", {}, vTiledVae, " Tiled VAE"),
          h("label", {}, vForce, " 重算已完成幕次"),
          h("label", {}, "轉場 ", vTrans),
          h("label", {}, "秒數 ", vFade)),
        h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center" },
          bgmFileIn,
          btn("選擇 BGM 音檔", () => bgmFileIn.click(), ""),
          bgmLabel,
          btn("清除", () => { bgmName = ""; bgmFileIn.value = ""; bgmLabel.textContent = "未選 BGM"; }, "ghost"),
          h("label", {}, "BGM 音量 ", bgmVolIn),
          btn("合併為完整短片 MP4", async () => {
            const j = await api(`${base}/${meta.id}/videos/concat`, {
              body: {
                transition: vTrans.value,
                crossfade_sec: Number(vFade.value) || 0.35,
                fps: 24,
                bgm_name: bgmName || "",
                bgm_volume: Number(bgmVolIn.value) || 0.25,
              },
            });
            track(j, "完整短片 MP4 合併完成");
          }, "primary"))),
      (() => {
        const listBox = h("div", { class: "stack", style: "gap:6px" }, h("div", { class: "small muted" }, "載入角色聲線表中…"));
        const statusMsg = h("span", { class: "small muted" }, "");
        const addRefIn = h("input", { type: "file", accept: ".flac,.wav,.ogg,.mp3,.m4a,audio/*", multiple: true, style: "display:none" });
        const previewAudio = h("audio", { controls: true, style: "height:28px;max-width:260px;display:none" });
        const foldSummary = h("span", { class: "small muted", style: "margin-left:8px" }, "");

        // 共用音庫範例語音快速試聽與一鍵套用
        const targetSpkSel = h("select", { style: "min-width:120px" });
        const libListBox = h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:6px;max-height:260px;overflow-y:auto;padding-right:4px" });
        const libCountSpan = h("span", { class: "small muted" }, "");
        const libBrowser = h("div", { class: "stack", style: "gap:6px;padding:8px 10px;border-radius:6px;border:1px dashed var(--line);margin-top:4px" },
          h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center" },
            h("strong", {}, "範例語音試聽庫（跟著上方語系篩選切換）"),
            libCountSpan,
            h("span", { class: "grow" }),
            h("label", { class: "row", style: "gap:6px;align-items:center" }, h("span", { class: "muted" }, "套用給："), targetSpkSel)),
          libListBox);

        const WS_VOICE_META = {
          darian: "Darian・男・溫暖沉穩男中音",
          eldrin: "Eldrin・男・沙啞英式男中音",
          sawyer: "Sawyer・男・渾厚沙啞男中音",
          florence: "Florence・女・高雅說書人",
          wyatt: "Wyatt・男・沉穩深思成熟",
          alicia: "Alicia・女・精緻優雅",
          finley: "Finley・男・清脆權威成熟",
          elara: "Elara・女・清澈明亮",
          lawrence: "Lawrence・男・活力清晰年輕",
          caleb: "Caleb・男・自然帶笑年輕",
          talia: "Talia・女・溫暖柔和體貼",
          maisie: "Maisie・女・親切鄰家女孩",
          jade: "Jade・女・活力俏皮年輕",
          eddie: "Eddie・男・清晰專業年輕",
          elowen: "Elowen・女・明亮活潑",
          warren: "Warren・男・順滑悠閒男中音",
          kaelen: "Kaelen・男・粗獷沙啞低音",
          baxter: "Baxter・男・沉穩低沉旁白",
        };
        const classifyVoiceRef = (rf) => {
          const fname = String((rf && rf.file) || "");
          const low = fname.toLowerCase();
          if (low.startsWith("ws_en_")) {
            const key = low.slice(6).replace(/\.[^.]+$/, "");
            return { group: "en", label: WS_VOICE_META[key] ? `[EN] ${WS_VOICE_META[key]}` : `${rf.speaker}（${fname}）` };
          }
          if (low.startsWith("ws_ja_")) {
            const key = low.slice(6).replace(/\.[^.]+$/, "");
            return { group: "ja", label: WS_VOICE_META[key] ? `[JA] ${WS_VOICE_META[key]}` : `${rf.speaker}（${fname}）` };
          }
          if (low.startsWith("ws_")) {
            const key = low.slice(3).replace(/\.[^.]+$/, "");
            return { group: "zh", label: WS_VOICE_META[key] ? `[繁中] ${WS_VOICE_META[key]}` : `${rf.speaker}（${fname}）` };
          }
          return { group: "custom", label: `${rf.speaker}（${fname}）` };
        };
        const GROUP_LABELS = {
          custom: "自訂／角色參考音",
          zh: "WaveSpeed 繁中",
          en: "WaveSpeed 英文",
          ja: "WaveSpeed 日文",
        };
        const FILTERS = [
          { id: "zh_custom", label: "繁中＋自訂" },
          { id: "custom", label: "自訂" },
          { id: "en", label: "英文" },
          { id: "ja", label: "日文" },
          { id: "all", label: "全部" },
        ];
        const filterAllow = (group, filterId) => {
          if (filterId === "all") return true;
          if (filterId === "zh_custom") return group === "zh" || group === "custom";
          return group === filterId;
        };
        const buildSelectChildren = (lib, keepRef, filterId) => {
          const buckets = { custom: [], zh: [], en: [], ja: [] };
          for (const rf of lib) {
            const info = classifyVoiceRef(rf);
            const isSel = keepRef === rf.file;
            if (!filterAllow(info.group, filterId) && !isSel) continue;
            buckets[info.group].push(h("option", { value: rf.file, selected: isSel }, info.label));
          }
          const out = [h("option", { value: "", selected: !keepRef }, "（未指定／自動）")];
          for (const g of ["custom", "zh", "en", "ja"]) {
            if (buckets[g].length) out.push(h("optgroup", { label: `${GROUP_LABELS[g]}（${buckets[g].length}）` }, ...buckets[g]));
          }
          return out;
        };

        let lastLib = [];
        let activeFilter = "zh_custom";
        let rowCtrls = {};
        const filterBar = h("div", { class: "row small", style: "flex-wrap:wrap;gap:6px;align-items:center" });
        const renderFilterBar = () => {
          filterBar.replaceChildren(
            h("span", { class: "muted" }, "選單篩選："),
            ...FILTERS.map((f) => h("button", {
              type: "button",
              class: activeFilter === f.id ? "sm primary" : "sm ghost",
              style: activeFilter === f.id ? "" : "border:1px solid var(--line)",
              onclick: () => {
                activeFilter = f.id;
                renderFilterBar();
                for (const ctrl of Object.values(rowCtrls)) {
                  const curVal = ctrl.sel.value || "";
                  ctrl.sel.replaceChildren(...buildSelectChildren(lastLib, curVal, activeFilter));
                  ctrl.sel.value = curVal;
                }
                renderLibBrowser();
              },
            }, f.label)));
        };
        renderFilterBar();

        const renderLibBrowser = () => {
          const filtered = lastLib.filter((rf) => filterAllow(classifyVoiceRef(rf).group, activeFilter));
          libCountSpan.textContent = `顯示 ${filtered.length} / ${lastLib.length} 檔`;
          if (!filtered.length) {
            libListBox.replaceChildren(h("div", { class: "small muted" }, "此篩選目前沒有參考音檔。"));
            return;
          }
          libListBox.replaceChildren(...filtered.map((rf) => {
            const info = classifyVoiceRef(rf);
            return h("div", { class: "row small", style: "gap:6px;align-items:center;padding:4px 8px;border-radius:6px;border:1px solid var(--line);background:var(--card-bg,transparent)" },
              h("span", { style: "flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap", title: `${info.label} (${rf.file})` }, info.label),
              h("button", {
                type: "button", class: "sm ghost", style: "border:1px solid var(--line);padding:2px 6px",
                onclick: () => {
                  previewAudio.src = `${base}/${meta.id}/voice-ref/file?name=${encodeURIComponent(rf.file)}&t=${Date.now()}`;
                  previewAudio.style.display = "";
                  previewAudio.play().catch(() => {});
                  statusMsg.textContent = `試聽中：${info.label}`;
                },
              }, "▶"),
              h("button", {
                type: "button", class: "sm", style: "padding:2px 8px",
                onclick: () => {
                  const spk = targetSpkSel.value;
                  const ctrl = rowCtrls[spk];
                  if (!ctrl) { statusMsg.textContent = "請先選擇要套用的角色"; return; }
                  ctrl.sel.replaceChildren(...buildSelectChildren(lastLib, rf.file, activeFilter));
                  ctrl.sel.value = rf.file;
                  statusMsg.textContent = `已將「${info.label}」指派給 ${spk}（記得按「儲存角色聲線」）`;
                  toast(`已指派給 ${spk}，記得按儲存`);
                },
              }, "套用"));
          }));
        };

        const renderRoster = async (preserveDraft = false) => {
          const draft = {};
          if (preserveDraft) {
            for (const [spk, ctrl] of Object.entries(rowCtrls)) {
              draft[spk] = { ref_file: ctrl.sel.value || "", speed: Number(ctrl.spd.value) || 1.0 };
            }
          }
          try {
            const data = await api(`${base}/${meta.id}/voice-roster`);
            const lib = data.voice_library || [];
            lastLib = lib;
            const roster = data.roster || [];
            rowCtrls = {};
            const boundCnt = roster.filter((r) => r.status === "bound").length;
            foldSummary.textContent = `（已綁定 ${boundCnt}/${roster.length} 角 · 音庫 ${lib.length} 檔）`;
            if (!roster.length) {
              listBox.replaceChildren(h("div", { class: "small muted" }, "本短篇目前沒有偵測到台詞角色。"));
              return;
            }
            const gLabel = { narrator: "旁白", male: "男", female: "女", unknown: "未知" };
            listBox.replaceChildren(...roster.map((item) => {
              const keepRef = draft[item.speaker] ? draft[item.speaker].ref_file : item.ref_file;
              const keepSpd = draft[item.speaker] ? draft[item.speaker].speed : (item.speed != null ? item.speed : 1.0);
              const sel = h("select", { style: "min-width:220px" }, ...buildSelectChildren(lib, keepRef, activeFilter));
              sel.value = keepRef || "";
              const spd = h("input", {
                type: "number", min: 0.5, max: 2.0, step: 0.05,
                value: keepSpd,
                style: "width:64px",
              });
              const playBtn = h("button", {
                type: "button", class: "sm ghost", style: "border:1px solid var(--line)",
                onclick: () => {
                  if (!sel.value) { statusMsg.textContent = "請先選一個參考音檔再試聽"; return; }
                  previewAudio.src = `${base}/${meta.id}/voice-ref/file?name=${encodeURIComponent(sel.value)}&t=${Date.now()}`;
                  previewAudio.style.display = "";
                  previewAudio.play().catch(() => {});
                },
              }, "▶ 試聽");
              rowCtrls[item.speaker] = { sel, spd };
              return h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;align-items:center;padding:6px 8px;border-radius:6px;border:1px solid var(--line)" },
                h("strong", { style: "min-width:72px" }, item.speaker),
                badge(gLabel[item.gender] || item.gender || "", "info"),
                h("span", { class: "muted", style: "min-width:110px" }, `${item.line_count} 句 · ${(item.scenes || []).join(", ")}`),
                sel,
                playBtn,
                h("label", {}, "語速 ", spd),
                badge(item.status === "bound" ? "已綁定" : "未指定", item.status === "bound" ? "ok" : "warn"));
            }));
            const prevTarget = targetSpkSel.value;
            targetSpkSel.replaceChildren(...roster.map((item) => h("option", { value: item.speaker }, item.speaker)));
            if (prevTarget && rowCtrls[prevTarget]) targetSpkSel.value = prevTarget;
            renderLibBrowser();
            statusMsg.textContent = `共用音庫共 ${lib.length} 個參考音檔`;
          } catch (err) {
            listBox.replaceChildren(h("div", { class: "small bad" }, `載入失敗：${err && err.message ? err.message : err}`));
          }
        };
        addRefIn.onchange = async () => {
          const files = Array.from(addRefIn.files || []);
          if (!files.length) return;
          statusMsg.textContent = `上傳 ${files.length} 個音檔中…`;
          try {
            for (const file of files) {
              const dataB64 = await new Promise((resolve, reject) => {
                const fr = new FileReader();
                fr.onload = () => resolve(String(fr.result || ""));
                fr.onerror = () => reject(fr.error || new Error("讀取失敗"));
                fr.readAsDataURL(file);
              });
              await api(`${base}/${meta.id}/voice-ref/upload`, {
                body: { speaker: "", filename: file.name, data_b64: dataB64, shared: true },
              });
            }
            await renderRoster(true);
            toast("已新增參考音至共用音庫");
          } catch (err) {
            statusMsg.textContent = `上傳失敗：${err && err.message ? err.message : err}`;
          } finally {
            addRefIn.value = "";
          }
        };

        const card = foldCard("全篇角色聲線表（CosyVoice 3 共用參考音庫）", { open: false },
          h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;align-items:center" },
            foldSummary,
            h("span", { class: "grow" }),
            addRefIn,
            btn("＋ 上傳外部音檔至音庫", () => addRefIn.click(), ""),
            btn("儲存角色聲線", async () => {
              const castPayload = {};
              for (const [spk, ctrl] of Object.entries(rowCtrls)) {
                castPayload[spk] = { ref_file: ctrl.sel.value || "", speed: Number(ctrl.spd.value) || 1.0 };
              }
              await api(`${base}/${meta.id}/voice-cast`, { body: { cast: castPayload } });
              toast("已儲存全篇角色聲線");
              await renderRoster(false);
            }, "primary")),
          h("div", { class: "small muted" }, "自動列出全篇所有幕次的說話角色；設定一次後，各幕合成都會直接套用。也可直接把 3–10 秒 .flac / .wav / .mp3 放進 works/_lab/short/voice_refs/。"),
          filterBar,
          listBox,
          h("div", { class: "row small", style: "gap:8px;align-items:center;flex-wrap:wrap" }, previewAudio, statusMsg),
          libBrowser);
        renderRoster(false);
        return card;
      })(),
      h("div", { class: "stack", style: "gap:6px" },
        h("div", { class: "small muted" }, "選擇要調整的幕次（✓ 代表已有 MP4）："),
        animTabHost),
      animBodyHost,
      fullVideoPreview);
  }

  /* ---- 步驟 ④：封裝多幕互動 HTML ＋ 匯出 Ren'Py ---- */
  const sfwCnt = (meta.built && meta.built.sfw_scenes) || (plan ? (plan.scenes || []).filter((s) => s.rating !== "r18").length || 1 : 0);
  const r18Cnt = (meta.built && meta.built.r18_scenes) || (plan ? (plan.scenes || []).length : 0);
  const htmlLinks = meta.built ? h("div", { class: "row", style: "gap:10px 14px;flex-wrap:wrap;align-items:center" },
    h("a", { href: `${base}/${meta.id}/html?t=${Date.now()}`, target: "_blank" }, `開啟預覽 HTML（${sfwCnt} 幕）`),
    h("a", { class: "sm", href: `${base}/${meta.id}/html?download=1&t=${Date.now()}` }, "⬇ 下載預覽 HTML"),
    (adultEnabled && meta.built.r18) ? h("a", { href: `${base}/${meta.id}/html?adult=true&t=${Date.now()}`, target: "_blank" }, `開啟完整版 HTML（${r18Cnt} 幕）`) : "",
    (adultEnabled && meta.built.r18) ? h("a", { class: "sm", href: `${base}/${meta.id}/html?adult=true&download=1&t=${Date.now()}` }, "⬇ 下載完整版 HTML") : "") : h("span", { class: "small muted" }, "尚未封裝。");
  const renpyDirIn = h("input", { placeholder: "選填：Ren'Py 專案資料夾（留空則匯出到本短篇 renpy_export/game/）", style: "width:min(440px,100%)" });
  const renpyOut = h("div", { class: "small" }, "");

  const s4 = plan ? foldCard("④ 封裝多幕互動電子小說 HTML ／ 匯出 Ren'Py", { tone: "out", open: true },
    h("div", { class: "row", style: "gap:10px;flex-wrap:wrap;align-items:center" },
      btn("封裝多幕 HTML", async () => {
        await api(`${base}/${meta.id}/build`, { body: {} });
        toast("已封裝多幕 HTML");
        FE.route();
      }, "ok"),
      htmlLinks),
    h("div", { class: "small muted" }, "沒產圖的幕次會先以簡潔漸層佔位，方便先驗劇本與分幕節奏；產完圖再按一次封裝即可更新。"),
    h("hr", { style: "border:none;border-top:1px solid var(--line);margin:8px 0" }),
    h("div", { class: "row", style: "gap:8px;flex-wrap:wrap;align-items:center" },
      h("span", { class: "small", style: "font-weight:600" }, "匯出 Ren'Py："),
      renpyDirIn,
      btn("匯出 Ren'Py（.rpy ＋ 素材）", async () => {
        renpyOut.textContent = "匯出中…";
        const r = await api(`${base}/${meta.id}/export-renpy`, { body: { project: renpyDirIn.value.trim() } });
        const callMsg = `call ${r.label}` + (r.r18_label ? `（成人向：call ${r.r18_label}）` : "");
        renpyOut.style.color = "var(--ok)";
        renpyOut.textContent = `✔ 已匯出 ${r.files.length} 個檔案到 ${r.game_dir}；在 script.rpy 使用 ${callMsg}`;
        toast(`已匯出 Ren'Py（${r.files.length} 檔）`, "ok");
      }, "primary")),
    renpyOut) : "";

  /* ---- 步驟 ⑤：一鍵匯入路線 A ---- */
  const bookIdIn = h("input", { value: meta.promoted_book || `short_${meta.id}`, style: "width:240px" });
  const promoteOut = h("div", { class: "small", style: meta.promoted_book ? "color:var(--ok)" : "" },
    meta.promoted_book
      ? [document.createTextNode(`✔ 已匯入至 T2VN 書架（works/${meta.promoted_book}/，不影響 Novel Studio 書庫） `),
         h("a", { href: `#/book/${meta.promoted_book}` }, "前往該書工作區 →")]
      : "");
  const s5 = plan ? foldCard("⑤ 一鍵匯入路線 A（建立 T2VN 正式作品）", { tone: "out", open: Boolean(meta.promoted_book) },
    h("div", { class: "small muted" }, "會在 T2VN 的 works/<book_id>/ 建立正式作品（出現在 T2VN 左上角「書架」），絕不會修改 Novel Studio 唯讀書庫。"),
    h("div", { class: "row", style: "gap:8px;flex-wrap:wrap;align-items:center" },
      h("span", { class: "small" }, "目標作品 ID"), bookIdIn,
      btn("一鍵匯入路線 A", async () => {
        promoteOut.style.color = "";
        promoteOut.textContent = "匯入中…";
        const r = await api(`${base}/${meta.id}/promote`, { body: { book_id: bookIdIn.value.trim() } });
        promoteOut.style.color = "var(--ok)";
        promoteOut.replaceChildren(
          document.createTextNode(`✔ 已建立 T2VN 作品 ${r.book_id}（${r.characters} 角、${r.avg_scenes.length} 幕 AVG 與劇本皆已同步） `),
          h("a", { href: `#/book/${r.book_id}` }, "前往該書工作區 →"));
        toast(`已匯入到 T2VN 書架：${r.book_id}`, "ok");
      }, "ok")),
    promoteOut) : "";

  /* ---- 共用插入小分鏡素材庫（Cut-in，支援勾選批次生成＋不跳頁局部刷新＋記憶折疊） ---- */
  const cutinBox = h("div", { class: "stack small" }, "載入共用小分鏡庫…");
  const cutinSelected = new Set();
  const SHAPE_LABEL = { square: "方框 1:1", wide: "橫條 16:7", circle: "圓框" };
  async function loadCutins() {
    try {
      const r = await api(`/api/lab/cutins?short_id=${encodeURIComponent(meta.id)}`);
      const items = (r && r.items) || [];
      const upName = h("input", { placeholder: "自訂 ID（小寫英文，如 my_cutin）", style: "width:200px" });
      const upLabel = h("input", { placeholder: "顯示名稱", style: "width:140px" });
      const upFile = h("input", { type: "file", accept: "image/png,image/jpeg,image/webp" });
      const boxes = new Map();
      const selCount = h("span", { class: "small muted" }, "");
      const syncSelText = () => { selCount.textContent = `已勾選 ${cutinSelected.size} 項`; };
      const setSelection = (pred) => {
        cutinSelected.clear();
        for (const ci of items) {
          if (ci.custom) continue;
          const on = pred(ci);
          if (on) cutinSelected.add(ci.id);
          const cb = boxes.get(ci.id);
          if (cb) cb.checked = on;
        }
        syncSelText();
      };
      const runBatch = async (scope) => {
        const ids = Array.from(cutinSelected);
        if (!ids.length) return toast("請先勾選要生成的小分鏡", "warn");
        const label = scope === "local" ? "本篇專屬" : "共用庫";
        track(
          await api("/api/lab/cutins/batch-generate", { body: { ids, scope, short_id: meta.id, style_preset: styleSel.value } }),
          `批次生成完成（${ids.length} 張 → ${label}）`,
          () => { loadCutins(); },
        );
      };
      syncSelText();
      cutinBox.replaceChildren(
        h("div", { class: "small muted" }, "劇本 Beat 標記 cutin 時會優先套用「本篇專屬覆寫（自動帶入主角外貌，適合眼／臉）」，沒有才退回「全站共用庫（適合透視／射精等無臉局部）」；封裝 HTML 時自動依形狀（方框／16:7 橫條／圓框）置中裁切。"),
        h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center;padding:6px 8px;border-radius:6px;background:color-mix(in srgb,var(--accent,#3b82f6) 7%,transparent)" },
          h("button", { class: "sm", onclick: () => setSelection((c) => !c.has_image) }, "全選缺圖"),
          h("button", { class: "sm", onclick: () => setSelection((c) => !c.use_char) }, "選全站共用類（無臉）"),
          h("button", { class: "sm", onclick: () => setSelection((c) => Boolean(c.use_char)) }, "選本篇臉部類"),
          h("button", { class: "sm ghost", onclick: () => setSelection(() => false) }, "取消全選"),
          selCount,
          btn("批次生成勾選 → 共用庫", () => runBatch("shared"), "gen"),
          btn("批次生成勾選 → 本篇專屬", () => runBatch("local"), "primary")),
        h("div", { class: "row", style: "flex-wrap:wrap;gap:10px;align-items:stretch" },
          items.map((ci) => {
            const cb = !ci.custom ? h("input", {
              type: "checkbox",
              checked: cutinSelected.has(ci.id),
              onchange: (e) => { if (e.target.checked) cutinSelected.add(ci.id); else cutinSelected.delete(ci.id); syncSelText(); },
            }) : null;
            if (cb) boxes.set(ci.id, cb);
            return h("div", { class: "card stack", style: "width:188px;margin:0;padding:8px" },
              ci.has_image
                ? h("img", { src: `/api/lab/cutins/${ci.id}/image?short_id=${encodeURIComponent(meta.id)}&t=${Date.now()}`, style: `width:100%;aspect-ratio:${ci.shape === "wide" ? "16/7" : "1/1"};object-fit:cover;border-radius:${ci.shape === "circle" ? "50%" : "6px"}` })
                : h("div", { class: "small muted", style: "aspect-ratio:1/1;display:flex;align-items:center;justify-content:center;background:#15161f;border-radius:6px" }, "尚未生成"),
              h("label", { class: "row small", style: "gap:5px;align-items:center;cursor:pointer" },
                cb || "",
                h("strong", {}, ci.label)),
              h("div", { class: "row", style: "flex-wrap:wrap;gap:4px" },
                ci.scope === "local" ? badge("本篇專屬", "ok") : (ci.scope === "shared" ? badge("共用庫", "info") : ""),
                badge(SHAPE_LABEL[ci.shape] || "方框", ""),
                ci.adult ? badge("R18", "warn") : ""),
              h("code", { class: "small muted" }, ci.id),
              !ci.custom ? h("div", { class: "row", style: "flex-wrap:wrap;gap:4px" },
                btn("生成共用", async () => {
                  track(await api(`/api/lab/cutins/${ci.id}/generate`, { body: { style_preset: styleSel.value } }), `小分鏡「${ci.label}」已存入共用庫`, () => loadCutins());
                }, "gen"),
                btn("本篇專屬", async () => {
                  track(await api(`/api/lab/cutins/${ci.id}/generate`, { body: { short_id: meta.id, style_preset: styleSel.value } }), `已為本篇生成專屬「${ci.label}」`, () => loadCutins());
                }, "primary"),
                ci.has_local ? btn("改回共用", async () => {
                  await api(`/api/lab/cutins/${ci.id}/local?short_id=${encodeURIComponent(meta.id)}`, { method: "DELETE" });
                  toast("已移除本篇專屬覆寫，恢復使用共用庫");
                  loadCutins();
                }, "ghost") : "") : "");
          })),
        h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;margin-top:6px;align-items:center" },
          h("span", { class: "small" }, "上傳自訂小分鏡："), upName, upLabel, upFile,
          btn("上傳納入共用庫", async () => {
            const f = upFile.files[0];
            if (!f) throw new Error("請先選擇圖片");
            const b64 = await new Promise((ok, no) => { const fr = new FileReader(); fr.onload = () => ok(fr.result); fr.onerror = no; fr.readAsDataURL(f); });
            await api("/api/lab/cutins/upload", { body: { id: upName.value.trim() || f.name.replace(/\.[^.]+$/, ""), label: upLabel.value.trim(), image_b64: b64, adult: adultEnabled } });
            toast("已加入共用小分鏡庫", "ok");
            loadCutins();
          }, "primary")));
    } catch (e) { cutinBox.textContent = "無法載入共用小分鏡庫：" + e.message; }
  }
  loadCutins();
  const CUTIN_OPEN_KEY = "short_cutin_open";
  const sCutin = foldCard("共用插入小分鏡素材庫（Cut-in · 24 組 · 跨作品重用）", {
    tone: "adult",
    open: FE.store.get(CUTIN_OPEN_KEY, false),
    hint: "支援勾選批次生成（共用庫／本篇專屬），生成完原地更新不跳頁",
  }, cutinBox);
  sCutin.addEventListener("toggle", () => { FE.store.set(CUTIN_OPEN_KEY, sCutin.open); });

  ctx.view(
    h("div", { class: "row", style: "justify-content:space-between;align-items:center;flex-wrap:wrap" },
      h("h1", { style: "margin:0" }, `短篇小說 · ${meta.title}`),
      h("div", { class: "row", style: "gap:8px" },
        badge(meta.track || "drama", "info"),
        h("button", { class: "sm", onclick: () => go("") }, "← 回短篇清單"))),
    statusEl,
    s1, s2, sCutin, s3, s4, s5, sAnim,
  );
};
