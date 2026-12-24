/* 設定頁：AI 執行者（DeepSeek、本機 llama.cpp、自訂）、預設執行者、位置、其他。#/settings */
"use strict";

FE.PAGES.settings = async (ctx) => {
  ctx.crumbs([{ label: "書架", href: "#/" }, { label: "設定" }]);
  const st = await FE.api("/api/settings", { signal: ctx.signal });
  const ex = st.executors, paths = st.paths;
  const THINK = { off: "關閉（最快最省，預設）", low: "低", medium: "中", high: "高", max: "最高" };
  const comfy = st.comfyui || {};
  const tc = st.tagcomplete || {};
  const pf = st.prompt_formats || { choices: ["auto", "moss", "anima"], anima_tags: "", anima_negative: "" };   // t2c 1.24.0（P3）
  const form = { default: ex.default, providers: {}, remove: [], paths: { works_dir: paths.works_dir_is_default ? "" : paths.works_dir, book_library: paths.book_library },
    comfyui: { base_url: comfy.base_url || "", default_profile: comfy.default_profile || "",
               profiles: JSON.parse(JSON.stringify(comfy.profiles || {})) },
    tagcomplete: { tag_csv: tc.tag_csv || "", tag_zh_csv: tc.tag_zh_csv || "", forge_dir: tc.forge_dir || "" },
    server: { port: st.server.port },
    features: {
      legacy_comic: Boolean((st.features || {}).legacy_comic),
      adult_mode: Boolean((st.features || {}).adult_mode),
    },
    stage_llm: JSON.parse(JSON.stringify(st.stage_llm || {})),
    local_runtime: {
      llama_bin: (st.local_runtime || {}).llama_bin || "",
      basalt_bin: (st.local_runtime || {}).basalt_bin || "",
      port: (st.local_runtime || {}).port || 8080,
      model_args: JSON.parse(JSON.stringify((st.local_runtime || {}).model_args || {})),
    },
    lab_style: {
      preset: (st.lab_style || {}).preset || "",
      custom_tags: (st.lab_style || {}).custom_tags || "",
    },
    updates: {
      auto_check: (st.updates || {}).auto_check !== false,
      channel: (st.updates || {}).channel || "stable",
      repo: (st.updates || {}).repo || "",
    }, };
  const edit = (id, key, value) => { (form.providers[id] ||= {})[key] = value; };
  const field = (label, control, hint) => h("div", { style: "margin:8px 0" }, h("div", { class: "small muted" }, label), control, hint ? h("div", { class: "small muted" }, hint) : "");

  function providerCard(p) {
    const testOut = h("div", { class: "small", style: "margin-top:4px" });
    const modelInput = h("input", { value: p.model || "", list: "models-" + p.id, placeholder: p.id === "llamacpp" ? "留空：按「測試連線」列出伺服器上的模型" : "模型名稱", style: "width:300px", oninput: (e) => edit(p.id, "model", e.target.value.trim()) });
    const known = (p.models || []).map((m) => m.id);
    const num = (key, min, max, step, width) => h("input", { type: "number", min, max, step, value: p[key], style: `width:${width || 110}px`, oninput: (e) => edit(p.id, key, Number(e.target.value)) });
    const keyInput = h("input", { type: "password", placeholder: p.key.needed ? "貼上 API 金鑰" : "（本機通常不需要）", autocomplete: "off", style: "width:280px" });
    const saveKey = async () => {
      if (!keyInput.value.trim()) return toast("先貼上金鑰", "bad");
      try { const r = await FE.api("/api/settings/key", { body: { provider: p.id, key: keyInput.value.trim() } }); keyInput.value = ""; toast("金鑰已存到 " + r.saved_to); FE.route(); refreshChip(); } catch (error) { fail(error); }
    };
    const test = async () => {
      testOut.style.color = ""; testOut.textContent = "測試中…（用已儲存的設定；改了欄位請先按最下面的「儲存設定」）";
      try {
        const r = await FE.api("/api/settings/test", { body: { executor: p.id } });
        testOut.style.color = r.ok ? "var(--ok)" : "var(--bad)";
        testOut.replaceChildren(document.createTextNode((r.ok ? "✔ " : "✖ ") + r.message + (r.tokens ? `（${r.model}，${r.tokens} tokens）` : "")),
          ...(r.models && r.models.length ? [h("div", { class: "row", style: "margin-top:4px" }, h("span", { class: "muted" }, "伺服器上的模型："), r.models.map((m) => h("button", { class: "sm", onclick: () => { modelInput.value = m; edit(p.id, "model", m); } }, m)))] : []));
      } catch (error) { testOut.style.color = "var(--bad)"; testOut.textContent = "✖ " + error.message; }
    };
    return h("details", { class: "prov", open: p.id === ex.default.split("/")[0] || undefined },
      h("summary", {}, h("strong", {}, p.name || p.id), h("code", {}, p.id), p.builtin ? "" : badge("自訂"),
        p.id === ex.default.split("/")[0] ? badge("預設", "ok") : "", h("span", { class: "grow" }),
        p.key.needed ? badge(p.key.found ? "金鑰已設定" : "沒有金鑰", p.key.found ? "ok" : "bad") : badge("不需金鑰")),
      h("div", { class: "prov-body" },
        p.builtin ? "" : field("顯示名稱", h("input", { value: p.name, style: "width:240px", oninput: (e) => edit(p.id, "name", e.target.value.trim()) })),
        field(p.type === "gemini" ? "API 端點（Google Gemini v1beta）" : "伺服器位址（OpenAI 相容，結尾通常是 /v1）",
          h("input", { value: p.base_url, style: "width:min(420px,100%)", oninput: (e) => edit(p.id, "base_url", e.target.value.trim()) }),
          p.id === "llamacpp" ? "先啟動 llama-server（例如 llama-server -m 模型.gguf -c 32768 --port 8080）。" : ""),
        field("模型", h("div", { class: "row" }, modelInput, h("datalist", { id: "models-" + p.id }, known.map((m) => h("option", { value: m }))),
          known.map((m) => h("button", { class: "sm", onclick: () => { modelInput.value = m; edit(p.id, "model", m); } },
            m === "deepseek-flash" ? "flash（便宜、快，預設）"
              : m === "deepseek-v4-pro" ? "pro（較強、約 4.5 倍價錢）"
              : m === "gemini-3.8-flash" ? "3.8 Flash（預設）"
              : m === "gemini-4-neon" ? "4 Neon"
              : m)))),
        h("div", { class: "prov-grid" },
          field("上下文長度（tokens）", num("context_tokens", 1000, 10000000, 1024), "要和伺服器的 -c 一致；送出內容超過會先擋下，不用等伺服器報錯。"),
          field("單次輸出上限（tokens）", num("max_output", 16, 1000000, 1024)),
          field("溫度", num("temperature", 0, 2, 0.1, 80), "標註是結構化工作，低一點比較穩。"),
          field("思考模式", select(Object.entries(THINK).filter(([k]) => ex.efforts.includes(k)), p.reasoning.structured, (v) => edit(p.id, "reasoning", { structured: v })), "開了會慢很多、也貴很多；標註通常不需要。"),
          field("要求 JSON 輸出", h("input", { type: "checkbox", checked: p.json_mode, onchange: (e) => edit(p.id, "json_mode", e.target.checked) }), "不支援的伺服器請關掉。"),
          p.type === "gemini" ? field("放寬安全過濾（BLOCK_NONE）", h("input", { type: "checkbox", checked: p.safety_relax !== false, onchange: (e) => edit(p.id, "safety_relax", e.target.checked) }), "減少小說創作情節遭誤擋（預設開啟）。") : ""),
        field("API 金鑰", h("div", { class: "row" }, keyInput, h("button", { onclick: saveKey }, "儲存金鑰"), p.key.found ? h("span", { class: "small muted" }, "目前：" + p.key.where) : ""), "只存在這台電腦的系統 keyring，不寫進 config.yaml，也不會顯示在畫面上。"),
        h("div", { class: "row" }, h("button", { class: "primary sm", onclick: test }, p.id === "llamacpp" ? "偵測本機模型並測試" : "測試連線"),
          p.builtin ? "" : h("button", { class: "danger sm", onclick: async () => { if (await FE.confirm(`刪除自訂供應商 ${p.id}？儲存後生效。`, { danger: true, ok: "刪除" })) { form.remove.push(p.id); toast("已標記刪除，按「儲存設定」生效"); } } }, "刪除此供應商")),
        testOut));
  }

  const defaultSelect = select(ex.choices.map((c) => [c.id, c.name || c.id]), form.default, (v) => { form.default = v; });
  const newId = h("input", { placeholder: "id（小寫英文，例如 my_server）", style: "width:210px" });
  const newUrl = h("input", { placeholder: "http://192.168.1.5:8000/v1", style: "width:260px" });
  const newModel = h("input", { placeholder: "模型名稱（可留空）", style: "width:170px" });
  const addCustom = h("div", { class: "row" }, newId, newUrl, newModel, h("button", { onclick: async () => {
    try { await FE.api("/api/settings", { method: "PUT", body: { executors: { providers: { [newId.value.trim()]: { base_url: newUrl.value.trim(), model: newModel.value.trim() || undefined, name: newId.value.trim() } } } } }); toast("已新增"); FE.route(); } catch (error) { fail(error); }
  } }, "新增自訂供應商"));

  const worksInput = h("input", { value: form.paths.works_dir, placeholder: `（預設）${paths.project_root}\\works`, style: "width:min(520px,100%)", oninput: (e) => { form.paths.works_dir = e.target.value.trim(); } });
  const libInput = h("input", { value: form.paths.book_library, style: "width:min(520px,100%)", oninput: (e) => { form.paths.book_library = e.target.value.trim(); } });
  /* ---------------------------------------------------------------- ComfyUI（QQ-4） */
  // 一份正本同時給漫畫與 VN：位址、預設 profile、profiles（kind／workflow／模型／負向）。
  let comfyModels = null;
  let comfyEdit = Object.keys(form.comfyui.profiles)[0] || "";
  const comfyOut = h("div");

  const drawComfy = () => {
    const names = Object.keys(form.comfyui.profiles);
    const profLabel = (n) => {
      const k = ((form.comfyui.profiles[n] || {}).kind || "anima").toLowerCase();
      return `${n}（${k === "moss" ? "MOSS-Image" : "Anima"}）`;
    };
    const choose = (name) => { comfyEdit = name; drawComfy(); };
    const list = h("select", { style: "width:260px", onchange: (e) => choose(e.target.value) },
      [["", "（沒有 profile：用內建預設）"]].concat(names.map((n) => [n, profLabel(n)]))
        .map(([value, label]) => h("option", { value, selected: comfyEdit === value }, label)));
    const presetSelect = names.length
      ? h("select", { style: "width:260px", onchange: (e) => { form.comfyui.default_profile = e.target.value; } },
          [["", "（不指定：用內建預設）"]].concat(names.map((n) => [n, profLabel(n)]))
            .map(([value, label]) => h("option", { value, selected: (form.comfyui.default_profile || "") === value }, label)))
      : h("span", { class: "small muted" }, "先新增一個 profile");
    const spec = form.comfyui.profiles[comfyEdit] || null;
    if (spec && spec.default_preset && !(spec.presets || {})[spec.default_preset]) spec.default_preset = "";   // 指向已被改名的 preset：清掉，存檔才不會又寫回去
    const set = (key, value) => { spec[key] = value; if (key === "kind" || key === "prompt_format") drawComfy(); };
    const setModel = (key, value) => { spec.models = { ...(spec.models || {}), [key]: value }; };
    const picker = (key, label) => {
      const items = (comfyModels && comfyModels[key]) || [];
      return field(label, items.length
        ? h("select", { style: "width:min(420px,100%)", onchange: (e) => setModel(key, e.target.value) },
            [["", "（留空＝依 kind 自動挑）"]].concat(items.map((m) => [m, m]))
              .map(([value, text]) => h("option", { value, selected: ((spec.models || {})[key] || "") === value }, text)))
        : h("input", { value: (spec.models || {})[key] || "", style: "width:min(420px,100%)", placeholder: "留空＝依 kind 自動挑；先按「抓模型清單」", oninput: (e) => setModel(key, e.target.value.trim()) }));
    };
    const presetTable = (prof) => {
      prof.presets = prof.presets && typeof prof.presets === "object" ? prof.presets : {};
      const presets = prof.presets;
      const num = (row, key, width) => h("input", { type: "number", step: "any", value: row[key] ?? "", style: `width:${width}px`,
        oninput: (e) => { const raw = e.target.value.trim(); const n = Number(raw); if (raw !== "" && Number.isFinite(n)) row[key] = n; else delete row[key]; } });
      const str = (row, key, width, placeholder, listId) => h("input", { value: row[key] ?? "", list: listId || undefined, style: `width:${width}px`,
        placeholder: placeholder || "", oninput: (e) => { const v = e.target.value.trim(); if (v === "") delete row[key]; else row[key] = v; } });
      const row = (name) => {
        if (!presets[name] || typeof presets[name] !== "object") presets[name] = {};
        const row = presets[name];
        const nameInput = h("input", { value: name, style: "width:120px", onchange: (e) => {
          const next = e.target.value.trim();
          if (!next || next === name) { e.target.value = name; return; }
          if (presets[next]) { e.target.value = name; return toast("這一組已經有同名 preset", "bad"); }
          const rebuilt = {};
          for (const key of Object.keys(presets)) rebuilt[key === name ? next : key] = presets[key];
          prof.presets = rebuilt;
          if (String(prof.default_preset || "") === name) prof.default_preset = next;
          drawComfy();
        } });
        return h("tr", {},
          h("td", {}, nameInput),
          h("td", {}, num(row, "steps", 72)), h("td", {}, num(row, "cfg", 72)),
          h("td", {}, str(row, "sampler", 112, "", "comfy-sampler-list")),
          h("td", {}, str(row, "scheduler", 104, "", "comfy-scheduler-list")),
          h("td", {}, str(row, "lora", 200, "（不用就留空）", "comfy-lora-list")),
          h("td", {}, num(row, "lora_strength", 80)),
          h("td", {}, h("button", { class: "sm ghost", onclick: async () => {
            if (!(await FE.confirm(`刪掉 preset「${name}」？`, { danger: true, ok: "刪除" }))) return;
            delete presets[name];
            if (String(prof.default_preset || "") === name) prof.default_preset = "";
            drawComfy();
          } }, "刪除列")));
      };
      const knownLoras = (comfyModels && comfyModels.lora) || [];
      const badLoras = knownLoras.length
        ? Object.keys(presets).map((name) => (presets[name] || {}).lora).filter((x) => x && knownLoras.indexOf(x) < 0)
        : [];
      const loraWarning = badLoras.length
        ? h("div", { class: "small", style: "color:var(--bad);margin-top:4px" },
            "⚠ 這些 lora 檔名不在 ComfyUI 的清單裡（出圖會被 ComfyUI 退回）：" + badLoras.join("、")
            + "。請用欄位下拉或按上面的「抓模型清單」後重挑。")
        : "";
      return h("div", {},
        Object.keys(presets).length
          ? h("div", {},
              h("table", {},
                h("thead", {}, h("tr", {}, ["預設名稱", "steps", "cfg", "sampler", "scheduler", "lora", "lora_strength", ""].map((t) => h("th", {}, t)))),
                h("tbody", {}, Object.keys(presets).map((name) => row(name)))),
              h("datalist", { id: "comfy-sampler-list" }, ["euler", "euler_ancestral", "er_sde", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_sde", "ddim", "uni_pc"]
                .map((m) => h("option", { value: m }))),
              h("datalist", { id: "comfy-scheduler-list" }, ["simple", "normal", "beta", "karras", "sgm_uniform", "exponential"]
                .map((m) => h("option", { value: m }))),
              loraWarning)
          : h("div", { class: "small muted" }, "這一組還沒有 preset；留空＝用 workflow 的預設值。"),
        h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "sm", onclick: () => {
          let name = "preset"; let i = 2;
          while (presets[name]) name = "preset" + (i++);
          presets[name] = { steps: 20, cfg: 7 };
          drawComfy();
        } }, "新增預設列"), h("span", { class: "small muted" }, "欄位：steps、cfg、sampler、scheduler、lora（加速／蒸餾 LoRA）、lora_strength。")));
    };
    const loraTable = (prof) => {
      if (!Array.isArray(prof.loras)) prof.loras = [];
      const list = prof.loras;
      const knownLoras = (comfyModels && comfyModels.lora) || [];
      const badLoras = knownLoras.length
        ? list.map((x) => (x && x.name ? String(x.name).trim() : "")).filter((x) => x && knownLoras.indexOf(x) < 0)
        : [];
      const loraWarning = badLoras.length
        ? h("div", { class: "small", style: "color:var(--bad);margin-top:4px" },
            "⚠ 這些附加 LoRA 檔名不在 ComfyUI 的清單裡（出圖會被 ComfyUI 退回）：" + badLoras.join("、")
            + "。請用下拉清單或先按上面的「抓模型清單」後重挑。")
        : "";
      const row = (item, idx) => h("tr", {},
        h("td", { style: "text-align:center" }, h("input", {
          type: "checkbox", checked: item.on !== false,
          onchange: (e) => { item.on = Boolean(e.target.checked); },
        })),
        h("td", {}, h("input", {
          value: item.name || "", list: "comfy-lora-list", style: "width:min(280px,100%)",
          placeholder: "從 ComfyUI 清單選 LoRA 檔名",
          oninput: (e) => { item.name = e.target.value.trim(); },
        })),
        h("td", {}, h("input", {
          type: "number", step: "0.05", value: item.strength ?? 1.0, style: "width:80px",
          oninput: (e) => {
            const raw = e.target.value.trim();
            const n = Number(raw);
            if (raw !== "" && Number.isFinite(n)) item.strength = n;
          },
        })),
        h("td", {}, h("input", {
          value: item.trigger || "", style: "width:min(220px,100%)",
          placeholder: "選填；逗號分隔（僅 VN 自動附加）",
          oninput: (e) => { item.trigger = e.target.value.trim(); },
        })),
        h("td", {}, h("button", { class: "sm ghost", onclick: () => {
          list.splice(idx, 1);
          drawComfy();
        } }, "刪除列")));
      return h("div", { style: "margin-top:12px" },
        h("div", { class: "small", style: "font-weight:600;margin-bottom:4px" }, "附加 LoRA（畫風／細節／角色，依序串接在 preset 的 lora 後面）"),
        h("div", { class: "small muted", style: "margin-bottom:6px" }, "漫畫與 VN 都會套用勾選的 LoRA；「觸發詞」目前僅 VN 會自動附加到正向提示詞（漫畫端會忽略）。空白檔名存檔時會自動略過。"),
        list.length
          ? h("table", {},
              h("thead", {}, h("tr", {}, ["啟用", "LoRA 檔名", "強度", "觸發詞（VN）", ""].map((t) => h("th", {}, t)))),
              h("tbody", {}, list.map((item, idx) => row(item, idx))))
          : h("div", { class: "small muted" }, "這一組目前沒有附加 LoRA。"),
        loraWarning,
        h("div", { class: "row", style: "margin-top:6px" },
          h("button", { class: "sm", onclick: () => {
            list.push({ name: "", strength: 1.0, on: true, trigger: "" });
            drawComfy();
          } }, "新增 LoRA")));
    };
    const edits = spec ? [
      h("datalist", { id: "comfy-lora-list" }, ((comfyModels && comfyModels.lora) || []).map((m) => h("option", { value: m }))),
      field("種類（決定 workflow 與猜模型的方式）", h("select", { onchange: (e) => set("kind", e.target.value) },
        [["anima", "Anima"], ["moss", "MOSS-Image"]].map(([value, text]) => h("option", { value, selected: (spec.kind || "anima") === value }, text)))),
      field("workflow 檔", h("input", { value: spec.workflow || "", style: "width:min(420px,100%)", placeholder: "留空＝內建（anima.api.json／moss.api.json）", oninput: (e) => set("workflow", e.target.value.trim()) })),
      picker("unet", "主模型（unet）"), picker("clip", "文字編碼器（clip）"), picker("vae", "VAE"),
      field("負向提示詞", (() => {
        const ta = h("textarea", { rows: 2, style: "width:min(520px,100%)", oninput: (e) => set("negative", e.target.value) }, spec.negative || "");
        if (window.attachTagComplete) window.attachTagComplete(ta);
        return ta;
      })()),
      // 提示詞格式（t2c 1.24.0 P3，只影響漫畫）：auto＝跟著種類；Anima 吃標籤＋自然語言，MOSS-Image 吃 JSON
      field("提示詞格式（漫畫出圖）", h("select", { id: "comfy_prompt_format", style: "width:260px",
        onchange: (e) => set("prompt_format", e.target.value === "auto" ? "" : e.target.value) },
        (pf.choices || ["auto", "moss", "anima"]).map((value) => h("option", { value,
          selected: (spec.prompt_format || "auto") === value },
          { auto: "自動（跟著種類）", moss: "MOSS 的 JSON", anima: "Anima 的標籤＋句子" }[value] || value))),
        "自動：種類是 Anima 就用標籤＋自然語言，MOSS-Image 就用 JSON。出圖分頁每一格的「提示詞」看得到實際送出的內容。"),
      ((spec.prompt_format || "") === "anima" || (!(spec.prompt_format || "") && (spec.kind || "anima") === "anima"))
        ? field("Anima 前綴標籤（漫畫出圖，放在最前面）", (() => {
          const ta = h("textarea", { id: "comfy_anima_tags", rows: 2, style: "width:min(520px,100%)",
            placeholder: pf.anima_tags ? `留空＝${pf.anima_tags}` : "留空＝內建", oninput: (e) => set("anima_tags", e.target.value) }, spec.anima_tags || "");
          if (window.attachTagComplete) window.attachTagComplete(ta);
          return ta;
        })(), "品質、黑白漫畫的標籤；可以加 @畫師名。負向提示詞留空時，Anima 格式會用內建的負向。")
        : "",
      field("預設 preset", h("div", { class: "row" },
        h("select", { style: "width:220px", onchange: (e) => set("default_preset", e.target.value) },
          [["", "（不指定：照 workflow 內建；不會自動挑第一個）"]].concat(Object.keys(spec.presets || {}).map((n) => [n, n]))
            .map(([value, label]) => h("option", { value, selected: (spec.default_preset || "") === value }, label))),
        h("span", { class: "small muted" }, "presets 是這一組自己的，別組的同名 preset 互不影響。"))),
      presetTable(spec),
      loraTable(spec),
    ] : [h("div", { class: "small muted" }, "目前沒有 profile：下面可以新增一個。")];

    const newName = h("input", { placeholder: "profile 名稱（小寫英文，例如 moss）", style: "width:240px" });
    const testOut = h("div", { class: "small", style: "margin-top:6px" });
    comfyOut.replaceChildren(h("div", { class: "card" }, h("h2", { style: "margin-top:0" }, "ComfyUI（出圖）"),
      h("div", { class: "small muted" }, "漫畫與 VN 共用這一份設定：位址、profile、模型檔都只有這裡。漫畫的專案用哪一組由 project.yaml 的 comfy_profile 決定；VN 這本書用哪一組在「素材 → 畫風（這本書）」。"),
      field("位址", h("div", { class: "row" },
        h("input", { value: form.comfyui.base_url, style: "width:320px", oninput: (e) => { form.comfyui.base_url = e.target.value.trim(); } }),
        h("button", { class: "sm", onclick: async () => {
          testOut.style.color = ""; testOut.textContent = "測試中…";
          try { const r = await FE.api("/api/settings/comfyui/test", { body: { base_url: form.comfyui.base_url } });
            testOut.style.color = "var(--ok)"; testOut.textContent = "✔ " + r.message + (r.device ? `（${r.device}）` : "");
          } catch (error) { testOut.style.color = "var(--bad)"; testOut.textContent = "✖ " + error.message; }
        } }, "測試連線"),
        h("button", { class: "sm", onclick: async () => {
          testOut.style.color = ""; testOut.textContent = "抓清單…";
          try { comfyModels = await FE.api("/api/settings/comfyui/models", { method: "POST", body: { base_url: form.comfyui.base_url } });
            const counts = ["unet", "clip", "vae", "lora"].map((k) => `${k} ${(comfyModels[k] || []).length}`).join("／");
            testOut.style.color = "var(--ok)"; testOut.textContent = "✔ 抓到 " + counts; drawComfy();
          } catch (error) { testOut.style.color = "var(--bad)"; testOut.textContent = "✖ " + error.message; }
        } }, "抓模型清單")),
        "同一臺 ComfyUI 一次只掛一組模型：換 profile 就是換掛那一組檔案。測試與抓清單用的都是上面這個位址（改完記得按最下面的「儲存設定」）。"),
      field("預設 profile（漫畫專案沒指定 comfy_profile 時用它；VN 這本書在「素材 → 畫風（這本書）」挑）", h("div", { class: "row" }, presetSelect)),
      field("選擇要編輯的 profile", h("div", { class: "row" }, list,
        h("button", { class: "sm", onclick: () => {
          const name = newName.value.trim();
          if (!/^[a-z0-9][a-z0-9_-]*$/.test(name)) return toast("名稱只能用小寫英文、數字、底線、連字號", "bad");
          if (form.comfyui.profiles[name]) return toast("已經有同名 profile", "bad");
          form.comfyui.profiles[name] = { kind: "anima", workflow: "", models: { unet: "", clip: "", vae: "" }, negative: "", loras: [] };
          newName.value = ""; comfyEdit = name; drawComfy();
        } }, "新增"),
        h("button", { class: "sm", onclick: () => {
          if (!comfyEdit) return toast("先選一個 profile", "bad");
          let name = comfyEdit + "_copy"; let i = 2;
          while (form.comfyui.profiles[name]) name = comfyEdit + "_copy" + (i++);
          form.comfyui.profiles[name] = JSON.parse(JSON.stringify(form.comfyui.profiles[comfyEdit]));
          comfyEdit = name; drawComfy();
        } }, "複製"),
        h("button", { class: "sm ghost", onclick: async () => {
          if (!comfyEdit) return;
          if (!(await FE.confirm(`刪除 profile「${comfyEdit}」？按「儲存設定」後生效。`, { danger: true, ok: "刪除" }))) return;
          delete form.comfyui.profiles[comfyEdit];
          if (form.comfyui.default_profile === comfyEdit) form.comfyui.default_profile = "";
          comfyEdit = Object.keys(form.comfyui.profiles)[0] || ""; drawComfy();
        } }, "刪除")), h("div", { class: "row" }, newName)),
      ...edits,
      testOut));
  };

  const comfyCard = () => comfyOut;

  const save = async () => {
    try {
      const body = { executors: { default: form.default, providers: form.providers, remove: form.remove }, paths: form.paths, comfyui: form.comfyui, tagcomplete: form.tagcomplete, server: form.server, features: form.features, stage_llm: form.stage_llm, local_runtime: form.local_runtime, lab_style: form.lab_style, updates: form.updates };
      const r = await FE.api("/api/settings", { method: "PUT", body });
      window.T2VN_FEATURES = { ...(window.T2VN_FEATURES || {}), ...form.features };
      if (window.clearTagCompleteCache) window.clearTagCompleteCache();
      toast(r.restart_required ? "已存檔。埠號要重新啟動工作台才會生效" : "設定已儲存"); refreshChip(); Executors.reload(); FE.route();
    } catch (error) { fail(error); }
  };
  drawComfy();

  const TAB_KEY = "settings_tab";
  const TABS = [
    ["ai", "AI 執行者"],
    ["comfy", "ComfyUI（出圖）"],
    ["downloads", "模型／語音下載"],
    ["general", "一般與路徑"],
  ];
  let activeTab = FE.store.get(TAB_KEY, "ai");
  if (!TABS.some(([k]) => k === activeTab)) activeTab = "ai";

  /* ---- 本機推論底座與 GPU/VRAM 儀表板（比照 NS Runtime Dashboard，支援一鍵啟動 llama.cpp / Basalt） ---- */
  const rtBody = h("div", { class: "stack small" }, "讀取本機硬體與模型狀態中…");
  async function loadRuntimeCard(force = false) {
    try {
      const [rt, disc] = await Promise.all([
        FE.api(`/api/runtime/status${force ? "?force=true" : ""}`),
        FE.api("/api/runtime/discover").catch(() => ({ bins: {}, models: [], launchers: [] })),
      ]);
      const gpus = (rt.gpu && rt.gpu.gpus) || [];
      const ll = rt.llama || {};
      const cf = rt.comfyui || {};
      const launchers = disc.launchers || [];
      const localModels = disc.models || [];
      const DEFAULT_ARGS = {
        llama: "-ngl 99 -c 16384 -fa on -ctk q8_0 -ctv q8_0 -np 1",
        basalt: "--max-context 32768 --fit-max-tokens",
      };
      const ARG_PRESETS = [
        ["llama 16G 省顯存", "-ngl 99 -c 16384 -fa on -ctk q8_0 -ctv q8_0 -np 1"],
        ["llama 32K 長文", "-ngl 99 -c 32768 -fa on -ctk q8_0 -ctv q8_0 -np 1"],
        ["llama MoE 分流", "-ngl 99 -c 16384 -fa on -ctk q8_0 -ctv q8_0 -np 1 --n-cpu-moe 16"],
        ["Basalt 預設", "--max-context 32768 --fit-max-tokens"],
      ];
      const launchOpts = [
        ...localModels.map((m) => ({ kind: "model", key: m.name, engine: m.engine, path: m.path, label: `[${m.engine === "basalt" ? "Basalt" : "llama"}] ${m.name}` })),
        ...launchers.map((l) => ({ kind: "bat", key: l.id, engine: l.engine, path: l.path, label: `${l.label}（腳本）` })),
      ];
      const launchSel = h("select", { style: "min-width:300px;max-width:100%" },
        launchOpts.map((o, idx) => h("option", { value: String(idx) }, o.label)));
      const argsInput = h("input", {
        style: "width:min(540px,100%);font-family:monospace",
        placeholder: "此模型專屬啟動參數（例如 -ngl 99 -c 16384 -fa on -ctk q8_0 -ctv q8_0 -np 1）",
      });
      const argsHint = h("div", { class: "small muted" }, "");
      const syncArgsForSelected = () => {
        const cur = launchOpts[Number(launchSel.value) || 0];
        if (!cur) return;
        if (cur.kind === "bat") {
          argsInput.value = "";
          argsInput.disabled = true;
          argsHint.textContent = "目前選到的是 .bat 啟動腳本（參數寫在腳本內）；若要自訂每模型參數，請選上方 [llama] 或 [Basalt] 模型檔。";
        } else {
          argsInput.disabled = false;
          const saved = (form.local_runtime.model_args || {})[cur.key];
          argsInput.value = saved !== undefined ? saved : (DEFAULT_ARGS[cur.engine] || DEFAULT_ARGS.llama);
          argsHint.textContent = saved !== undefined
            ? `已載入「${cur.key}」的專屬啟動參數（修改後可按「儲存此模型參數」）。`
            : `尚未替「${cur.key}」存過專屬參數，目前套用 ${cur.engine} 推薦預設值。`;
        }
      };
      launchSel.addEventListener("change", syncArgsForSelected);
      argsInput.addEventListener("input", () => {
        const cur = launchOpts[Number(launchSel.value) || 0];
        if (cur && cur.kind === "model") form.local_runtime.model_args[cur.key] = argsInput.value.trim();
      });
      syncArgsForSelected();

      const binBox = h("details", { style: "margin-top:6px" },
        h("summary", { class: "small muted", style: "cursor:pointer" }, "執行檔路徑與埠號覆寫（留空＝自動從 NS / t2x-suite 偵測）"),
        h("div", { class: "stack", style: "margin-top:6px" },
          field("llama-server.exe 路徑", h("input", {
            value: form.local_runtime.llama_bin,
            placeholder: (disc.bins && disc.bins.llama) ? `自動偵測：${disc.bins.llama}` : "留空自動偵測",
            style: "width:min(520px,100%)",
            oninput: (e) => { form.local_runtime.llama_bin = e.target.value.trim(); },
          })),
          field("basalt.exe 路徑", h("input", {
            value: form.local_runtime.basalt_bin,
            placeholder: (disc.bins && disc.bins.basalt) ? `自動偵測：${disc.bins.basalt}` : "留空自動偵測",
            style: "width:min(520px,100%)",
            oninput: (e) => { form.local_runtime.basalt_bin = e.target.value.trim(); },
          })),
          field("本機 LLM 埠號", h("input", {
            type: "number", min: 1024, max: 65535, value: form.local_runtime.port || 8080, style: "width:100px",
            oninput: (e) => { form.local_runtime.port = Number(e.target.value) || 8080; },
          }))));

      rtBody.replaceChildren(
        h("div", { class: "row", style: "gap:12px;flex-wrap:wrap" },
          gpus.length
            ? gpus.map((g) => h("div", { class: "card", style: "margin:0;padding:8px 12px;min-width:220px" },
                h("strong", {}, g.name),
                h("div", { class: "muted" }, `VRAM：${g.vram_used_gb} / ${g.vram_total_gb} GB · GPU ${g.util_pct}%`),
                h("div", { class: "bar" }, h("i", { style: `width:${Math.min(100, Math.round(g.vram_used_gb / Math.max(0.1, g.vram_total_gb) * 100))}%` }))))
            : h("span", { class: "muted" }, "未偵測到 NVIDIA GPU"),
          h("div", { class: "card", style: "margin:0;padding:8px 12px;min-width:240px" },
            h("strong", {}, `本機 LLM（${ll.engine === "basalt" ? "Basalt" : "llama.cpp / Basalt"}）`),
            h("div", {}, ll.ready ? badge(`● 執行中：${ll.loaded_model}`, "ok") : badge("○ 未連線／待機", "")),
            h("div", { class: "muted" }, ll.base_url || "http://127.0.0.1:8080/v1"),
            ll.last_error ? h("div", { class: "small", style: "color:var(--bad);margin-top:4px;max-width:340px;word-break:break-word" }, "✖ " + ll.last_error) : ""),
          h("div", { class: "card", style: "margin:0;padding:8px 12px;min-width:200px" },
            h("strong", {}, "ComfyUI 出圖引擎"),
            h("div", {}, cf.ready ? badge("● 執行中", "info") : badge("○ 未連線", "")),
            h("div", { class: "muted" }, cf.base_url || ""))),
        launchOpts.length ? h("div", { class: "stack", style: "margin-top:8px;padding:8px 10px;border-radius:8px;background:color-mix(in srgb,var(--accent,#3b82f6) 6%,transparent)" },
          h("div", { class: "row", style: "gap:8px;flex-wrap:wrap;align-items:center" },
            h("span", { class: "small", style: "font-weight:600" }, "選擇本機模型（llama / Basalt）："),
            launchSel,
            h("button", {
              class: "sm ok",
              onclick: async (ev) => {
                const b = ev.currentTarget;
                const cur = launchOpts[Number(launchSel.value) || 0];
                if (!cur) return;
                b.disabled = true;
                b.textContent = "啟動中…";
                try {
                  const body = cur.kind === "bat"
                    ? { bat_path: cur.path, port: form.local_runtime.port || 8080 }
                    : {
                        engine: cur.engine,
                        bin_path: form.local_runtime[cur.engine === "basalt" ? "basalt_bin" : "llama_bin"] || (disc.bins || {})[cur.engine] || "",
                        model_path: cur.path,
                        port: form.local_runtime.port || 8080,
                        extra_args: argsInput.value.trim(),
                      };
                  const r = await FE.api("/api/runtime/llama/start", { method: "POST", body });
                  argsHint.style.color = r.ok ? "var(--ok)" : "var(--bad)";
                  argsHint.textContent = (r.ok ? "✔ " : "✖ ") + (r.message || (r.ok ? "已啟動" : "啟動失敗"));
                  toast(r.message || (r.ok ? "已啟動" : "啟動失敗"), r.ok ? "ok" : "bad");
                  if (r.ok) {
                    setTimeout(() => { loadRuntimeCard(true); if (window.T2VNRuntime) T2VNRuntime.refresh(true); }, 3000);
                    setTimeout(() => { loadRuntimeCard(true); if (window.T2VNRuntime) T2VNRuntime.refresh(true); }, 8000);
                  }
                } catch (err) {
                  argsHint.style.color = "var(--bad)";
                  argsHint.textContent = "✖ 啟動失敗：" + err.message;
                  fail(err);
                } finally {
                  b.disabled = false;
                  b.textContent = "一鍵啟動本機模型";
                }
              },
            }, "一鍵啟動本機模型"),
            (ll.ready || ll.managed) ? h("button", {
              class: "sm danger",
              onclick: async () => {
                const r = await FE.api("/api/runtime/llama/stop", { method: "POST", body: {} });
                toast(r.message || "已停止", "ok");
                setTimeout(() => { loadRuntimeCard(true); if (window.T2VNRuntime) T2VNRuntime.refresh(true); }, 800);
              },
            }, "停止本機 LLM（釋放 VRAM）") : ""),
          h("div", { class: "row", style: "gap:6px;flex-wrap:wrap;align-items:center" },
            h("span", { class: "small" }, "啟動參數："),
            argsInput,
            h("button", {
              class: "sm primary",
              onclick: async () => {
                const cur = launchOpts[Number(launchSel.value) || 0];
                if (!cur || cur.kind !== "model") return toast("請先選取 [llama] 或 [Basalt] 模型檔", "warn");
                form.local_runtime.model_args[cur.key] = argsInput.value.trim();
                await FE.api("/api/settings", { method: "PUT", body: { local_runtime: form.local_runtime } });
                toast(`已儲存「${cur.key}」的啟動參數`, "ok");
                syncArgsForSelected();
              },
            }, "儲存此模型參數")),
          h("div", { class: "row", style: "gap:6px;flex-wrap:wrap;align-items:center" },
            h("span", { class: "small muted" }, "快速套用範本："),
            ...ARG_PRESETS.map(([label, val]) => h("button", {
              class: "sm ghost",
              onclick: () => {
                if (argsInput.disabled) return;
                argsInput.value = val;
                const cur = launchOpts[Number(launchSel.value) || 0];
                if (cur && cur.kind === "model") form.local_runtime.model_args[cur.key] = val;
              },
            }, label))),
          argsHint,
          binBox) : binBox,
        h("div", { class: "row", style: "margin-top:6px" },
          h("button", { class: "sm primary", onclick: () => { loadRuntimeCard(true); if (window.T2VNRuntime) T2VNRuntime.refresh(true); } }, "重新偵測"),
          (ll.ready || cf.ready) ? h("button", { class: "sm danger", onclick: async () => {
            const r = await FE.api("/api/runtime/vram/release", { method: "POST", body: {} });
            toast(r.message || "已釋放 VRAM", r.ok ? "ok" : "warn");
            setTimeout(() => { loadRuntimeCard(true); if (window.T2VNRuntime) T2VNRuntime.refresh(true); }, 800);
          } }, "釋放 VRAM（停 LLM ＋ 清 ComfyUI）") : ""));
    } catch (e) {
      rtBody.textContent = "無法讀取本機狀態：" + e.message;
    }
  }
  loadRuntimeCard();

  const STAGE_DEFS = [
    ["annotate", "章節標註與角色抽取", "長篇正文解析、對話歸屬與事件抽取（建議低溫 0.2）"],
    ["art_draft", "角色外觀與提示詞草擬", "自動生成角色外觀標籤、立繪與音訊提示詞（建議 0.4）"],
    ["avg_plan", "圖文差分 AVG 計畫", "單圖氛圍、粒子、特效與多段互動劇本（建議 0.6）"],
    ["short_plan", "短篇小說分鏡與劇本", "短篇拆幕、角色服裝階段與出圖提示詞（NSFW 建議指定本機無審查模型）"],
  ];
  const stageChoices = [["", "（跟隨全域預設）"]].concat(ex.choices.map((c) => [c.id, c.name || c.id]));
  const setStage = (sk, key, val) => {
    const cur = { ...(form.stage_llm[sk] || {}) };
    if (val === "" || val === null || val === undefined || (typeof val === "number" && !Number.isFinite(val))) {
      delete cur[key];
    } else {
      cur[key] = val;
    }
    if (Object.keys(cur).length) form.stage_llm[sk] = cur;
    else form.stage_llm[sk] = {};
  };
  const stageTable = h("table", {},
    h("thead", {}, h("tr", {}, ["階段", "指定執行者（模型）", "溫度（0~2，留空用供應商預設）"].map((t) => h("th", {}, t)))),
    h("tbody", {}, STAGE_DEFS.map(([sk, label, desc]) => {
      const cur = form.stage_llm[sk] || {};
      return h("tr", {},
        h("td", {}, h("strong", {}, label), h("div", { class: "small muted" }, desc)),
        h("td", {}, select(stageChoices, cur.executor || "", (v) => setStage(sk, "executor", v))),
        h("td", {}, h("input", {
          type: "number", min: 0, max: 2, step: 0.1, style: "width:96px",
          placeholder: "預設",
          value: cur.temperature !== undefined && cur.temperature !== null ? String(cur.temperature) : "",
          oninput: (e) => {
            const raw = e.target.value.trim();
            setStage(sk, "temperature", raw === "" ? "" : Number(raw));
          },
        })));
    })));

  const paneAi = h("div", {},
    foldCard("本機推論引擎與 GPU / VRAM 現況", { tone: "ai", open: true, hint: "即時偵測本機 llama-server、Basalt、ComfyUI 與顯存使用" }, rtBody),
    foldCard("預設 AI 執行者", { tone: "ai", open: true },
      h("div", { class: "row" }, defaultSelect, h("span", { class: "small muted" }, "沒特別指定時，標註、抽取與短篇分鏡用這個。右側 AI 面板可以臨時改用別的。"))),
    foldCard("分階段 AI 模型與溫度設定", { tone: "ai", open: true, hint: "可為不同工作階段指定雲端或本機模型與溫度（例如短篇 R18 指定本機無審查模型）" }, stageTable),
    ...ex.providers.map((p) => { const c = providerCard(p); c.classList.add("tone-ai"); return c; }),
    foldCard("新增自訂 OpenAI 相容伺服器", { tone: "ai", open: false, hint: "vLLM、LM Studio、Ollama、Basalt 的 /v1" }, addCustom));

  const styleBox = h("div", { class: "stack small" }, "讀取畫風預設中…");
  FE.api("/api/lab/styles").then((r) => {
    const presets = (r && r.presets) || [];
    const selSt = h("select", { style: "min-width:300px", onchange: (e) => { form.lab_style.preset = e.target.value; } },
      presets.map((p) => h("option", { value: p.id, selected: (form.lab_style.preset || "") === p.id }, p.label)));
    const customIn = h("input", {
      value: form.lab_style.custom_tags || "",
      placeholder: "選填：額外附加的畫風前綴（例如 @artist, soft shading）",
      style: "width:min(520px,100%)",
      oninput: (e) => { form.lab_style.custom_tags = e.target.value.trim(); },
    });
    styleBox.replaceChildren(
      h("div", { class: "small muted" }, "視覺實驗室（短篇小說匯入、圖文差分 AVG、共用小分鏡）共用這組基礎畫風，會自動依 Anima（標籤）或 MOSS-Image（自然語言）套用。"),
      field("基礎畫風預設", selSt),
      field("額外自訂畫風詞（選填）", customIn));
  }).catch(() => { styleBox.textContent = "無法載入畫風預設"; });

  const paneComfy = h("div", {},
    foldCard("視覺實驗室共用基礎畫風預設", { tone: "gen", open: true, hint: "同時支援 Anima 與 MOSS-Image，按上方「儲存設定」生效" }, styleBox),
    foldCard("ComfyUI 出圖設定與 Profile", { tone: "gen", open: true, hint: "管理 Anima / MOSS / 模型與取樣預設" }, comfyCard()));

  /* ---- 建議安裝的模型清單（部位偵測 ONNX 等） ---- */
  const recModelsBox = h("div", { class: "stack small" }, "檢查已安裝的偵測模型…");
  async function loadRecModels() {
    try {
      const r = await FE.api("/api/models/recommended");
      const items = (r && r.items) || [];
      recModelsBox.replaceChildren(
        h("div", { class: "small muted" }, "視覺實驗室（單圖動態、圖文差分、短篇）共用的輕量本機 ONNX 模型；安裝後可自動偵測臉、眼、口、胸、下陰並自動產生局部彈性遮罩與特效錨點。"),
        h("table", {},
          h("thead", {}, h("tr", {}, ["模型", "用途", "大小", "狀態", "操作"].map((t) => h("th", {}, t)))),
          h("tbody", {}, items.map((m) => h("tr", {},
            h("td", {}, h("strong", {}, m.name), h("div", { class: "small muted" }, m.rel_path)),
            h("td", { class: "small" }, m.desc),
            h("td", { class: "small" }, m.installed ? `${m.size_mb} MB` : m.size_hint),
            h("td", {}, m.installed ? badge("已安裝", "ok") : badge("未安裝", "warn")),
            h("td", {}, m.installed
              ? h("span", { class: "small muted" }, "就緒")
              : (m.can_download ? h("button", {
                  class: "sm primary",
                  onclick: async (ev) => {
                    const b = ev.currentTarget;
                    b.disabled = true; b.textContent = "下載中…";
                    try {
                      const d = await FE.api("/api/models/recommended/download", { method: "POST", body: { id: m.id } });
                      toast(`已下載 ${m.name}（${d.size_mb} MB）`, "ok");
                      loadRecModels();
                    } catch (err) { fail(err); b.disabled = false; b.textContent = "一鍵下載"; }
                  },
                }, "一鍵下載") : h("span", { class: "small muted" }, "請手動放入"))))))));
    } catch (e) { recModelsBox.textContent = "無法讀取模型清單：" + e.message; }
  }
  loadRecModels();

  const paneGeneral = h("div", {},
    foldCard("成人向內容（NSFW／R18）", { tone: "adult", open: true, badge: form.features.adult_mode ? "已啟用" : "SFW 模式", badgeKind: form.features.adult_mode ? "warn" : "ok" },
      h("div", { class: "small muted" },
        "預設關閉（一般向 SFW 模式）：隱藏視覺實驗室的 R18 差分選項、成人向 HTML 連結，封裝出的一般向 HTML 也不含律動／高潮控制項。勾選後可一鍵啟用成人向創作與雙版本分檔匯出。"),
      h("label", { class: "row small", style: "align-items:center;gap:6px" },
        h("input", { type: "checkbox", checked: form.features.adult_mode, onchange: (e) => { form.features.adult_mode = e.target.checked; } }),
        "啟用成人向內容（features.adult_mode）"),
      h("div", { class: "small muted" }, "按「儲存設定」立即生效；關閉時不會刪除既有檔案，只是從介面與 API 隱藏。")),
    foldCard("建議安裝的模型清單（部位偵測與本機工具）", { tone: "ai", open: true, hint: "自動偵測臉／眼／口／胸／下陰的輕量 ONNX 模型，全視覺實驗室共用" }, recModelsBox),
    foldCard("檔案與書庫位置", { tone: "main", open: true },
      field("作品存放位置（匯入的章節、標註、原型、之後的圖片都放這裡）", h("div", { class: "row" }, worksInput,
        h("button", { class: "sm", onclick: () => browse((p) => { worksInput.value = p; form.paths.works_dir = p; }, { dirs: true, start: paths.works_dir }) }, "瀏覽…"),
        h("button", { class: "sm", onclick: () => { worksInput.value = ""; form.paths.works_dir = ""; } }, "用預設")),
        "目前：" + paths.works_dir + "。改位置不會搬移已有的書，要自己把舊資料夾整個複製過去。"),
      field("書庫位置（novel-studio 的書；唯讀，只會讀取）", h("div", { class: "row" }, libInput,
        h("button", { class: "sm", onclick: () => browse((p) => { libInput.value = p; form.paths.book_library = p; }, { dirs: true, start: paths.book_library }) }, "瀏覽…")),
        paths.library_exists ? "" : "⚠ 找不到這個資料夾"),
      field("專案資料夾（程式與設定檔所在，不能在這裡改）", h("code", {}, paths.project_root))),
    (() => {
      const tcTagInput = h("input", { value: form.tagcomplete.tag_csv, style: "width:min(440px,100%)", placeholder: "例如 danbooru.csv（留空則由下方 Forge 資料夾自動偵測）", oninput: (e) => { form.tagcomplete.tag_csv = e.target.value.trim(); } });
      const tcZhInput = h("input", { value: form.tagcomplete.tag_zh_csv, style: "width:min(440px,100%)", placeholder: "例如 danbooru-0-zh.csv（支援中文反查英文標籤）", oninput: (e) => { form.tagcomplete.tag_zh_csv = e.target.value.trim(); } });
      const tcForgeInput = h("input", { value: form.tagcomplete.forge_dir, style: "width:min(440px,100%)", placeholder: "選填：Forge／WebUI 根資料夾（自動找 tagcomplete 擴充）", oninput: (e) => { form.tagcomplete.forge_dir = e.target.value.trim(); } });
      const resolved = tc.resolved || {};
      const statusText = (resolved.tag_csv || resolved.tag_zh_csv)
        ? `✔ 已啟用：${[resolved.tag_csv ? "英文表" : "", resolved.tag_zh_csv ? "中文表" : ""].filter(Boolean).join(" ＋ ")}`
        : "尚未偵測到標籤 CSV（填入路徑並按「儲存設定」後，各繪圖提示詞欄位即啟用自動補全）";
      return foldCard("標籤補全（TagComplete）", { tone: "gen", open: false },
        h("div", { class: "small muted" }, "在角色外觀、畫風、ComfyUI 提示詞欄位打英文前綴、別名、@畫師或中文時自動跳出 Danbooru 標籤補全。"),
        field("Danbooru 標籤 CSV（tag_csv）", h("div", { class: "row" }, tcTagInput,
          h("button", { class: "sm", onclick: () => browse((p) => { tcTagInput.value = p; form.tagcomplete.tag_csv = p; }, { start: form.tagcomplete.tag_csv }) }, "瀏覽…"))),
        field("中文對照 CSV（tag_zh_csv）", h("div", { class: "row" }, tcZhInput,
          h("button", { class: "sm", onclick: () => browse((p) => { tcZhInput.value = p; form.tagcomplete.tag_zh_csv = p; }, { start: form.tagcomplete.tag_zh_csv }) }, "瀏覽…"))),
        field("Forge 資料夾（forge_dir，選填）", h("div", { class: "row" }, tcForgeInput,
          h("button", { class: "sm", onclick: () => browse((p) => { tcForgeInput.value = p; form.tagcomplete.forge_dir = p; }, { dirs: true, start: form.tagcomplete.forge_dir }) }, "瀏覽…"))),
        h("div", { class: "small", style: (resolved.tag_csv || resolved.tag_zh_csv) ? "color:var(--ok)" : "color:var(--ink-2)" }, statusText));
    })(),
    foldCard("漫畫（舊版）", { tone: "sys", open: false },
      h("div", { class: "small muted" },
        "頁漫改編已移到 Manga Studio。勾選後 T2VN 會重新顯示舊版漫畫分頁、匯入書時可以順便建漫畫專案、同步視覺卡時一併更新漫畫角色卡。"),
      h("label", { class: "row small", style: "align-items:center;gap:6px" },
        h("input", { type: "checkbox", checked: form.features.legacy_comic, onchange: (e) => { form.features.legacy_comic = e.target.checked; } }),
        "啟用舊版漫畫（features.legacy_comic）"),
      h("div", { class: "small muted" }, "按「儲存設定」後重新整理頁面，左導覽才會換。舊專案怎麼搬到 Manga Studio，見任一本書的「漫畫」頁。")),
    foldCard("伺服器埠號", { tone: "sys", open: false },
      field("工作台埠號", h("input", { type: "number", min: 1024, max: 65535, value: form.server.port, style: "width:100px", oninput: (e) => { form.server.port = Number(e.target.value); } }),
        `預設 7866；目前執行在 ${st.server.running_port ?? "?"}。改了要關掉工作台再啟動。`)),
    (() => {
      const verInfo = h("div", { class: "small muted" }, "讀取目前版本中…");
      FE.api("/api/health").then((hv) => {
        const parts = [`v${hv.version || "?"}`];
        if (hv.branch) parts.push(`分支 ${hv.branch}`);
        if (hv.commit) parts.push(`@${hv.commit}`);
        verInfo.textContent = "目前版本：" + parts.join(" · ");
      }).catch(() => { verInfo.textContent = "無法取得目前版本資訊"; });
      const chSel = select(
        [["stable", "穩定版（GitHub Releases）"], ["dev", "測試版（dev 分支最新 commit）"]],
        form.updates.channel,
        (v) => { form.updates.channel = v; }
      );
      return foldCard("版本與更新", { tone: "sys", open: true, hint: "對齊 Novel Studio 雙通道檢查與一鍵更新" },
        verInfo,
        h("label", { class: "row small", style: "align-items:center;gap:6px;margin-top:6px" },
          h("input", {
            type: "checkbox",
            checked: form.updates.auto_check,
            onchange: (e) => { form.updates.auto_check = e.target.checked; },
          }),
          "啟動工作台時自動檢查新版本（updates.auto_check）"),
        field("更新通道（updates.channel）", chSel, "非 Git 環境（Zipball 下載）將自動固定追蹤穩定版。"),
        h("div", { class: "row", style: "margin-top:8px;gap:8px" },
          h("button", {
            class: "sm primary",
            onclick: () => { if (window.T2VNUpdate) T2VNUpdate.openModal(form.updates.channel, true); },
          }, "立即檢查更新"),
          h("button", {
            class: "sm",
            onclick: () => { if (window.T2VNUpdate) T2VNUpdate.showLogModal(); },
          }, "查看更新日誌")));
    })());

  /* ---------------------------------------------------------------- 模型／語音下載 */
  const dlStatusBox = h("div", { class: "stack small" }, "讀取本機音庫與模型狀態中…");
  const dlResultBox = h("div", { class: "small", style: "display:none;padding:8px 10px;border-radius:6px;border:1px solid var(--ok);margin-top:6px" });
  const copyText = async (txt) => {
    try { await navigator.clipboard.writeText(txt); toast("已複製路徑"); }
    catch (_e) { toast("複製失敗，請手動選取", "bad"); }
  };
  const showDlResult = (ok, lines, targetPath) => {
    dlResultBox.style.display = "";
    dlResultBox.style.borderColor = ok ? "var(--ok)" : "var(--bad)";
    dlResultBox.style.color = ok ? "var(--ok)" : "var(--bad)";
    const children = lines.map((line) => h("div", {}, line));
    if (targetPath) {
      children.push(h("div", { class: "row", style: "gap:8px;align-items:center;flex-wrap:wrap;margin-top:4px" },
        h("code", { style: "user-select:all" }, targetPath),
        h("button", { type: "button", class: "sm", onclick: () => copyText(targetPath) }, "複製路徑")));
    }
    dlResultBox.replaceChildren(...children);
  };
  const renderDownloadsStatus = (d) => {
    const dir = d.voice_refs_dir || "";
    const slots = d.slots || [];
    const cosy = d.cosyvoice3 || {};
    const cosyReady = Boolean(cosy.ready);
    dlStatusBox.replaceChildren(
      h("div", { class: "row", style: "gap:8px;align-items:center;flex-wrap:wrap" },
        h("span", { class: "muted" }, "共用參考音庫路徑："),
        h("code", { style: "user-select:all" }, dir || "（未知）"),
        dir ? h("button", { type: "button", class: "sm", onclick: () => copyText(dir) }, "複製路徑") : "",
        h("span", { class: "grow" }),
        h("button", { type: "button", class: "sm", onclick: () => loadDownloadsStatus() }, "重新檢查")),
      h("div", { class: "row", style: "gap:8px;flex-wrap:wrap;margin-top:6px" },
        badge(`音庫總計 ${d.voice_refs_total || 0} 檔`, "info"),
        ...slots.map((s) => badge(`${s.title.split("（")[0]} ${s.installed}/${s.expected}`, s.installed >= s.expected ? "ok" : (s.installed > 0 ? "warn" : ""))),
        badge(`自訂／角色音檔 ${d.custom_count || 0} 檔`, d.custom_count > 0 ? "ok" : "")),
      h("hr", { style: "border:none;border-top:1px solid var(--line);margin:8px 0" }),
      h("div", { class: "row", style: "gap:8px;align-items:center;flex-wrap:wrap" },
        h("strong", {}, "CosyVoice 3 模型（ComfyUI 本機）："),
        badge(cosyReady ? "必要檔案就緒" : (cosy.found ? "缺少部分檔案" : "尚未偵測到"), cosyReady ? "ok" : "warn")),
      cosy.found
        ? h("div", { class: "small muted" },
            "偵測位置：", h("code", { style: "user-select:all" }, cosy.resolved_dir || cosy.model_dir),
            `（必要檔已有：${(cosy.present_files || []).join(", ") || "無"}` +
            ((cosy.missing_files && cosy.missing_files.length) ? `；缺少：${cosy.missing_files.join(", ")}` : "") + "）")
        : h("div", { class: "small muted" }, "尚未在常見磁碟偵測到 Fun-CosyVoice3-0.5B 資料夾；首次在 ComfyUI 執行 FL_CosyVoice3_ModelLoader 時會自動下載到該處。"),
      h("details", { class: "small", style: "margin-top:4px;padding:6px 10px;border-radius:6px;border:1px dashed var(--line)" },
        h("summary", { style: "cursor:pointer;font-weight:600" }, "[?] 說明：公開版節點與本機精簡版的差異（為何不用抓 9.75 GB）"),
        h("div", { class: "muted", style: "margin-top:6px;line-height:1.55" },
          h("div", {}, "・上游公開版 ComfyUI_FL-CosyVoice3 預設沒有過濾檔案，首次下載會把整個 HuggingFace repo（約 9.75 GB）全抓下來，包含一般單句推理用不到的 llm.rl.pt 與 speech_tokenizer_v3.batch.onnx。"),
          h("div", {}, "・本專案只需 llm.pt、speech_tokenizer_v3.onnx（以及 flow.pt / hift.pt / campplus.onnx / flow.decoder.estimator.fp32.onnx）即可正常 zero-shot 克隆配音。"),
          h("div", {}, "・若重裝或更新節點，可在 ComfyUI_FL-CosyVoice3\\utils\\model_manager.py 的 download_model_huggingface() 加上："),
          h("code", { style: "display:block;margin-top:4px;padding:4px 6px;user-select:all" }, 'ignore_patterns=["llm.rl.pt", "speech_tokenizer_v3.batch.onnx"]'))));
  };
  const loadDownloadsStatus = async () => {
    try {
      const d = await FE.api("/api/settings/downloads");
      renderDownloadsStatus(d);
    } catch (err) {
      dlStatusBox.replaceChildren(h("div", { class: "small bad" }, `讀取下載狀態失敗：${err && err.message ? err.message : err}`));
    }
  };
  const galUrlIn = h("input", { type: "url", placeholder: "貼上公開語音庫網頁 URL（例如 WaveSpeed 繁中／英文／日文語音庫頁）", style: "min-width:340px;flex:1" });
  const galPrefixSel = h("select", { style: "width:160px" },
    h("option", { value: "ws_" }, "ws_（繁體中文）"),
    h("option", { value: "ws_en_" }, "ws_en_（英文）"),
    h("option", { value: "ws_ja_" }, "ws_ja_（日文）"),
    h("option", { value: "custom_" }, "custom_（自訂）"));
  const galOverwriteCb = h("input", { type: "checkbox" });
  const galBtn = h("button", {
    type: "button", class: "sm primary",
    onclick: async () => {
      const u = galUrlIn.value.trim();
      if (!u) return toast("請先貼上語音庫網頁 URL", "bad");
      galBtn.disabled = true;
      galBtn.textContent = "解析與下載中…";
      showDlResult(true, ["正在解析網頁音檔清單並下載，請稍候…"], "");
      try {
        const res = await FE.api("/api/settings/downloads/voice-gallery", {
          body: { gallery_url: u, prefix: galPrefixSel.value, overwrite: galOverwriteCb.checked },
        });
        if (res.status) renderDownloadsStatus(res.status);
        const lines = [
          `✔ 批次下載完成：共解析 ${res.total} 檔（新增 ${res.downloaded_count} 檔、略過已存在 ${res.skipped_count} 檔${res.failed_count ? `、失敗 ${res.failed_count} 檔` : ""}）。`,
          "已下載至以下資料夾（回短篇頁按 Ctrl+F5 即可在聲線表選用）：",
        ];
        if (res.failed && res.failed.length) {
          lines.push(`失敗檔案：${res.failed.map((f) => `${f.file}（${f.error}）`).join("、")}`);
        }
        showDlResult(res.failed_count === 0, lines, res.target_dir);
        toast(`下載完成（新增 ${res.downloaded_count} 檔）`, res.failed_count === 0 ? "ok" : "bad");
      } catch (err) {
        showDlResult(false, [`✖ 下載失敗：${err && err.message ? err.message : err}`], "");
      } finally {
        galBtn.disabled = false;
        galBtn.textContent = "批次解析並下載";
      }
    },
  }, "批次解析並下載");

  const directUrlIn = h("input", { type: "url", placeholder: "貼上單一音檔直鏈（.mp3 / .wav / .flac / .ogg / .m4a）", style: "min-width:300px;flex:1" });
  const directNameIn = h("input", { type: "text", placeholder: "選填檔名（如：ws_hero.mp3）", style: "width:180px" });
  const directBtn = h("button", {
    type: "button", class: "sm",
    onclick: async () => {
      const u = directUrlIn.value.trim();
      if (!u) return toast("請先貼上音檔直鏈 URL", "bad");
      directBtn.disabled = true;
      directBtn.textContent = "下載中…";
      try {
        const res = await FE.api("/api/settings/downloads/voice-direct", {
          body: { url: u, filename: directNameIn.value.trim(), overwrite: galOverwriteCb.checked },
        });
        if (res.status) renderDownloadsStatus(res.status);
        const msg = res.skipped
          ? `✔ 檔案已存在（略過覆蓋，${res.size_kb} KB），位置如下：`
          : `✔ 已下載完成（${res.file}，${res.size_kb} KB），已存放於：`;
        showDlResult(true, [msg], res.saved_path || res.target_dir);
        toast(res.skipped ? "檔案已存在" : `已下載：${res.file}`, "ok");
      } catch (err) {
        showDlResult(false, [`✖ 下載失敗：${err && err.message ? err.message : err}`], "");
      } finally {
        directBtn.disabled = false;
        directBtn.textContent = "下載音檔";
      }
    },
  }, "下載音檔");

  const paneDownloads = h("div", { class: "stack" },
    foldCard("音庫與模型狀態", { tone: "sys", open: true }, dlStatusBox),
    foldCard("下載範例語音至共用音庫", { tone: "gen", open: true },
      h("div", { class: "small muted" }, "下載完成後會自動存到上方的 works/_lab/short/voice_refs/ 資料夾，並於下方明確顯示完整路徑。"),
      h("details", { class: "small", style: "margin:4px 0 6px;padding:6px 10px;border-radius:6px;border:1px dashed var(--line)" },
        h("summary", { style: "cursor:pointer;font-weight:600" }, "[?] 建議的公開範例語音來源與前綴規則"),
        h("div", { class: "muted", style: "margin-top:6px;line-height:1.55" },
          h("div", {}, "・推薦搜尋免費可商用、免浮水印的「WaveSpeed AI Voice Gallery」（8–10 秒，非常適合 CosyVoice 3 zero-shot 鎖聲線）。"),
          h("div", {}, "・對應前綴：繁體中文選 ws_、英文選 ws_en_、日文選 ws_ja_、自訂音檔選 custom_，下拉選單與試聽庫會自動依前綴分類。"),
          h("div", {}, "・也可以直接把任何 3–10 秒的 .flac / .wav / .mp3 放進 works/_lab/short/voice_refs/。"))),
      field("方式一：從公開語音庫網頁批次解析下載（JSON-LD AudioObject）",
        h("div", { class: "row", style: "gap:8px;flex-wrap:wrap;align-items:center" }, galUrlIn, galPrefixSel, galBtn)),
      field("方式二：從單一音檔直鏈 URL 下載",
        h("div", { class: "row", style: "gap:8px;flex-wrap:wrap;align-items:center" }, directUrlIn, directNameIn, directBtn)),
      h("label", { class: "row small", style: "align-items:center;gap:6px" },
        galOverwriteCb,
        "覆蓋已存在的同名檔案"),
      dlResultBox));
  loadDownloadsStatus();

  const panes = { ai: paneAi, comfy: paneComfy, general: paneGeneral, downloads: paneDownloads };
  const tabBtns = {};
  const selectTab = (key) => {
    activeTab = key;
    FE.store.set(TAB_KEY, key);
    for (const [k] of TABS) {
      panes[k].hidden = k !== key;
      tabBtns[k].className = tabClass(k === key);
      tabBtns[k].setAttribute("aria-selected", k === key ? "true" : "false");
    }
  };
  const tabBar = h("div", { class: "tabs", role: "tablist" }, TABS.map(([k, label]) => {
    const btn = h("div", { class: tabClass(k === activeTab), role: "tab", onclick: () => selectTab(k) }, label);
    tabBtns[k] = btn;
    return btn;
  }));
  selectTab(activeTab);

  const head = h("div", { class: "page-head-sticky" },
    h("h1", { style: "margin:0" }, "設定"),
    h("span", { class: "grow" }),
    h("span", { class: "small muted" }, `存到 ${st.config_path || "（沒有設定檔）"}（自動備份 .bak）`),
    h("button", { class: "primary", onclick: save }, "儲存設定"));

  ctx.view(head, tabBar, paneAi, paneComfy, paneGeneral, paneDownloads);
};
