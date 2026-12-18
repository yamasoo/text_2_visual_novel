/* 漫畫頁：漫畫專案（vendor/t2c）、章節、分鏡、嵌字、出圖、頁面與輸出。#/book/<id>/comic */
"use strict";

// 進行中的任務追蹤：離開這一頁時一起收掉。
const comicTrackers = new Set();
function closeComicTrackers() {
  for (const item of comicTrackers) item.close();
  comicTrackers.clear();
}

// bible 卡清單（GET …/bible）：每列回 placeholder 與 check_card 的 errors／warnings。
function bibleRows(bible) {
  return [
    ...(((bible && bible.characters) || []).map((row) => ({ row, kind: "角色" }))),
    ...(((bible && bible.locations) || []).map((row) => ({ row, kind: "地點" }))),
  ];
}

function bibleSummary(bible) {
  if (!bible) return "讀不到 bible 卡清單（GET …/bible 沒有回應）";
  const stat = (key, label) => {
    const rows = bible[key] || [];
    const bad = rows.filter((row) => (row.errors || []).length).length;
    const placeholders = rows.filter((row) => row.placeholder).length;
    const drafts = rows.filter((row) => row.draft).length;
    return label + " " + rows.length + " 張：" + (rows.length - bad) + " 張 0 error" +
      (bad ? "、" + bad + " 張有 error" : "") +
      (placeholders ? "（佔位 " + placeholders + "）" : "") +
      (drafts ? "（草稿 " + drafts + "）" : "");
  };
  return stat("characters", "角色") + "　" + stat("locations", "地點");
}

// 漫畫線的 t2c 人工值：標籤與 ui/page_appearance.js 同源，但那是另一個 classic script，這裡照抄不 import。
const COMIC_T2C_SECTIONS = [
  ["head", "頭：髮型髮色、眼型眼色、部位特徵；性別字與年齡一定要在這裡"],
  ["body", "身體：只放體型（slim build、muscular arms）"],
  ["upper", "上半身特徵（非服裝，如傷疤／刺青；無則留空）"],
  ["lower", "下半身特徵（非服裝；無則留空）"],
  ["accessory", "永久配件：眼鏡、髮夾、疤、痣（會隨服裝換的留在服裝）"],
];
const COMIC_T2C_OUTFIT_PARTS = [
  ["top", "上著"],
  ["bottom", "下著"],
  ["set", "整套：制服、圍裙、連身這類"],
];
const COMIC_T2C_HINT = "一行一個英文短語；動作詞（standing）與表情詞不要放進來";

function comicT2cText(items) {
  return Array.isArray(items) ? items.join("\n") : "";
}

function comicT2cLines(text) {
  return String(text || "")
    .split("\n")
    .map((line) => line.trim())
    .filter((line, index, all) => line && all.indexOf(line) === index);
}

// bible 角色列的 t2c 編輯器：第一次展開才打 GET …/art/cards/<id>/check，展開過就重用同一份節點。
function comicT2cEditor(row, opts) {
  const artBase = `/api/books/${opts.bookId}/art`;
  const host = h("div", {});
  const details = h("details", {},
    h("summary", { class: "small" }, "編輯 t2c 人工值（sections ＋ outfits.default）"), host);
  let loaded = false;
  let loading = false;

  const buildEditor = (data) => {
    const card = data.card || {};
    const cardSections = card.sections && typeof card.sections === "object" ? card.sections : {};
    const cardOutfit = (card.outfits && card.outfits.default) || {};
    const draft = data.draft || {};
    const makeInput = (table, key, label) => {
      const input = h("textarea", { rows: 2, style: "width:100%", placeholder: COMIC_T2C_HINT, value: comicT2cText(table[key]) });
      if (window.attachTagComplete) window.attachTagComplete(input, { sep: "\n" });
      return { key, input, node: h("div", { style: "margin-top:6px" }, h("div", { class: "small" }, label), input) };
    };
    const sectionInputs = COMIC_T2C_SECTIONS.map(([key, label]) => makeInput(cardSections, key, label));
    const outfitInputs = COMIC_T2C_OUTFIT_PARTS.map(([key, label]) => makeInput(cardOutfit, key, label));

    // 只放非空的段／部位；指紋（source_sha1）由伺服器處理，不送。
    const toPayload = () => {
      const sections = {};
      for (const item of sectionInputs) {
        const lines = comicT2cLines(item.input.value);
        if (lines.length) sections[item.key] = lines;
      }
      const outfit = {};
      for (const item of outfitInputs) {
        const lines = comicT2cLines(item.input.value);
        if (lines.length) outfit[item.key] = lines;
      }
      if (!Object.keys(sections).length && !Object.keys(outfit).length) return null;
      const t2c = {};
      if (Object.keys(sections).length) t2c.sections = sections;
      if (Object.keys(outfit).length) t2c.outfits = { default: outfit };
      return { t2c };
    };

    const sourceText = data.source === "t2c"
      ? "用外型卡的人工值（t2c）"
      : data.source === "derived"
        ? "還沒有人工值：bible 卡目前是提示詞粗拆"
        : "沒有外型卡：人工值無處可寫";
    const statusLine = h("div", { class: "row wrap" },
      h("span", { class: "small muted" }, sourceText),
      data.stale ? badge("人工值可能過期", "warn") : "");

    const issues = data.issues || [];
    const issuesHost = h("div", {}, issues.length
      ? issues.map((item) => h("div", { class: item.level === "error" ? "small bad" : "small" },
        (item.level === "error" ? "✖ " : "! ") + item.where + "：" + item.message))
      : h("div", { class: "small muted" }, "check_card 沒有問題"));

    const seedButton = h("button", { class: "sm", onclick: async () => {
      const draftSections = draft.sections || {};
      const draftOutfit = (draft.outfits && draft.outfits.default) || {};
      const filled = sectionInputs.some((item) => item.input.value.trim()) ||
        outfitInputs.some((item) => item.input.value.trim());
      if (filled && !(await FE.confirm("會蓋掉目前的內容，要填入粗拆初稿嗎？", { ok: "填入" }))) return;
      for (const item of sectionInputs) item.input.value = comicT2cText(draftSections[item.key]);
      for (const item of outfitInputs) item.input.value = comicT2cText(draftOutfit[item.key]);
      toast("已填入粗拆初稿（還沒存檔）");
    } }, "用提示詞粗拆初稿");

    const saveButton = h("button", { class: "sm primary", onclick: async () => {
      const payload = toPayload();
      if (!payload) { toast("至少要填一段", "warn"); return; }
      try {
        const result = await api(`${opts.base}/${opts.projectId}/bible/${row.id}/t2c`, { method: "PUT", body: payload });
        const bible = result.bible || {};
        const written = (bible.written || []).length;
        const drafts = (bible.drafts || []).length;
        const problems = (bible.issues || []).length;
        toast(`已存檔並重寫 bible：written ${written}／drafts ${drafts}／issues ${problems}`, "ok");
        if (opts.refresh) opts.refresh();
      } catch (error) { fail(error); }
    } }, "儲存");

    return h("div", { style: "padding:6px 0" },
      statusLine,
      h("div", { class: "row wrap" }, seedButton, saveButton),
      sectionInputs.map((item) => item.node),
      h("div", { class: "small muted", style: "margin-top:8px" }, "服裝（outfits.default）"),
      outfitInputs.map((item) => item.node),
      issuesHost);
  };

  async function load() {
    if (loaded || loading) return;
    loading = true;
    host.replaceChildren(h("div", { class: "small muted" }, "載入中…"));
    try {
      const data = await api(`${artBase}/cards/${row.id}/check`);
      loaded = true;
      loading = false;
      host.replaceChildren(buildEditor(data));
    } catch (error) {
      loading = false;
      host.replaceChildren(h("div", { class: "small muted" }, "載入失敗；收合再展開可以重試。"));
      fail(error);
    }
  }

  details.addEventListener("toggle", () => { if (details.open) load(); });
  return details;
}

function bibleCard(bible, opts = {}) {
  if (!bible) return h("div", { class: "card muted" }, "讀不到 bible 卡清單（GET …/bible 沒有回應）。");
  const rows = bibleRows(bible);
  if (!rows.length) return h("div", { class: "card muted" }, "這個專案還沒有 bible 卡；先跑 POST …/bible 產生角色卡與地點卡。");
  const cell = ({ row, kind }) => {
    const errors = row.errors || [];
    const warnings = row.warnings || [];
    const issues = errors.length + warnings.length;
    const editLink = opts.bookId
      ? (kind === "角色"
          ? h("a", { class: "small", style: "margin-left:8px", href: `#/book/${encodeURIComponent(opts.bookId)}/appearance?char=${encodeURIComponent(row.id)}` }, "去角色與外觀 →")
          : h("a", { class: "small", style: "margin-left:8px", href: `#/book/${encodeURIComponent(opts.bookId)}/bible` }, "去地點與設定集 →"))
      : "";
    const statusCell = h("td", {}, h("span", { class: "small muted" }, issues ? "有 " + issues + " 條" : "沒有問題"), editLink);
    // 佔位卡沒有外型卡，t2c 人工值無處可寫：不掛編輯器，只留一行說明。
    if (kind === "角色" && row.placeholder) {
      statusCell.append(h("div", { class: "small muted" }, "佔位卡沒有外型卡，人工值無處可寫"));
    }
    const head = h("tr", {},
      h("td", { style: "white-space:nowrap" }, row.id),
      h("td", { style: "white-space:nowrap" }, kind),
      h("td", {}, h("span", { class: "row wrap" },
        errors.length ? badge(errors.length + " error", "err") : badge("0 error", "ok"),
        warnings.length ? badge(warnings.length + " warn", "warn") : "",
        row.placeholder ? badge("佔位卡", "info") : "",
        row.draft ? badge("草稿", "warn") : "")),
      statusCell);
    const out = [head];
    if (kind === "角色" && !row.placeholder && opts.base && opts.bookId && opts.projectId) {
      out.push(h("tr", {}, h("td", { colspan: "4" }, comicT2cEditor(row, opts))));
    }
    if (!issues) return out;
    out.push(h("tr", {}, h("td", { colspan: "4" },
      h("details", {},
        h("summary", { class: "small" }, "看 " + issues + " 條"),
        errors.map((item) => h("div", { class: "small bad" }, "✖ " + item.where + "：" + item.message)),
        warnings.map((item) => h("div", { class: "small" }, "! " + item.where + "：" + item.message))))));
    return out;
  };
  const hasAnyErr = rows.some(({ row }) => (row.errors || []).length > 0);
  return h("details", { class: "card" },
    h("summary", { style: "cursor:pointer;font-weight:600" },
      (hasAnyErr ? "⚠ " : "") + "本專案角色／地點體檢快照（bible）：" + bibleSummary(bible)),
    h("div", { class: "small muted", style: "margin:8px 0" }, "這裡是共用資源衍生給漫畫引擎的唯讀檢查狀態；要修改外觀與設定建議點右側連結回「共用資源」。"),
    h("table", {},
      h("thead", {}, h("tr", {}, ["卡", "種類", "狀態", "檢查"].map((label) => h("th", {}, label)))),
      h("tbody", {}, rows.flatMap(cell))));
}

// 舊版漫畫頁（2026-12-03 起只在 config.yaml 的 features.legacy_comic 開啟時使用；平常漫畫在 Manga Studio）。
const legacyComicPage = async (ctx) => {
  const bookId = ctx.params.id;
  const rest = ctx.args || [];
  closeComicTrackers();
  ctx.signal.addEventListener("abort", closeComicTrackers, { once: true });
  ctx.crumbs([{ label: "書架", href: "#/" }, { label: bookId, href: `#/book/${bookId}` }, { label: "漫畫" }]);

  const STAGES = ["annotate", "plan", "script", "storyboard"];
  const STAGE_LABEL = { annotate: "切對話", plan: "改編規劃", script: "劇本", storyboard: "分鏡" };
  const TAB_KEY = "comic_tab";
  const base = `/api/books/${bookId}/comic`;
  const body = h("div");
  const tabs = h("div", { class: "tabs" });
  let tab = (ctx.query && ctx.query.tab) || rest[0] || FE.store.get(TAB_KEY, "project") || "project";
  if (!["project", "layouts", "chapter", "storyboard", "letters", "render", "pages"].includes(tab)) tab = "project";
  FE.store.set(TAB_KEY, tab);
  const PROJECT_KEY = `${TAB_KEY}_project_${bookId}`;   // 每本書分開記：A 書的專案 id 不該帶到 B 書
  let projectId = rest[1] || FE.store.get(PROJECT_KEY, "") || "";
  let chapter = Number(FE.store.get(`${TAB_KEY}_chapter`, 1)) || 1;
  let lastWarn = { chapter: 0, warnings: [] };   // 組版的 warnings 要撐過 show() 重畫
  let renderCandidates = "";   // 「候選張數」輸入框留空＝專案設定；值要撐過 show() 重畫
  let renderProfile = FE.store.get(`${TAB_KEY}_render_profile_${bookId}`, "") || "";   // 出圖 profile：空＝專案設定（照 t2c 的出圖分頁）
  let renderPreset = "";       // 出圖預設：空＝這一組 profile 的預設；換 profile 時清掉
  let renderPage = null;       // 出圖頁目前看的頁碼（null＝自動挑第一頁未選滿、"all"＝整章）
  let renderFilter = "all";    // 出圖頁篩選：all | unpicked | empty | stale | explore
  const promptOpen = new Set(FE.store.get(`${TAB_KEY}_prompt_open`, []));   // 展開「提示詞」的格（記在瀏覽器）
  let renderPageMore = 1;      // 全頁各多出幾張圖
  let boardPage = null;        // 分鏡頁目前看的頁碼（null＝第 1 頁、"all"＝整章）
  let projSubTab = FE.store.get("comic_proj_subtab", "overview") || "overview";   // 專案頁子分頁：overview | style | lettering
  let projComfyLoras = null;   // 專案頁按「抓 LoRA 清單」後快取的 ComfyUI LoRA 名單
  // 嵌字分頁的狀態：panels 是 letters 檔的內容（含沒改的 faces／sfx），拖曳就地改這一份。
  let lettersState = { chapter: 0, page: 1, panels: {}, plan: null, dirty: false };

  function busy(error) {
    if (error && error.code === "busy") {
      toast("ComfyUI 正在跑別的任務，等它結束再一次", "warn");
      return true;
    }
    return false;
  }
  function failIt(error) {
    if (!busy(error)) fail(error);
  }

  function drawTabs() {
    const items = [["project", "專案"], ["layouts", "分鏡版型"], ["chapter", "章節"], ["storyboard", "分鏡"], ["render", "出圖"], ["letters", "嵌字"], ["pages", "頁面與輸出"]];
    tabs.replaceChildren(...items.map(([key, label]) =>
      h("div", { class: tabClass(key === tab), onclick: () => {
        tab = key;
        FE.store.set(TAB_KEY, key);
        FE.go(`#/book/${encodeURIComponent(bookId)}/comic?tab=${key}`);
      } }, label)));
  }

  async function show() {
    closeComicTrackers();
    body.replaceChildren(h("div", { class: "muted" }, "載入中…"));
    try {
      const pane = tab === "project" ? projectPane()
        : tab === "layouts" ? layoutsPane()
        : tab === "chapter" ? chapterPane()
          : tab === "storyboard" ? storyboardPane()
            : tab === "render" ? renderPane()
              : tab === "pages" ? pagesPane() : lettersPane();
      body.replaceChildren(await pane);
    } catch (error) {
      body.replaceChildren(h("div", { class: "card bad" }, error.message));
    }
  }

  function useProject(id) {
    projectId = id;
    FE.store.set(PROJECT_KEY, id);
    lettersState = { chapter: 0, page: 1, panels: {}, plan: null, dirty: false };
  }

  function forgetProject() {
    projectId = "";
    FE.store.set(PROJECT_KEY, "");
  }

  function projectPicker(projects) {
    if (!projects.length) return h("div", { class: "card muted" }, "這本書還沒有漫畫專案；先在下面建一個。");
    return h("div", { class: "row wrap" }, projects.map((row) =>
      h("button", { class: row.project_id === projectId ? "sm" : "sm ghost", onclick: () => { useProject(row.project_id); show(); } },
        `${row.title || row.project_id}${row.broken ? "（壞掉）" : ""}`)));
  }

  /* ---------------------------------------------------------------- 專案 */
  async function projectPane() {
    const data = await api(base, { signal: ctx.signal });
    const projects = data.projects || [];
    const known = projects.map((row) => row.project_id);
    if (projectId && !known.includes(projectId)) forgetProject();   // 別的書記住的、或被刪掉的：清掉再走，不要留著害整頁掛掉
    if (!projectId && projects.length) useProject(projects[0].project_id);
    const wrap = h("div");
    if (!projects.length) {
      wrap.append(h("div", { class: "card" },
        h("h3", { style: "margin-top:0" }, "這本書還沒有漫畫專案"),
        h("div", { class: "small muted", style: "margin-bottom:10px" }, "按一次就會用本書書名建立預設漫畫專案（main），並自動帶入既有角色外型卡。"),
        h("button", { class: "primary", onclick: async () => {
          try {
            const r = await api(base, { body: {} });
            useProject(r.project_id);
            toast("已啟用漫畫專案（已同步角色卡）", "ok");
            show();
          } catch (error) { failIt(error); }
        } }, "一鍵啟用漫畫線")));
      wrap.append(h("details", { class: "card" },
        h("summary", { style: "cursor:pointer;font-weight:600" }, "進階：自訂專案 ID 與名稱"),
        h("div", { class: "row wrap", style: "margin-top:10px" },
          h("input", { placeholder: "作品名（留空用本書書名）", id: "comic_new_title" }),
          h("input", { placeholder: "project_id（留空自動編號）", id: "comic_new_id" }),
          h("button", { class: "primary", onclick: async () => {
            const id = document.getElementById("comic_new_id").value.trim();
            const title = document.getElementById("comic_new_title").value.trim();
            try {
              const r = await api(base, { body: { project_id: id, title } });
              useProject(r.project_id);
              toast("已建立專案", "ok");
              show();
            } catch (error) { failIt(error); }
          } }, "建立"))));
      return wrap;
    }

    // 精簡頂部列：專案切換＋摺疊新建專案（不再各自佔一張大卡片）
    wrap.append(h("div", { class: "card", style: "padding:12px 16px" },
      h("div", { class: "row wrap", style: "align-items:center;gap:8px" },
        h("strong", { class: "small" }, "專案"),
        projectPicker(projects)),
      h("details", { style: "margin-top:8px" },
        h("summary", { class: "small muted", style: "cursor:pointer" }, "＋ 新建其他漫畫專案（多版本／不同畫風）"),
        h("div", { class: "row wrap", style: "margin-top:8px" },
          h("input", { placeholder: "作品名（留空用本書書名）", id: "comic_new_title" }),
          h("input", { placeholder: "project_id（留空自動編號）", id: "comic_new_id" }),
          h("button", { class: "sm primary", onclick: async () => {
            const id = document.getElementById("comic_new_id").value.trim();
            const title = document.getElementById("comic_new_title").value.trim();
            try {
              const r = await api(base, { body: { project_id: id, title } });
              useProject(r.project_id);
              toast("已建立專案", "ok");
              show();
            } catch (error) { failIt(error); }
          } }, "建立")))));

    if (!projectId) return wrap;
    let info = null;
    try { info = await api(`${base}/${projectId}`, { signal: ctx.signal }); } catch (error) { info = null; }
    if (!info) {
      forgetProject();
      wrap.append(h("div", { class: "card muted" }, `找不到漫畫專案「${projectId}」；上面可以新建一個，或從清單重挑。`));
      return wrap;
    }

    const [bible, settings] = await Promise.all([
      api(`${base}/${projectId}/bible`, { signal: ctx.signal }).catch(() => null),
      api(`${base}/${projectId}/settings`, { signal: ctx.signal }),
    ]);

    const SUBTABS = [
      ["overview", "總覽與章節"],
      ["style", "畫風與 LoRA"],
      ["lettering", "嵌字與字型"],
    ];
    if (!SUBTABS.some(([k]) => k === projSubTab)) projSubTab = "overview";

    // 子分頁 1：總覽與章節（章節表限高固定表頭＋bible 預設收合）
    const rows = (info.chapters || []).map((row) => ({
      chapter: row.chapter || 0,
      source: row.source_chars ? `${row.source_chars} 字` : "沒有",
      plan: row.plan_pages || "沒有",
      script: row.script_pages || "沒有",
      storyboard: row.storyboard_pages || "沒有",
      pages: row.pages_out || 0,
      rendered: row.rendered || 0,
    }));
    const overviewPane = h("div", {},
      h("div", { class: "card" },
        h("div", { class: "row wrap", style: "align-items:baseline;gap:10px" },
          h("h3", { style: "margin:0" }, info.title || projectId),
          h("span", { class: "muted small" }, info.root || "")),
        h("div", { class: "small", style: "margin:6px 0 10px" }, bibleSummary(bible)),
        rows.length
          ? h("div", { class: "scroll-table", style: "max-height:360px" },
              h("table", {},
                h("thead", {}, h("tr", {}, ["章", "原著", "規劃", "劇本", "分鏡", "出圖", "頁面"].map((t) => h("th", {}, t)))),
                h("tbody", {}, rows.map((row) => h("tr", {}, h("td", {}, row.chapter), h("td", {}, row.source),
                  h("td", {}, row.plan), h("td", {}, row.script), h("td", {}, row.storyboard),
                  h("td", {}, row.rendered), h("td", {}, row.pages))))))
          : h("div", { class: "muted" }, "還沒有章節的檔案")),
      bibleCard(bible, { bookId, base, projectId, refresh: show }));

    // 子分頁 2：本專案專屬畫風與 LoRA
    const projState = {
      comfy_profile: (settings.project && settings.project.comfy_profile) || "",
      style_preset: (settings.project && settings.project.style_preset) || "mono",
      style: (settings.project && settings.project.style) || "",
      meta: ((settings.project && settings.project.meta) || []).join(", "),
      look: (settings.project && settings.project.look) || "",
      sfx_mode: (settings.project && settings.project.sfx_mode) || "overlay",
      lora_mode: settings.lora_mode || "append",
      loras: (settings.loras || []).map((x) => ({ name: x.name || "", strength: x.strength ?? 1.0, on: x.on !== false })),
      finish: Object.assign({
        mode: "off", preset: "", tone_style: "dots", tone_cell: 4.5, tone_angle: 45,
        black_cut: 0.18, white_cut: 0.86, ink_color: "#141414", paper_color: "#FFFFFF",
        colors: ["#141414", "#555555", "#B8B8B8", "#FFFFFF"], dither: 0.05, blend: 1.0,
      }, settings.finish || {}),
    };
    const finishPalettes = settings.finish_palettes || {};
    const stylePresets = settings.style_presets || {};
    const comfyProfiles = settings.comfy_profiles || [];
    const comfyKinds = settings.comfy_profile_kinds || {};
    const profLabel = (p) => `${p}（${(comfyKinds[p] || "anima") === "moss" ? "MOSS-Image" : "Anima"}）`;
    const defaultProfLabel = settings.comfy_default_profile ? `跟隨設定頁預設（${profLabel(settings.comfy_default_profile)}）` : "跟隨設定頁預設";
    const presetHint = h("div", { class: "small muted", style: "margin-top:4px" });
    const updatePresetHint = () => {
      const infoP = stylePresets[projState.style_preset];
      presetHint.textContent = infoP ? `預設風格：${infoP.style}` : "";
    };
    updatePresetHint();

    const loraListHost = h("div");
    const loraFetchStatus = h("span", { class: "small muted" });
    const drawProjLoras = () => {
      const known = projComfyLoras || [];
      const bad = known.length
        ? projState.loras.map((x) => (x.name || "").trim()).filter((x) => x && known.indexOf(x) < 0)
        : [];
      const warn = bad.length
        ? h("div", { class: "small", style: "color:var(--bad);margin-top:4px" },
            "⚠ 不在 ComfyUI 清單裡的 LoRA：" + bad.join("、"))
        : "";
      loraListHost.replaceChildren(
        h("datalist", { id: "comic-proj-lora-list" }, known.map((m) => h("option", { value: m }))),
        projState.loras.length
          ? h("table", {},
              h("thead", {}, h("tr", {}, ["啟用", "LoRA 檔名", "強度", ""].map((t) => h("th", {}, t)))),
              h("tbody", {}, projState.loras.map((item, idx) => h("tr", {},
                h("td", { style: "text-align:center" }, h("input", {
                  type: "checkbox", checked: item.on !== false,
                  onchange: (e) => { item.on = Boolean(e.target.checked); },
                })),
                h("td", {}, h("input", {
                  value: item.name || "", list: "comic-proj-lora-list", style: "width:min(320px,100%)",
                  placeholder: "從 ComfyUI 清單選 LoRA 檔名",
                  oninput: (e) => { item.name = e.target.value.trim(); },
                })),
                h("td", {}, h("input", {
                  type: "number", step: "0.05", value: item.strength ?? 1.0, style: "width:80px",
                  oninput: (e) => {
                    const n = Number(e.target.value.trim());
                    if (e.target.value.trim() !== "" && Number.isFinite(n)) item.strength = n;
                  },
                })),
                h("td", {}, h("button", { class: "sm ghost", onclick: () => {
                  projState.loras.splice(idx, 1);
                  drawProjLoras();
                } }, "刪除列"))))))
          : h("div", { class: "small muted" }, "這個專案目前沒有專屬 LoRA（直接使用 ComfyUI profile 的設定）。"),
        warn,
        h("div", { class: "row wrap", style: "margin-top:8px;gap:8px;align-items:center" },
          h("button", { class: "sm", onclick: () => {
            projState.loras.push({ name: "", strength: 1.0, on: true });
            drawProjLoras();
          } }, "新增 LoRA"),
          h("button", { class: "sm ghost", onclick: async () => {
            loraFetchStatus.textContent = "抓清單中…";
            try {
              const m = await api("/api/settings/comfyui/models", { method: "POST", body: {} });
              projComfyLoras = (m && m.lora) || [];
              loraFetchStatus.textContent = `✔ 抓到 ${projComfyLoras.length} 個 LoRA`;
              drawProjLoras();
            } catch (error) {
              loraFetchStatus.textContent = "✖ " + error.message;
            }
          } }, "抓 ComfyUI LoRA 清單"),
          loraFetchStatus));
    };
    drawProjLoras();

    // 組版後處理：限定色碼與程序化漫畫網點（色表預設讀自 config/comic_palettes.json）
    const finishHost = h("div");
    const swatchDots = (colors) => h("span", { style: "display:inline-flex;gap:2px;vertical-align:middle;margin-right:4px" },
      (colors || []).slice(0, 6).map((c) => h("span", {
        style: `display:inline-block;width:10px;height:10px;border-radius:50%;background:${c};border:1px solid rgba(128,128,128,.45)`,
      })));
    const drawFinish = () => {
      const f = projState.finish;
      const paletteKeys = Object.keys(finishPalettes);
      const presetBar = paletteKeys.length
        ? h("div", { style: "margin:8px 0" },
            h("div", { class: "small muted", style: "margin-bottom:4px" }, "快速套用主流漫畫／藝術色表預設（存於 config/comic_palettes.json，隨時可編輯增減）："),
            h("div", { class: "row wrap", style: "gap:6px" },
              ...paletteKeys.map((k) => {
                const p = finishPalettes[k];
                const active = f.preset === k && f.mode === p.mode;
                return h("button", {
                  class: active ? "sm primary" : "sm ghost",
                  title: p.description || p.name,
                  onclick: () => {
                    Object.assign(f, {
                      mode: p.mode,
                      preset: k,
                      tone_style: p.tone_style || f.tone_style,
                      tone_cell: p.tone_cell ?? f.tone_cell,
                      tone_angle: p.tone_angle ?? f.tone_angle,
                      black_cut: p.black_cut ?? f.black_cut,
                      white_cut: p.white_cut ?? f.white_cut,
                      ink_color: p.ink_color || f.ink_color,
                      paper_color: p.paper_color || f.paper_color,
                      colors: Array.isArray(p.colors) ? [...p.colors] : f.colors,
                      dither: p.dither ?? f.dither,
                      blend: p.blend ?? 1.0,
                    });
                    drawFinish();
                  },
                }, swatchDots(p.colors), p.name || k);
              })))
        : "";

      const numField = (label, key, min, max, step, width) => h("label", { class: "small row", style: "gap:4px;align-items:center" },
        label,
        h("input", {
          type: "number", min: String(min), max: String(max), step: String(step),
          value: String(f[key]), style: `width:${width || 72}px`,
          oninput: (e) => {
            const n = Number(e.target.value);
            if (e.target.value.trim() !== "" && Number.isFinite(n)) f[key] = n;
          },
        }));

      const colorField = (label, key) => {
        const hexInp = h("input", {
          value: f[key] || "#141414", style: "width:84px",
          oninput: (e) => {
            const v = e.target.value.trim();
            f[key] = v;
            if (/^#[0-9a-fA-F]{6}$/.test(v)) picker.value = v;
          },
        });
        const picker = h("input", {
          type: "color", value: /^#[0-9a-fA-F]{6}$/.test(f[key] || "") ? f[key] : "#141414",
          style: "width:28px;height:24px;padding:0;border:none;background:none;cursor:pointer",
          oninput: (e) => { f[key] = e.target.value.toUpperCase(); hexInp.value = f[key]; },
        });
        return h("label", { class: "small row", style: "gap:4px;align-items:center" }, label, picker, hexInp);
      };

      let detailControls = "";
      if (f.mode === "screentone") {
        detailControls = h("div", { class: "stack", style: "gap:8px;margin-top:8px" },
          h("div", { class: "row wrap", style: "gap:10px;align-items:center" },
            h("label", { class: "small" }, "網點樣式 ",
              h("select", { onchange: (e) => { f.tone_style = e.target.value; } },
                [["dots", "45° 圓點網點紙（日漫）"], ["hatch", "斜線排線陰影（鋼筆）"], ["crosshatch", "交叉排線陰影（劇畫）"], ["bayer", "Bayer 4×4 抖動"], ["flat", "純連續灰階"]]
                  .map(([v, label]) => h("option", { value: v, selected: f.tone_style === v }, label)))),
            numField("網點間距(px)", "tone_cell", 2, 16, 0.5, 68),
            numField("角度(°)", "tone_angle", 0, 90, 5, 64)),
          h("div", { class: "row wrap", style: "gap:10px;align-items:center" },
            numField("實黑門檻", "black_cut", 0, 0.6, 0.02, 68),
            numField("純白門檻", "white_cut", 0.4, 1.0, 0.02, 68),
            colorField("墨色", "ink_color"),
            colorField("紙色", "paper_color"),
            numField("混合強度", "blend", 0, 1, 0.05, 68)));
      } else if (f.mode === "palette") {
        const colorsText = Array.isArray(f.colors) ? f.colors.join(", ") : String(f.colors || "");
        const preview = h("div", { class: "row wrap", style: "gap:4px;margin-top:4px" });
        const paintPreview = (raw) => {
          const list = String(raw || "").split(/[\s,，;；\n]+/).map((s) => s.trim()).filter((s) => /^#?[0-9a-fA-F]{6}$/.test(s))
            .map((s) => (s.startsWith("#") ? s : "#" + s).toUpperCase());
          preview.replaceChildren(...list.map((c) => h("span", {
            title: c,
            style: `display:inline-block;width:24px;height:18px;border-radius:4px;background:${c};border:1px solid rgba(128,128,128,.45)`,
          })));
        };
        paintPreview(colorsText);
        detailControls = h("div", { class: "stack", style: "gap:8px;margin-top:8px" },
          h("div", {},
            h("div", { class: "small muted" }, "限定色碼清單（Hex，逗號或空白分隔，至少 2 色）"),
            h("input", {
              value: colorsText, style: "width:100%",
              placeholder: "#141414, #555555, #B8B8B8, #FFFFFF",
              oninput: (e) => {
                f.colors = e.target.value;
                paintPreview(e.target.value);
              },
            }),
            preview),
          h("div", { class: "row wrap", style: "gap:12px;align-items:center" },
            numField("網點抖動強度", "dither", 0, 0.2, 0.01, 72),
            numField("混合強度", "blend", 0, 1, 0.05, 72)));
      }

      finishHost.replaceChildren(
        h("div", { class: "row wrap", style: "gap:10px;align-items:center" },
          h("label", { class: "small" }, "後處理模式 ",
            h("select", { onchange: (e) => { f.mode = e.target.value; drawFinish(); } },
              [["off", "關閉（保留原圖色彩）"], ["screentone", "黑白／雙色程序化網點（Screentone）"], ["palette", "嚴格限定色碼表（Palette）"]]
                .map(([v, label]) => h("option", { value: v, selected: f.mode === v }, label))))),
        presetBar,
        detailControls);
    };
    drawFinish();

    const stylePane = h("div", {},
      h("div", { class: "card" },
        h("h3", { style: "margin-top:0" }, "本專案畫風與出圖 Profile（寫入 project.yaml）"),
        h("div", { class: "row wrap", style: "gap:12px;align-items:center;margin-bottom:8px" },
          h("label", { class: "small" }, "出圖 Profile ",
            h("select", { onchange: (e) => { projState.comfy_profile = e.target.value; } },
              [["", defaultProfLabel]].concat(comfyProfiles.map((p) => [p, profLabel(p)]))
                .map(([v, label]) => h("option", { value: v, selected: projState.comfy_profile === v }, label)))),
          h("label", { class: "small" }, "畫風預設集 ",
            h("select", { onchange: (e) => { projState.style_preset = e.target.value; updatePresetHint(); } },
              (Object.keys(stylePresets).length ? Object.keys(stylePresets) : ["mono", "color", "american"])
                .map((k) => h("option", { value: k, selected: projState.style_preset === k },
                  stylePresets[k] ? `${stylePresets[k].name}（${k}）` : k)))),
          h("label", { class: "small" }, "狀聲詞繪製 ",
            h("select", { onchange: (e) => { projState.sfx_mode = e.target.value; } },
              [["overlay", "嵌字程式疊上（可在嵌字頁移動縮放）"], ["moss", "交給生圖模型直接畫"]]
                .map(([v, label]) => h("option", { value: v, selected: projState.sfx_mode === v }, label))))),
        presetHint,
        h("details", { style: "margin-top:10px", open: (projState.style || projState.meta || projState.look) ? true : undefined },
          h("summary", { class: "small", style: "cursor:pointer" }, "進階：自訂畫風覆蓋（留空＝沿用上面的畫風預設集）"),
          h("div", { style: "margin-top:8px" },
            h("div", { class: "small muted" }, "生圖畫風英文描述（style）"),
            (() => {
              const ta = h("textarea", { rows: 2, style: "width:100%", placeholder: "留空＝沿用畫風預設集",
                oninput: (e) => { projState.style = e.target.value; } }, projState.style);
              if (window.attachTagComplete) window.attachTagComplete(ta);
              return ta;
            })(),
            h("div", { class: "small muted", style: "margin-top:6px" }, "畫風標籤（meta，逗號分隔）"),
            (() => {
              const inp = h("input", { value: projState.meta, style: "width:100%", placeholder: "例如：manga panel, full color, watercolor",
                oninput: (e) => { projState.meta = e.target.value; } });
              if (window.attachTagComplete) window.attachTagComplete(inp);
              return inp;
            })(),
            h("div", { class: "small muted", style: "margin-top:6px" }, "給劇本／分鏡 AI 看的畫風描述（look）"),
            h("input", { value: projState.look, style: "width:100%", placeholder: "留空＝沿用畫風預設集",
              oninput: (e) => { projState.look = e.target.value; } })))),
      h("div", { class: "card" },
        h("h3", { style: "margin-top:0" }, "本專案專屬 LoRA（寫入 settings.json）"),
        h("div", { class: "row wrap", style: "gap:10px;align-items:center;margin-bottom:8px" },
          h("label", { class: "small" }, "與全域 Profile LoRA 的關係 ",
            h("select", { onchange: (e) => { projState.lora_mode = e.target.value; } },
              [["append", "疊加在全域 Profile LoRA 後面（預設）"], ["replace", "取代全域 Profile LoRA（只用本專案這份）"]]
                .map(([v, label]) => h("option", { value: v, selected: projState.lora_mode === v }, label))))),
        loraListHost),
      h("div", { class: "card" },
        h("h3", { style: "margin-top:0" }, "組版色表與網點後處理（寫入 settings.json，不破壞原圖）"),
        h("div", { class: "small muted", style: "margin-bottom:8px" }, "在組版把單格縮放到最終尺寸後、疊對話框之前套用——網點 1:1 銳利不起摩爾紋，且調參數只需按「組版」，不用重跑 ComfyUI。"),
        finishHost,
        h("div", { class: "row wrap", style: "margin-top:12px;gap:10px;align-items:center" },
          h("button", { class: "primary", onclick: async () => {
            try {
              await api(`${base}/${projectId}/settings`, {
                method: "PUT",
                body: {
                  project: {
                    comfy_profile: projState.comfy_profile,
                    style_preset: projState.style_preset,
                    style: projState.style,
                    meta: projState.meta,
                    look: projState.look,
                    sfx_mode: projState.sfx_mode,
                  },
                  loras: projState.loras,
                  lora_mode: projState.lora_mode,
                  finish: projState.finish,
                },
              });
              toast("本專案畫風、LoRA 與組版色表已存", "ok");
              await show();
            } catch (error) { failIt(error); }
          } }, "儲存畫風、LoRA 與色表"),
          h("span", { class: "small muted" }, "改畫風／LoRA 需重出圖；改色表／網點只要到「頁面與輸出」按「組版」即 1 秒生效。"))));

    // 子分頁 3：嵌字與字型
    const lettering = settings.lettering || {};
    const fontRow = (key, label) => h("div", { class: "row wrap", style: "margin-bottom:6px" },
      h("span", { class: "small", style: "width:72px" }, label),
      h("input", { id: `comic_font_${key}`, value: lettering[key] || "", style: "flex:1;min-width:260px",
        placeholder: "留空＝自動找（Noto CJK／思源／正黑體）" }));
    const letteringPane = h("div", {},
      h("div", { class: "card" }, h("h3", { style: "margin-top:0" }, "漫畫設定（嵌字）"),
        h("div", { class: "small muted", style: "margin-bottom:4px" }, "字型填完整路徑（TTC 可用「檔名#索引」）；字型檔不進 git，只記路徑。可變字型（例如 NotoSansTC-VF.ttf）的字重由程式依角色套上。"),
        h("div", { class: "small", style: "margin-bottom:10px" }, "可隨成品發佈：Noto Sans TC、Noto Serif TC（SIL OFL 1.1）。不可發佈：微軟正黑體 msjh／msjhbd、細明體 mingliu（Windows 內建，只供自己看）。"),
        fontRow("dialogue_font", "對白"), fontRow("shout_font", "喊叫"),
        fontRow("narration_font", "旁白"), fontRow("sfx_font", "狀聲詞"),
        h("div", { class: "row wrap", style: "margin-top:10px" },
          h("label", {}, h("input", { type: "checkbox", id: "comic_vertical", checked: lettering.vertical !== false }), " 直排"),
          h("span", { class: "small" }, "對白字級"),
          h("input", { type: "number", id: "comic_dialogue_pt", min: 4, max: 48, step: 0.5, value: lettering.dialogue_pt || 9, style: "width:80px" }),
          h("span", { class: "small" }, "旁白字級"),
          h("input", { type: "number", id: "comic_narration_pt", min: 4, max: 48, step: 0.5, value: lettering.narration_pt || 8.5, style: "width:80px" }),
          h("button", { class: "primary", onclick: () => saveSettings() }, "儲存字型設定")),
        (settings.problems || []).length
          ? h("div", { class: "small", style: "margin-top:8px" }, settings.problems.map((text) => h("div", {}, text))) : ""));

    const subPanes = { overview: overviewPane, style: stylePane, lettering: letteringPane };
    const subBtns = {};
    const selectSub = (key) => {
      projSubTab = key;
      FE.store.set("comic_proj_subtab", key);
      for (const [k] of SUBTABS) {
        subPanes[k].hidden = k !== key;
        subBtns[k].className = tabClass(k === key);
      }
    };
    const subBar = h("div", { class: "tabs", style: "margin-bottom:10px" }, SUBTABS.map(([k, label]) => {
      const btn = h("div", { class: tabClass(k === projSubTab), onclick: () => selectSub(k) }, label);
      subBtns[k] = btn;
      return btn;
    }));
    selectSub(projSubTab);
    wrap.append(subBar, overviewPane, stylePane, letteringPane);
    return wrap;
  }

  /* ---------------------------------------------------------------- 章節 */
  function storyboardDoc(payload) {
    // /storyboard 回 {storyboard: {path, storyboard: {...}}}（沒有分鏡時內層是 null）。
    const inner = payload && payload.storyboard;
    return (inner && inner.storyboard) || inner || {};
  }

  let chapterArtifactTab = FE.store.get("comic_chapter_artifact_tab", "plan");

  function renderIssuesBox(issues) {
    if (!issues || !issues.length) return "";
    const errs = issues.filter((i) => i.level === "error").length;
    const warns = issues.length - errs;
    const title = errs ? `檢查：${errs} 則錯誤${warns ? `、${warns} 則提醒` : ""}` : `檢查：${warns} 則提醒`;
    return h("details", { style: "margin:8px 0" },
      h("summary", { class: "small", style: "cursor:pointer" }, title),
      h("ul", { class: "small", style: "margin:6px 0 0 18px;padding:0" },
        issues.map((item) => h("li", {}, `${item.level === "error" ? "[錯誤] " : "[提醒] "}${item.where ? `${item.where}：` : ""}${item.message || ""}`))));
  }

  function renderScenesView(annotate) {
    if (!annotate || !annotate.exists || !annotate.scenes) {
      return h("div", { class: "muted small" }, "尚未產生切對話（scenes）。可先按「單跑」或「跑四個文字階段」。");
    }
    const scenes = (annotate.scenes && annotate.scenes.scenes) || [];
    const cards = scenes.map((sc, idx) => {
      const lines = sc.lines || [];
      const cast = (sc.cast || []).map((c) => c.id || c.name || "").filter(Boolean).join("、");
      return h("div", { class: "card", style: "margin:8px 0 0;padding:10px 12px" },
        h("div", { class: "row wrap", style: "gap:8px;align-items:baseline" },
          h("strong", {}, `第 ${idx + 1} 場${sc.title ? `　${sc.title}` : ""}`),
          sc.location ? h("span", { class: "chip" }, sc.location) : "",
          cast ? h("span", { class: "small muted" }, `角色：${cast}`) : "",
          h("span", { class: "small muted" }, `共 ${lines.length} 句`)),
        sc.setting_en ? h("div", { class: "small muted", style: "margin-top:4px" }, sc.setting_en) : "",
        lines.length ? h("ul", { class: "small", style: "margin:6px 0 0 18px;padding:0" },
          lines.map((ln) => {
            if (ln.type === "narration") return h("li", {}, `【旁白】${ln.text || ""}`);
            if (ln.type === "dialogue") {
              const kind = ln.kind && ln.kind !== "normal" ? `（${ln.kind}）` : "";
              return h("li", {}, `【${ln.speaker || "?"}${kind}】${ln.text || ""}`);
            }
            return h("li", { class: "muted" }, `[演出 ${ln.shot || ""}${ln.angle ? "/" + ln.angle : ""}] ${ln.note || ""}`);
          })) : "");
    });
    return h("div", {},
      h("div", { class: "small muted" }, `${annotate.path}（共 ${scenes.length} 場）`),
      cards,
      h("details", { style: "margin-top:10px" },
        h("summary", { class: "small muted", style: "cursor:pointer" }, "查看原始 JSON"),
        h("pre", { class: "small", style: "white-space:pre-wrap;max-height:360px;overflow:auto;margin-top:6px" },
          JSON.stringify(annotate.scenes, null, 2))));
  }

  function renderPlanView(planRes) {
    if (!planRes || !planRes.exists || !planRes.plan) {
      return h("div", { class: "muted small" }, "尚未產生改編規劃（plan）。可先按「單跑」或「從這往下重跑」。");
    }
    const plan = planRes.plan;
    const pages = plan.pages || [];
    return h("div", {},
      h("div", { class: "small muted" }, `${planRes.path}（共 ${pages.length} 頁）`),
      plan.title ? h("div", { style: "margin-top:6px;font-weight:600" }, plan.title) : "",
      plan.summary ? h("div", { class: "small", style: "margin-top:4px" }, plan.summary) : "",
      renderIssuesBox(planRes.issues),
      pages.map((pg) => h("div", { class: "card", style: "margin:8px 0 0;padding:10px 12px" },
        h("div", { class: "row wrap", style: "gap:8px;align-items:baseline" },
          h("strong", {}, `第 ${pg.page} 頁`),
          pg.template ? h("span", { class: "chip chip-info" }, `模板 ${pg.template}`) : "",
          pg.purpose ? h("span", { class: "small" }, pg.purpose) : ""),
        pg.hook ? h("div", { class: "small muted", style: "margin-top:4px" }, `翻頁點：${pg.hook}`) : "",
        (pg.panels || []).length ? h("ol", { class: "small", style: "margin:6px 0 0 20px;padding:0" },
          pg.panels.map((p) => {
            const chars = (p.characters || []).length ? `〔${p.characters.join("、")}〕` : "";
            return h("li", {}, `${chars}${p.beat || ""}`);
          })) : "")),
      h("details", { style: "margin-top:10px" },
        h("summary", { class: "small muted", style: "cursor:pointer" }, "查看原始 JSON"),
        h("pre", { class: "small", style: "white-space:pre-wrap;max-height:360px;overflow:auto;margin-top:6px" },
          JSON.stringify(plan, null, 2))));
  }

  async function chapterPane() {
    if (!projectId) return h("div", { class: "card muted" }, "先在「專案」分頁選一個專案。");
    const wrap = h("div");
    const picker = h("div", { class: "row wrap" },
      h("label", {}, "章號 "),
      h("input", { type: "number", min: 1, value: chapter, style: "width:80px", onchange: (event) => {
        chapter = Number(event.target.value) || 1;
        FE.store.set(`${TAB_KEY}_chapter`, chapter);
        show();
      } }));

    const art = await api(`${base}/${projectId}/chapter/${chapter}/artifacts`, { signal: ctx.signal });
    const stageReady = {
      annotate: Boolean(art.annotate && art.annotate.exists),
      plan: Boolean(art.plan && art.plan.exists),
      script: Boolean(art.script && art.script.exists),
      storyboard: Boolean(art.storyboard && art.storyboard.exists),
    };
    const stageSummary = {
      annotate: stageReady.annotate ? `${((art.annotate.scenes && art.annotate.scenes.scenes) || []).length} 場` : "尚未產生",
      plan: stageReady.plan ? `${((art.plan.plan && art.plan.plan.pages) || []).length} 頁` : "尚未產生",
      script: stageReady.script ? `${(art.script.pages || []).length} 頁` : "尚未產生",
      storyboard: stageReady.storyboard ? `${art.storyboard.pages || 0} 頁・${art.storyboard.panels || 0} 格` : "尚未產生",
    };

    const stageRows = h("div", { class: "row wrap", style: "gap:8px;margin-top:10px" }, STAGES.map((stage, idx) => {
      const done = stageReady[stage];
      const tail = STAGES.slice(idx);
      return h("div", { class: "card", style: "margin:0;padding:8px 10px;flex:1 1 200px" },
        h("div", { class: "row", style: "justify-content:space-between;align-items:center;gap:6px" },
          h("strong", { class: "small" }, `${idx + 1}. ${STAGE_LABEL[stage]}`),
          h("span", { class: done ? "chip chip-ok" : "chip" }, stageSummary[stage])),
        h("div", { class: "row wrap", style: "gap:6px;margin-top:6px" },
          h("button", {
            class: "sm ghost",
            title: `只重跑「${STAGE_LABEL[stage]}」（覆蓋此階段）`,
            onclick: () => runJob([stage], true),
          }, "單跑"),
          idx < STAGES.length - 1 ? h("button", {
            class: "sm",
            title: `覆蓋並從「${STAGE_LABEL[stage]}」一路重跑到「分鏡」（${tail.map((s) => STAGE_LABEL[s]).join(" → ")}）`,
            onclick: () => runJob(tail, true),
          }, "從這往下重跑") : ""));
    }));

    wrap.append(h("div", { class: "card" }, h("h3", {}, "章節"), picker,
      h("div", { class: "row wrap", style: "margin-top:8px" },
        h("button", { onclick: async () => {
          try {
            const out = await api(`${base}/${projectId}/chapter/${chapter}/source`, { body: { from_book: true } });
            toast(`已寫入 ${out.paragraphs} 段`, "ok");
            show();
          } catch (error) { failIt(error); }
        } }, "從這本書的章節寫入原著"),
        h("button", { class: "sm", onclick: () => runJob(STAGES) }, "跑四個文字階段"),
        h("button", { class: "sm ghost", title: "覆蓋已存在的切對話／規劃／劇本／分鏡",
          onclick: () => runJob(STAGES, true) }, "重跑四個文字階段（覆蓋）")),
      stageRows));

    const ART_TABS = [
      ["source", `原著${art.source && art.source.exists ? " ✓" : ""}`],
      ["annotate", `切對話${stageReady.annotate ? " ✓" : ""}`],
      ["plan", `改編規劃${stageReady.plan ? " ✓" : ""}`],
      ["script", `劇本${stageReady.script ? " ✓" : ""}`],
      ["storyboard", `分鏡摘要${stageReady.storyboard ? " ✓" : ""}`],
    ];
    if (!ART_TABS.some(([k]) => k === chapterArtifactTab)) chapterArtifactTab = "plan";

    const artPanes = {
      source: h("div", {},
        art.source && art.source.exists
          ? h("div", {},
              h("div", { class: "small muted" }, `${art.source.path}（${(art.source.text || "").length} 字）`),
              h("pre", { class: "small", style: "white-space:pre-wrap;max-height:480px;overflow:auto;margin-top:8px" }, art.source.text || ""))
          : h("div", { class: "muted small" }, "尚未寫入原著；先按上方「從這本書的章節寫入原著」。")),
      annotate: renderScenesView(art.annotate),
      plan: renderPlanView(art.plan),
      script: h("div", {},
        art.script && art.script.exists
          ? h("div", {},
              h("div", { class: "small muted" }, `${art.script.path}（共 ${(art.script.pages || []).length} 頁）`),
              renderIssuesBox(art.script.issues),
              h("pre", { class: "small", style: "white-space:pre-wrap;max-height:520px;overflow:auto;margin-top:8px" }, art.script.text || ""))
          : h("div", { class: "muted small" }, "尚未產生劇本（script）。")),
      storyboard: h("div", {},
        stageReady.storyboard
          ? h("div", {},
              h("div", { class: "row wrap", style: "align-items:center;gap:10px" },
                h("span", {}, `這一章已有分鏡：${art.storyboard.pages} 頁、${art.storyboard.panels} 格。`),
                h("button", { class: "sm", onclick: () => {
                  tab = "storyboard";
                  FE.store.set(TAB_KEY, tab);
                  show();
                } }, "前往「分鏡」分頁檢視")),
              renderIssuesBox(art.storyboard.issues))
          : h("div", { class: "muted small" }, "這一章還沒有分鏡；可按「跑四個文字階段」或從任一階段往下重跑。")),
    };

    const artBtns = {};
    const selectArt = (key) => {
      chapterArtifactTab = key;
      FE.store.set("comic_chapter_artifact_tab", key);
      for (const [k] of ART_TABS) {
        artPanes[k].hidden = k !== key;
        artBtns[k].className = tabClass(k === key);
      }
    };
    const artBar = h("div", { class: "tabs", style: "margin-bottom:10px" }, ART_TABS.map(([k, label]) => {
      const btn = h("div", { class: tabClass(k === chapterArtifactTab), onclick: () => selectArt(k) }, label);
      artBtns[k] = btn;
      return btn;
    }));
    selectArt(chapterArtifactTab);

    wrap.append(h("div", { class: "card" },
      h("h3", {}, "中間產物檢視"),
      artBar,
      artPanes.source, artPanes.annotate, artPanes.plan, artPanes.script, artPanes.storyboard));
    return wrap;
  }

  /* ---------------------------------------------------------------- 分鏡（互動改版型與編輯，對齊 T2C） */
  const SHOT_LABEL = {
    extreme_close: "大特寫", close: "特寫", medium: "中景",
    full: "全身", wide: "遠景", extreme_wide: "大遠景",
  };
  const ANGLE_LABEL = {
    eye: "平視", low: "仰角", high: "俯角", bird: "鳥瞰", dutch: "斜角",
  };

  function svgEl(tag, attrs, children) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "onclick") el.addEventListener("click", v);
      else if (v != null) el.setAttribute(k, String(v));
    }
    for (const ch of (children || [])) {
      if (ch == null) continue;
      el.appendChild(typeof ch === "string" ? document.createTextNode(ch) : ch);
    }
    return el;
  }

  async function storyboardPane() {
    if (!projectId) return h("div", { class: "card muted" }, "先在「專案」分頁選一個專案。");
    const image = (path, kind) => `${base}/${projectId}/chapter/${chapter}/image?kind=${kind}&path=${encodeURIComponent(path)}`;
    const payload = await api(`${base}/${projectId}/chapter/${chapter}/storyboard`, { signal: ctx.signal });
    const rawBoard = storyboardDoc(payload);
    if (!(rawBoard.pages || []).length) {
      return h("div", { class: "card muted" }, "這一章還沒有分鏡；先到「章節」分頁跑「切對話 → 改編規劃 → 劇本 → 分鏡」。");
    }

    const templates = payload.templates || {};
    const customKeys = new Set(payload.custom_templates || []);   // 「分鏡版型」分頁存的自訂模板，下拉標「專案」
    const pageMeta = payload.page || { width_mm: 182, height_mm: 257 };
    const charMap = Object.fromEntries((payload.characters || []).map((c) => [c.id, c.name || c.id]));
    const locList = payload.locations || [];
    const locMap = Object.fromEntries(locList.map((l) => [l.id, l.name || l.id]));
    const charName = (id) => charMap[id] || id;
    const locName = (id) => locMap[id] || id;

    const board = JSON.parse(JSON.stringify(rawBoard));
    let issues = (payload.storyboard && payload.storyboard.issues) || [];
    let dirty = false;
    let sel = null;   // { pi, ki }

    const rows = {};
    try {
      const panelPayload = await api(`${base}/${projectId}/chapter/${chapter}/panels`, { signal: ctx.signal });
      for (const row of panelPayload.panels || []) rows[row.id] = row;
    } catch (_) { /* 選圖狀態讀不到不擋分鏡編輯 */ }
    const pickedOf = (panel) => {
      const r = rows[panel.id];
      const raw = r && r.pick;
      return typeof raw === "string" ? raw : (raw && (raw.image || raw.file)) || "";
    };

    const statusEl = h("span", { class: "small muted" });
    const issuesHost = h("div");
    const navHost = h("div", { class: "stack", style: "gap:6px;margin-bottom:10px" });   // 第一列：上一頁／下一頁；第二列：頁碼選單
    const pagesHost = h("div");
    const editorHost = h("div");
    const jsonPre = h("pre", { class: "log", style: "max-height:360px" });

    const markDirty = (redrawEditor) => {
      dirty = true;
      statusEl.textContent = "尚未存檔";
      statusEl.style.color = "var(--warn, #b45309)";
      drawBoard();
      if (redrawEditor) drawEditor();
    };

    const saveBoard = async () => {
      try {
        const res = await api(`${base}/${projectId}/chapter/${chapter}/storyboard`, {
          method: "PUT",
          body: { storyboard: board },
        });
        dirty = false;
        issues = res.issues || [];
        statusEl.textContent = "已存檔";
        statusEl.style.color = "var(--ok, #15803d)";
        toast("分鏡已存檔", "ok");
        drawIssues();
        drawBoard();
      } catch (error) { failIt(error); }
    };

    const discardBoard = async () => {
      if (dirty && !(await FE.confirm("放棄目前未存檔的分鏡修改？", { ok: "放棄修改", danger: true }))) return;
      show();
    };

    const drawIssues = () => {
      issuesHost.replaceChildren(renderIssuesBox(issues));
    };

    function miniPage(page, pi, tpl) {
      const W = 96;
      const H = Math.round(W * (pageMeta.height_mm || 257) / (pageMeta.width_mm || 182));
      const dark = page.bg === "black";
      const shapes = tpl.shapes || [];
      const bgRect = svgEl("rect", {
        x: 0, y: 0, width: W, height: H, rx: 3,
        fill: dark ? "#1a1a1a" : "var(--bg, #f5f2ea)",
        stroke: "var(--border, #c8c2b4)", "stroke-width": 1,
      });
      const cells = (tpl.panels || []).map((b, i) => {
        const ki = (page.panels || []).findIndex((p) => p.slot === i + 1);
        const isSel = sel && sel.pi === pi && sel.ki === ki;
        const poly = shapes[i];
        const fill = isSel
          ? "color-mix(in srgb, var(--accent, #8b3a2b) 24%, var(--surface, #fff))"
          : (dark ? "#2d2d2d" : "#ebe5d8");
        const stroke = isSel ? "var(--accent, #8b3a2b)" : (dark ? "#e5e5e5" : "#8c8577");
        const sw = isSel ? 1.8 : 1;
        let shapeNode;
        let cx = (b[0] + b[2]) / 2 * W;
        let cy = (b[1] + b[3]) / 2 * H;
        if (Array.isArray(poly) && poly.length >= 3) {
          const pts = poly.map(([x, y]) => `${(x * W).toFixed(1)},${(y * H).toFixed(1)}`).join(" ");
          shapeNode = svgEl("polygon", { points: pts, fill, stroke, "stroke-width": sw });
          cx = poly.reduce((s, [x]) => s + x, 0) / poly.length * W;
          cy = poly.reduce((s, [, y]) => s + y, 0) / poly.length * H;
        } else {
          shapeNode = svgEl("rect", {
            x: (b[0] * W + 1.5).toFixed(1),
            y: (b[1] * H + 1.5).toFixed(1),
            width: Math.max(2, (b[2] - b[0]) * W - 3).toFixed(1),
            height: Math.max(2, (b[3] - b[1]) * H - 3).toFixed(1),
            fill, stroke, "stroke-width": sw,
          });
        }
        const label = svgEl("text", {
          x: cx.toFixed(1), y: (cy + 3.5).toFixed(1),
          "text-anchor": "middle", "font-size": "10",
          fill: isSel ? "var(--accent, #8b3a2b)" : (dark ? "#f5f5f5" : "#4a463d"),
          "font-weight": isSel ? "700" : "500",
        }, [String(i + 1)]);
        return svgEl("g", {
          style: "cursor:pointer",
          onclick: () => { if (ki >= 0) { sel = { pi, ki }; drawBoard(); drawEditor(); } },
        }, [shapeNode, label]);
      });
      return svgEl("svg", {
        width: W, height: H, viewBox: `0 0 ${W} ${H}`,
        style: "flex:0 0 auto;display:block",
        "aria-label": "格子配置（右翻）",
      }, [bgRect, ...cells]);
    }

    function changeTemplate(pi, key) {
      const page = board.pages[pi];
      const tpl = templates[key];
      if (!tpl) return;
      const count = (tpl.panels || []).length;
      if (page.panels.length > count && !window.confirm(`模板「${key}」只有 ${count} 格，第 ${count + 1} 格以後會被刪掉。確定嗎？`)) {
        drawBoard();
        return;
      }
      page.template = key;
      page.panels = page.panels.slice(0, count);
      for (let s = page.panels.length + 1; s <= count; s += 1) {
        page.panels.push({
          slot: s,
          id: `p${String(page.page).padStart(3, "0")}_k${s}`,
          shot: "medium",
          angle: "eye",
          scene: "",
          characters: [],
          bubbles: [],
        });
      }
      if (sel && sel.pi === pi && sel.ki >= count) sel = null;
      markDirty(true);
    }

    function addPage() {
      const no = board.pages.length ? Math.max(...board.pages.map((p) => p.page)) + 1 : 1;
      board.pages.push({
        page: no,
        template: templates["1"] ? "1" : (Object.keys(templates)[0] || "1"),
        panels: [{
          slot: 1,
          id: `p${String(no).padStart(3, "0")}_k1`,
          shot: "medium",
          angle: "eye",
          scene: "",
          characters: [],
          bubbles: [],
        }],
      });
      boardPage = no;
      sel = { pi: board.pages.length - 1, ki: 0 };
      markDirty(true);
    }

    function removeLastPage() {
      if (board.pages.length <= 1) return;
      const last = board.pages[board.pages.length - 1];
      if (!window.confirm(`刪除第 ${last.page} 頁？（按「存檔」後才會寫入檔案）`)) return;
      board.pages.pop();
      if (boardPage === last.page) boardPage = board.pages[board.pages.length - 1].page;
      sel = null;
      markDirty(true);
    }

    function drawEditor() {
      if (!sel || !board.pages[sel.pi] || !board.pages[sel.pi].panels[sel.ki]) {
        editorHost.replaceChildren(h("div", { class: "card muted small" }, "點選上方表格中的任一格，即可展開編輯鏡頭、畫面描述、無框出血與台詞。"));
        return;
      }
      const page = board.pages[sel.pi];
      const panel = page.panels[sel.ki];
      const pick = pickedOf(panel);
      const bubbles = panel.bubbles || [];
      const bubbleList = h("div", { class: "stack", style: "gap:6px;margin-top:6px" },
        bubbles.length ? bubbles.map((b, bi) => h("div", { class: "row wrap", style: "gap:6px;align-items:center" },
          h("span", { class: "chip" }, `${LETTER_KIND_LABEL[b.kind || "speech"] || b.kind || "對白"}${b.speaker ? `・${charName(b.speaker)}` : ""}`),
          h("input", {
            type: "text", value: b.text || "", style: "flex:1 1 260px",
            oninput: (e) => { b.text = e.target.value; markDirty(false); },
          }),
          h("button", {
            class: "sm ghost", title: "刪除這句台詞",
            onclick: () => { bubbles.splice(bi, 1); markDirty(true); },
          }, "✕")))
          : h("div", { class: "small muted" }, "這一格目前沒有台詞。"));

      editorHost.replaceChildren(h("div", { class: "card" },
        h("div", { class: "row wrap", style: "justify-content:space-between;align-items:center;margin-bottom:8px" },
          h("strong", {}, `編輯：第 ${page.page} 頁 第 ${panel.slot} 格（${panel.id || ""}）`),
          h("button", { class: "sm ghost", onclick: () => { sel = null; drawBoard(); drawEditor(); } }, "收合編輯")),
        pick ? h("img", {
          src: image(pick, "render"), title: pick,
          style: "max-height:180px;object-fit:contain;border-radius:6px;margin-bottom:8px;background:var(--bg)",
        }) : "",
        h("div", { class: "row wrap", style: "gap:10px;align-items:center;margin-bottom:8px" },
          h("label", { class: "small" }, "鏡頭 ",
            h("select", { onchange: (e) => { panel.shot = e.target.value; markDirty(false); } },
              Object.entries(SHOT_LABEL).map(([v, label]) => h("option", { value: v, selected: (panel.shot || "medium") === v }, label)))),
          h("label", { class: "small" }, "視角 ",
            h("select", { onchange: (e) => { panel.angle = e.target.value; markDirty(false); } },
              Object.entries(ANGLE_LABEL).map(([v, label]) => h("option", { value: v, selected: (panel.angle || "eye") === v }, label)))),
          h("label", { class: "small" }, "地點 ",
            h("select", { onchange: (e) => { if (e.target.value) panel.location = e.target.value; else delete panel.location; markDirty(false); } },
              h("option", { value: "", selected: !panel.location }, "（無）"),
              ...locList.map((loc) => h("option", { value: loc.id, selected: panel.location === loc.id }, loc.name || loc.id)))),
          h("label", { class: "small", title: "不畫格框、直接貼齊頁邊出血（常用於關鍵大格或回憶）" },
            h("input", {
              type: "checkbox", checked: panel.border === false,
              onchange: (e) => { if (e.target.checked) panel.border = false; else delete panel.border; markDirty(false); },
            }), " 無框出血")),
        h("div", { style: "margin-bottom:8px" },
          h("div", { class: "small muted", style: "margin-bottom:4px" }, "畫面描述（英文，送給生圖模型）"),
          h("textarea", {
            rows: 3, style: "width:100%",
            oninput: (e) => { panel.scene = e.target.value; markDirty(false); },
          }, panel.scene || "")),
        h("div", {},
          h("div", { class: "small muted" }, "台詞（改完請按「存檔」）"),
          bubbleList),
        h("details", { style: "margin-top:8px" },
          h("summary", { class: "small muted", style: "cursor:pointer" }, "看這一格 JSON"),
          h("pre", { class: "log", style: "max-height:220px" }, JSON.stringify(panel, null, 2)))));
    }

    function drawBoard() {
      const pages = board.pages || [];
      const pageNums = pages.map((p) => p.page);
      if (boardPage !== "all" && !pageNums.includes(boardPage)) {
        boardPage = pageNums.length ? pageNums[0] : "all";
      }
      const totalPanels = pages.reduce((sum, p) => sum + (p.panels || []).length, 0);
      const idx = boardPage === "all" ? -1 : pageNums.indexOf(boardPage);

      navHost.replaceChildren(
        h("div", { class: "row", style: "gap:8px" },
          h("button", {
            class: "sm", disabled: boardPage === "all" || idx <= 0,
            onclick: () => { boardPage = pageNums[idx - 1]; sel = null; drawBoard(); drawEditor(); },
          }, "← 上一頁"),
          h("button", {
            class: "sm", disabled: boardPage === "all" || idx < 0 || idx >= pageNums.length - 1,
            onclick: () => { boardPage = pageNums[idx + 1]; sel = null; drawBoard(); drawEditor(); },
          }, "下一頁 →")),
        h("select", {
          "aria-label": "分鏡頁碼",
          onchange: (e) => {
            boardPage = e.target.value === "all" ? "all" : Number(e.target.value);
            sel = null;
            drawBoard();
            drawEditor();
          },
        },
          h("option", { value: "all", selected: boardPage === "all" }, `全部頁（共 ${pages.length} 頁・${totalPanels} 格）`),
          ...pages.map((pg) => h("option", { value: String(pg.page), selected: boardPage === pg.page },
            `第 ${pg.page} 頁（${pg.template || "?"} · ${(pg.panels || []).length} 格）`)))
      );

      const shownEntries = boardPage === "all"
        ? pages.map((page, pi) => ({ page, pi }))
        : pages.map((page, pi) => ({ page, pi })).filter(({ page }) => page.page === boardPage);

      pagesHost.replaceChildren(
        ...shownEntries.map(({ page, pi }) => {
          const tpl = templates[page.template];
          const panels = page.panels || [];
          const tplSelect = h("select", {
            "aria-label": `第 ${page.page} 頁模板`,
            style: "flex:1 1 280px;max-width:520px",
            onchange: (e) => changeTemplate(pi, e.target.value),
          }, Object.entries(templates).map(([k, t]) => h("option", { value: k, selected: k === page.template },
            `${k}：${t.name || k}（${(t.panels || []).length} 格${customKeys.has(k) ? "・專案" : ""}）`)));

          return h("div", { class: "card", style: "margin-top:0" },
            h("div", { class: "row wrap", style: "gap:10px;align-items:center;margin-bottom:8px" },
              h("strong", {}, `第 ${page.page} 頁`),
              tplSelect,
              h("label", { class: "small", title: "日漫回憶篇常用：整頁改黑底白框" },
                h("input", {
                  type: "checkbox", checked: page.bg === "black",
                  onchange: (e) => { if (e.target.checked) page.bg = "black"; else delete page.bg; markDirty(false); },
                }), " 回憶黑底"),
              h("span", { class: "grow" }),
              pi === pages.length - 1 && pages.length > 1
                ? h("button", { class: "sm ghost", onclick: () => removeLastPage() }, "刪除這一頁") : ""),
            h("div", { style: "display:flex;gap:14px;align-items:flex-start;flex-wrap:wrap" },
              tpl ? miniPage(page, pi, tpl) : "",
              h("div", { style: "flex:1 1 520px;overflow-x:auto" },
                h("table", { class: "table", style: "width:100%" },
                  h("thead", {}, h("tr", {}, ["格", "鏡頭", "地點", "畫面", "角色", "台詞"].map((t) => h("th", {}, t)))),
                  h("tbody", {}, panels.map((panel, ki) => {
                    const isSel = sel && sel.pi === pi && sel.ki === ki;
                    const shotText = `${SHOT_LABEL[panel.shot || "medium"] || panel.shot || ""}${panel.angle && panel.angle !== "eye" ? "・" + (ANGLE_LABEL[panel.angle] || panel.angle) : ""}`;
                    const sceneText = panel.scene || "（缺畫面）";
                    const shortScene = sceneText.length > 180 ? sceneText.slice(0, 180) + "…" : sceneText;
                    const chars = (panel.characters || []).map((c) => charName(c.id)).join("、");
                    const lines = (panel.bubbles || []).map((b) => h("div", {},
                      h("span", { class: "muted" }, `${LETTER_KIND_LABEL[b.kind || "speech"] || b.kind || "對白"}${b.speaker ? "・" + charName(b.speaker) : ""}：`),
                      String(b.text || "").replace(/\n/g, "／")));
                    return h("tr", {
                      style: `cursor:pointer;${isSel ? "background:color-mix(in srgb, var(--accent, #8b3a2b) 10%, transparent)" : ""}`,
                      onclick: () => { sel = { pi, ki }; drawBoard(); drawEditor(); },
                    },
                      h("td", { style: "white-space:nowrap;font-weight:600" }, String(panel.slot)),
                      h("td", { style: "white-space:nowrap" }, shotText),
                      h("td", { style: "white-space:nowrap" }, panel.location ? locName(panel.location) : "－"),
                      h("td", { class: "small" }, shortScene),
                      h("td", { class: "small", style: "white-space:nowrap" }, chars || "－"),
                      h("td", { class: "small" }, lines.length ? lines : h("span", { class: "muted" }, "－")));
                  }))))));
        }),
        h("div", { class: "row", style: "margin-top:8px" },
          h("button", { class: "sm", onclick: () => addPage() }, "＋ 新增一頁"))
      );
      jsonPre.textContent = JSON.stringify(board, null, 2);
    }

    const wrap = h("div");
    wrap.append(
      h("div", { class: "card" },
        h("div", { class: "row wrap", style: "gap:8px;align-items:center" },
          h("h3", { style: "margin:0" }, `分鏡（第 ${chapter} 章）`),
          statusEl,
          h("span", { class: "grow" }),
          h("button", { class: "sm ghost", onclick: () => discardBoard() }, "放棄修改"),
          h("button", { class: "sm primary", onclick: () => saveBoard() }, "存檔"),
          h("button", { class: "sm", onclick: () => { tab = "render"; FE.store.set(TAB_KEY, tab); show(); } }, "下一步：出圖 →")),
        issuesHost),
      navHost,
      pagesHost,
      editorHost,
      h("div", { class: "card" },
        h("details", {}, h("summary", { class: "small muted", style: "cursor:pointer" }, "看整章 JSON"), jsonPre)));

    drawIssues();
    drawBoard();
    drawEditor();
    return wrap;
  }

  /* ---------------------------------------------------------------- 分鏡版型（t2c 1.19.0） */
  // 兩個子分頁：現有版型（內建＋專案自訂，畫出格子長相）／自訂版型（貼上或匯入 JSON → 檢查並預覽 → 存進專案）。
  // 存在漫畫專案的 layouts/custom.json，project.yaml 用 merge 疊上；「分鏡」分頁的模板下拉會出現（標「專案」）。
  const LAYOUT_MOOD = { quiet: "日常對話", reveal: "登場揭示", suspense: "懸念", climax: "高潮爆發", action: "動作衝突（斜格）", montage: "快速蒙太奇", any: "通用" };
  const LAYOUT_TURN = { before: "翻頁前（偶數頁）", after: "翻頁後（奇數頁）" };
  const LAYOUT_DRAFT_KEY = `${TAB_KEY}_layouts_draft`;
  const LAYOUT_EXAMPLE = {
    templates: {
      my3r: { name: "右大格配左二（自訂範例）", mood: "reveal", turn: "after", panels: [[0.4, 0, 1, 1], [0, 0, 0.4, 0.5], [0, 0.5, 0.4, 1]] },
      my2slant: { name: "斜切兩格（自訂範例）", mood: "action", panels: [[0, 0, 1, 0.55], [0, 0.45, 1, 1]],
        shapes: [[[0, 0], [1, 0], [1, 0.45], [0, 0.55]], [[0, 0.55], [1, 0.45], [1, 1], [0, 1]]] },
    },
  };
  let layoutsSub = FE.store.get(`${TAB_KEY}_layouts_sub`, "list") === "custom" ? "custom" : "list";
  const layoutFilters = { count: "", source: "", mood: "", q: "" };

  /** JSON 縮排，但最內層的數字陣列（[x0, y0, x1, y1]、[x, y]）留在同一行。 */
  function layoutPretty(obj) {
    return JSON.stringify(obj, null, 2).replace(/\[\s*(-?[\d.]+(?:,\s*-?[\d.]+)*)\s*\]/g, (_, inner) => `[${inner.replace(/\s+/g, " ")}]`);
  }
  function layoutJson(t) {
    const out = {};
    for (const k of ["name", "mood", "turn", "panels", "shapes"]) if (t[k] !== undefined) out[k] = t[k];
    return out;
  }
  /** 模板縮圖：斜格畫多邊形；數字是右翻閱讀順序。 */
  function layoutSvg(tpl, page) {
    const W = 100, H = 100 * ((page && page.height_mm) || 257) / ((page && page.width_mm) || 182), pad = 1.2;
    const cells = (tpl.panels || []).map((b, i) => {
      const shape = tpl.shapes && tpl.shapes[i];
      const node = shape
        ? svgEl("polygon", { points: shape.map(([x, y]) => `${x * W},${y * H}`).join(" "), fill: "var(--side, #eee)", stroke: "#4a463d", "stroke-width": 1.2 })
        : svgEl("rect", { x: b[0] * W + pad, y: b[1] * H + pad, width: Math.max(0, (b[2] - b[0]) * W - pad * 2), height: Math.max(0, (b[3] - b[1]) * H - pad * 2),
          fill: "var(--side, #eee)", stroke: "#4a463d", "stroke-width": 1.2 });
      return svgEl("g", {}, [node, svgEl("text", { x: (b[0] + b[2]) / 2 * W, y: (b[1] + b[3]) / 2 * H + 4, "text-anchor": "middle", "font-size": 11, fill: "#6b665a" }, [String(i + 1)])]);
    });
    return svgEl("svg", { viewBox: `-2 -2 ${W + 4} ${H + 4}`, style: "width:100%;max-width:150px;height:auto;display:block;margin:0 auto",
      "aria-label": `${tpl.name || ""}（${(tpl.panels || []).length} 格）` },
    [svgEl("rect", { x: 0, y: 0, width: W, height: H, fill: "none", stroke: "#c9c2b0", "stroke-width": 0.8, "stroke-dasharray": "3 2" }), ...cells]);
  }

  async function layoutsPane() {
    if (!projectId) return h("div", { class: "card muted" }, "先在「專案」分頁選一個專案。");
    const url = `${base}/${projectId}/layouts`;
    let lib = await api(url, { signal: ctx.signal });
    let fresh = new Set();
    const wrap = h("div");
    const head = h("div", { class: "card" });
    const listPane = h("div");
    const customPane = h("div");
    const subBar = h("div", { class: "tabs", style: "margin-bottom:10px" });

    function drawHead() {
      const info = lib.layout || {};
      const mine = lib.templates.filter((t) => t.source === "project").length;
      head.replaceChildren(...[
        h("h3", {}, "分鏡版型"),
        h("div", { class: "small muted" }, `分鏡每一頁用哪一種格子切法。內建 ${lib.templates.length - mine} 種${mine ? `、這個專案自訂 ${mine} 種` : ""}；自訂的會出現在「分鏡」分頁的模板下拉（標「專案」）。`),
        info.file ? h("div", { class: "small muted" }, `專案版型檔：${info.file}（${info.mode === "replace" ? "覆寫：只用專案的模板" : "疊加在內建模板上"}）`) : null,
      ].filter(Boolean));
    }
    function drawSub() {
      subBar.replaceChildren(...[["list", "現有版型"], ["custom", "自訂版型（JSON）"]].map(([k, label]) =>
        h("div", { class: tabClass(k === layoutsSub), onclick: () => { layoutsSub = k; FE.store.set(`${TAB_KEY}_layouts_sub`, k); drawSub(); } }, label)));
      listPane.hidden = layoutsSub !== "list";
      customPane.hidden = layoutsSub !== "custom";
    }

    /* ── 現有版型 ── */
    const grid = h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px" });
    const countSel = h("select", { "aria-label": "格數", onchange: () => { layoutFilters.count = countSel.value; drawGrid(); } });
    const sourceSel = h("select", { "aria-label": "來源", onchange: () => { layoutFilters.source = sourceSel.value; drawGrid(); } },
      [["", "全部"], ["builtin", "內建"], ["project", "這個專案自訂"]].map(([v, l]) => h("option", { value: v, selected: v === layoutFilters.source }, l)));
    const moodSel = h("select", { "aria-label": "用途", onchange: () => { layoutFilters.mood = moodSel.value; drawGrid(); } },
      h("option", { value: "" }, "全部"), ...Object.entries(LAYOUT_MOOD).map(([v, l]) => h("option", { value: v, selected: v === layoutFilters.mood }, `${l}（${v}）`)));
    const search = h("input", { type: "search", placeholder: "代號或名稱", value: layoutFilters.q, "aria-label": "搜尋版型",
      oninput: () => { layoutFilters.q = search.value.trim().toLowerCase(); drawGrid(); } });
    function drawCounts() {
      const counts = [...new Set(lib.templates.map((t) => t.panels.length))].sort((a, b) => a - b);
      countSel.replaceChildren(h("option", { value: "" }, "全部"), ...counts.map((c) => h("option", { value: String(c), selected: String(c) === layoutFilters.count }, `${c} 格`)));
    }

    function card(t, preview) {
      const used = (lib.usage || {})[t.key] || [];
      const jsonBox = h("pre", { hidden: true, style: "max-height:16rem;overflow:auto;font-size:12px;white-space:pre;background:var(--side);padding:6px;border-radius:6px" },
        layoutPretty({ [t.key]: layoutJson(t) }));
      const source = t.source === "project"
        ? badge(t.overrides_builtin ? "專案（蓋掉內建）" : "專案", t.overrides_builtin ? "warn" : "info")
        : badge("內建", "");
      return h("div", { class: "card", style: "margin:0" + (fresh.has(t.key) ? ";border-color:var(--accent)" : "") },
        layoutSvg(t, lib.page),
        h("div", { class: "row", style: "margin-top:6px" }, h("code", {}, t.key), h("span", { class: "grow" }), preview ? null : source),
        h("strong", {}, t.name || t.key),
        h("div", { class: "row wrap", style: "gap:4px;margin:4px 0" },
          badge(`${t.panels.length} 格`, ""),
          t.shapes && t.shapes.some(Boolean) ? badge("斜格", "") : null,
          t.mood ? badge(LAYOUT_MOOD[t.mood] || t.mood, "") : null,
          t.turn ? badge(LAYOUT_TURN[t.turn] || t.turn, "") : null),
        preview ? null : h("div", { class: "small muted", title: used.join("、") },
          used.length ? `用在 ${used.length} 頁：${used.slice(0, 3).join("、")}${used.length > 3 ? "…" : ""}` : "還沒有分鏡用它"),
        preview ? null : h("div", { class: "row wrap", style: "gap:6px;margin-top:6px" },
          h("button", { class: "sm ghost", onclick: () => { jsonBox.hidden = !jsonBox.hidden; } }, "看 JSON"),
          h("button", { class: "sm", title: "把這個版型的 JSON 帶到「自訂版型」改一改，存成新的", onclick: () => copyToEditor(t) }, "複製成新版型"),
          t.source === "project" ? h("button", { class: "sm", style: "color:var(--bad)", disabled: used.length > 0,
            title: used.length ? "還有分鏡在用，先到分鏡分頁換掉" : "從這個專案刪掉", onclick: () => removeLayout(t.key) }, "刪除") : null),
        jsonBox);
    }
    function drawGrid() {
      const f = layoutFilters;
      const rows = lib.templates.filter((t) => (!f.count || t.panels.length === Number(f.count)) && (!f.source || t.source === f.source)
        && (!f.mood || t.mood === f.mood) && (!f.q || t.key.toLowerCase().includes(f.q) || String(t.name || "").toLowerCase().includes(f.q)));
      rows.sort((a, b) => (a.source === b.source ? a.panels.length - b.panels.length || a.key.localeCompare(b.key) : a.source === "project" ? -1 : 1));
      grid.replaceChildren(...(rows.length ? rows.map((t) => card(t, false)) : [h("div", { class: "muted" }, "沒有符合條件的版型。")]));
    }
    listPane.append(
      h("div", { class: "row wrap", style: "gap:10px;align-items:flex-end;margin-bottom:8px" },
        h("label", { class: "small muted stack", style: "gap:2px" }, "格數", countSel),
        h("label", { class: "small muted stack", style: "gap:2px" }, "來源", sourceSel),
        h("label", { class: "small muted stack", style: "gap:2px" }, "用途（mood）", moodSel),
        h("label", { class: "small muted stack", style: "gap:2px" }, "搜尋", search)),
      h("div", { class: "small muted", style: "margin-bottom:8px" }, "格子上的數字是右翻的閱讀順序（右上開始、同一排由右到左、再往下）；分鏡的第 N 格就是這裡的 N。"),
      grid);

    /* ── 自訂版型（JSON） ── */
    const editor = h("textarea", { rows: 16, spellcheck: "false", style: "width:100%;font-family:var(--mono, monospace);font-size:13px",
      oninput: () => FE.store.set(LAYOUT_DRAFT_KEY, editor.value) });
    editor.value = FE.store.get(LAYOUT_DRAFT_KEY, "") || "";
    const overwrite = h("input", { type: "checkbox" });
    const preview = h("div");
    const fileInput = h("input", { type: "file", accept: ".json,application/json", hidden: true, onchange: () => readFile() });
    const setText = (text) => { editor.value = text; FE.store.set(LAYOUT_DRAFT_KEY, text); preview.replaceChildren(); };

    function copyToEditor(t) {
      let key = `${t.key}_my`;
      for (let i = 2; lib.templates.some((x) => x.key === key); i += 1) key = `${t.key}_my${i}`;
      setText(layoutPretty({ templates: { [key]: Object.assign(layoutJson(t), { name: `${t.name || t.key}（改）` }) } }));
      layoutsSub = "custom"; FE.store.set(`${TAB_KEY}_layouts_sub`, "custom"); drawSub();
      toast(`已帶入「${t.key}」，代號改成 ${key}；改好後按「檢查並預覽」`, "ok");
    }
    function readFile() {
      const file = fileInput.files && fileInput.files[0];
      if (!file) return;
      if (file.size > 1024 * 1024) { toast("檔案超過 1 MB，不像是版型檔", "warn"); return; }
      const reader = new FileReader();
      reader.onload = () => { setText(String(reader.result || "")); fileInput.value = ""; checkLayouts(); };
      reader.onerror = () => toast("讀不到這個檔案", "warn");
      reader.readAsText(file, "utf-8");
    }
    function showResult(out, saved) {
      const c = out.conflicts || { builtin: [], project: [] };
      const box = (kind, ...children) => h("div", { class: "card", style: `margin:0 0 8px;background:var(--${kind}-soft);border-color:transparent` }, ...children);
      preview.replaceChildren(...[
        saved ? box("ok", `已存進 ${saved.file}：新增 ${saved.added.length} 個${saved.updated.length ? `、更新 ${saved.updated.length} 個` : ""}。到「分鏡」分頁的模板下拉就找得到（標「專案」）。`) : null,
        c.builtin.length ? box("warn", `和內建模板同名：${c.builtin.join("、")}。要蓋掉內建的，勾選「蓋掉同名的內建模板」；不然請改代號。`) : null,
        c.project.length ? box("ok", `這個專案已經有：${c.project.join("、")}，存檔會更新成新的內容。`) : null,
        (out.notes || []).length ? box("warn", h("ul", { style: "margin:0;padding-left:1.2em" }, out.notes.map((n) => h("li", {}, n)))) : null,
        !saved && !(out.notes || []).length && !c.builtin.length ? box("ok", `格式正確：${(out.templates || []).length} 個模板，格子都鋪滿頁面。`) : null,
        (out.templates || []).length ? h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px" },
          out.templates.map((t) => card(t, true))) : null,
      ].filter(Boolean));
    }
    async function checkLayouts() {
      try {
        showResult(await api(`${url}/check`, { body: { text: editor.value } }));
      } catch (error) {
        preview.replaceChildren(h("div", { class: "card bad" }, error.message));
      }
    }
    async function saveLayouts() {
      try {
        const out = await api(`${url}/save`, { body: { text: editor.value, overwrite_builtin: overwrite.checked } });
        lib = out.library;
        fresh = new Set([...out.added, ...out.updated]);
        toast(`已存 ${out.added.length + out.updated.length} 個版型`, "ok");
        drawHead(); drawCounts(); drawGrid();
        showResult({ templates: [], notes: out.notes, conflicts: { builtin: [], project: [] } }, out);
      } catch (error) {
        preview.replaceChildren(h("div", { class: "card bad" }, error.message));
      }
    }
    async function removeLayout(key) {
      if (!(await FE.confirm(`從這個專案刪掉版型「${key}」？（內建的不受影響）`, { danger: true, ok: "刪除" }))) return;
      try {
        const out = await api(`${url}/delete`, { body: { keys: [key] } });
        lib = out.library;
        fresh = new Set();
        toast(`已刪除「${key}」`, "ok");
        drawHead(); drawCounts(); drawGrid();
      } catch (error) { failIt(error); }
    }
    customPane.append(h("div", { class: "card" },
      h("div", { class: "small muted", style: "margin-bottom:8px" }, "貼上 JSON，或匯入 .json 檔。先「檢查並預覽」看格子長相，沒問題再「存進這個專案」。也可以在「現有版型」按「複製成新版型」從現成的改。"),
      h("div", { class: "row wrap", style: "margin-bottom:8px" },
        h("button", { onclick: () => fileInput.click() }, "匯入 JSON 檔…"), fileInput,
        h("button", { class: "ghost", onclick: () => { setText(layoutPretty(LAYOUT_EXAMPLE)); checkLayouts(); } }, "填入範例"),
        h("span", { class: "grow" }),
        h("button", { onclick: () => checkLayouts() }, "檢查並預覽"),
        h("button", { class: "primary", onclick: () => saveLayouts() }, "存進這個專案")),
      editor,
      h("label", { class: "small", style: "display:block;margin:6px 0" }, overwrite, " 蓋掉同名的內建模板（不勾的話，同名會擋下來）"),
      h("details", { style: "margin:6px 0" }, h("summary", {}, "格式說明"),
        h("ul", { class: "small" },
          h("li", {}, "三種寫法都可以：{\"templates\": {代號: 模板, …}}；直接 {代號: 模板, …}；或單一模板 {\"key\": \"代號\", \"name\": …, \"panels\": […]}。"),
          h("li", {}, "代號只能用小寫英文、數字、底線、連字號，例如 my4。和內建同名時要勾選上面的方框才會蓋掉。"),
          h("li", {}, "panels：每一格是 [x0, y0, x1, y1]，0–1 的比例，左上 (0,0)、右下 (1,1)；依右翻閱讀順序排（右上開始、同排由右到左、再往下一排）。格子要彼此相接、剛好鋪滿，白邊在組版時才扣。"),
          h("li", {}, "shapes（選填，斜格）：和 panels 一一對應；直角格寫 null，斜格寫凸多邊形的頂點 [[x, y], …]，panels 那一格要寫它的外接矩形。"),
          h("li", {}, "mood（選填）：quiet、reveal、suspense、climax、action、montage、any。turn（選填）：before（翻頁前）或 after（翻頁後）。"))),
      preview));

    wrap.append(head, subBar, listPane, customPane);
    drawHead(); drawCounts(); drawGrid(); drawSub();
    return wrap;
  }

  /* ---------------------------------------------------------------- 出圖 */
  async function renderPane() {
    if (!projectId) return h("div", { class: "card muted" }, "先在「專案」分頁選一個專案。");
    const wrap = h("div");
    const image = (path, kind) => `${base}/${projectId}/chapter/${chapter}/image?kind=${kind}&path=${encodeURIComponent(path)}`;
    const status = await api(`${base}/${projectId}/chapter/${chapter}`, { signal: ctx.signal });
    const candidateInput = h("input", { id: "comic_render_candidates", type: "number", min: "1", max: "12",
      step: "1", value: renderCandidates, placeholder: "專案設定", style: "width:7em",
      title: "每格要畫幾張候選；留空＝專案設定（project.yaml 的 candidates）",
      oninput: (event) => { renderCandidates = event.target.value; } });
    const canCompile = Boolean(status.storyboard_pages);
    const panelsUrl = `${base}/${projectId}/chapter/${chapter}/panels`;
    let panelsData = {};
    if (canCompile) {
      try {
        panelsData = await api(renderProfile ? `${panelsUrl}?profile=${encodeURIComponent(renderProfile)}` : panelsUrl, { signal: ctx.signal });
      } catch (error) {
        if (!renderProfile || (error && error.name === "AbortError")) throw error;
        renderProfile = "";                                   // 記住的 profile 被刪了：退回專案設定再抓一次
        FE.store.remove(`${TAB_KEY}_render_profile_${bookId}`);
        panelsData = await api(panelsUrl, { signal: ctx.signal });
      }
    }
    const rows = panelsData.panels || [];
    if (panelsData.candidates) candidateInput.placeholder = `專案設定（${panelsData.candidates}）`;
    // 出圖設定（照 t2c）：profile → 出圖預設 → 候選張數，整章出圖、畫到 N 張、再加 N 張都用這一組。
    /** 「畫到 N 張」的 N：候選張數欄位，留空＝專案設定（t2c 1.23.0 的按鈕名稱）。 */
    const target = () => { const v = Number(renderCandidates); return Number.isInteger(v) && v > 0 ? v : (panelsData.candidates || 1); };
    const profileInfo = panelsData.profiles || [];
    const kindLabel = (k) => ({ anima: "Anima", moss: "MOSS-Image" }[String(k || "").toLowerCase()] || k || "");
    const profileSelect = h("select", { id: "comic_render_profile", title: "這一次出圖用哪一組模型；同一臺 ComfyUI 一次只掛一組模型，換 profile 請先在 ComfyUI 換模型。",
      onchange: (event) => {
        renderProfile = event.target.value === panelsData.project_profile ? "" : event.target.value;
        renderPreset = "";
        if (renderProfile) FE.store.set(`${TAB_KEY}_render_profile_${bookId}`, renderProfile);
        else FE.store.remove(`${TAB_KEY}_render_profile_${bookId}`);
        const info = profileInfo.find((x) => x.name === event.target.value);
        toast(`${event.target.value}：請先在 ComfyUI 換成這一組的模型（${(info && info.unet) || "沒有指定模型"}）`, "warn");
        show();
      } },
      profileInfo.map((x) => h("option", { value: x.name, selected: x.name === panelsData.profile },
        `${x.name}（${kindLabel(x.kind)}）${x.unet ? " · " + x.unet : ""}${x.name === panelsData.project_profile ? "（專案設定）" : ""}`)));
    const presets = panelsData.presets || [];
    if (renderPreset && !presets.includes(renderPreset)) renderPreset = "";
    const presetSelect = h("select", { id: "comic_render_preset", title: "步數／cfg；清單跟著 profile 換",
      onchange: (event) => { renderPreset = event.target.value === panelsData.default_preset ? "" : event.target.value; } },
      presets.map((p) => h("option", { value: p, selected: p === (renderPreset || panelsData.default_preset) },
        p === panelsData.default_preset ? `${p}（預設）` : p)));
    const pickable = rows.filter((row) => {
      const pickedFile = row.pick && typeof row.pick === "object" ? (row.pick.image || "") : (row.pick || "");
      return !pickedFile && (row.candidates || []).length > 0;
    });
    const autoPickBtn = h("button", {
      disabled: !pickable.length,
      title: "把還沒選圖、但已經有候選圖的格子，全部先選第 1 張（之後隨時可換）",
      onclick: async () => {
        if (!pickable.length) return;
        autoPickBtn.disabled = true;
        let ok = 0;
        try {
          for (const row of pickable) {
            const first = (row.candidates || [])[0];
            const file = (first && first.file) || String(first || "");
            if (!file) continue;
            await api(`${base}/${projectId}/chapter/${chapter}/pick`, { body: { panel: row.id, image: file } });
            ok += 1;
          }
          toast(`已替 ${ok} 格先選第 1 張`, "ok");
          show();
        } catch (error) {
          failIt(error);
          if (ok) show();
        } finally {
          autoPickBtn.disabled = false;
        }
      },
    }, pickable.length ? `未選圖先選第 1 張（${pickable.length} 格）` : "未選圖先選第 1 張");
    wrap.append(h("div", { class: "card" }, h("h3", {}, `第 ${chapter} 章 · 出圖`),
      h("div", { class: "small", style: "font-weight:600;margin-bottom:4px" }, "出圖設定（整章出圖、畫到 N 張、再加 N 張都用這一組）"),
      h("div", { class: "row wrap", style: "align-items:flex-end;margin-bottom:6px" },
        profileInfo.length ? h("label", { class: "small muted stack", style: "gap:2px" }, "出圖 profile（哪一組模型）", profileSelect) : null,
        presets.length ? h("label", { class: "small muted stack", style: "gap:2px" }, "出圖預設（步數／cfg）", presetSelect) : null,
        h("label", { class: "small muted stack", style: "gap:2px" }, "候選張數（留空＝專案設定）", candidateInput)),
      profileInfo.length ? h("div", { class: "small muted", style: "margin-bottom:8px" }, "同一臺 ComfyUI 一次只掛一組模型；換 profile 請先在 ComfyUI 換模型。") : null,
      h("div", { class: "row wrap" },
        h("button", { class: "primary", title: "每一格畫到候選張數（固定的前 N 個 seed，已經有的跳過）",
          onclick: () => runRender({}, "整章") }, "整章出圖（每格畫到候選張數）"),
        autoPickBtn),
      h("div", { class: "small muted" }, "出完在下面每格挑一張；組版與下載在「頁面與輸出」分頁。")));
    if (!canCompile) {
      wrap.append(h("div", { class: "card muted" }, "這一章還沒有分鏡；先到「章節」分頁跑完四個文字階段。"));
    } else if (!rows.length) {
      wrap.append(h("div", { class: "card muted" }, "分鏡還沒有可編譯的格子。"));
    } else {
      const pickedOf = (r) => (r.pick && typeof r.pick === "object" ? (r.pick.image || "") : (r.pick || ""));
      const exploreOf = (r) => (Array.isArray(r.explore) ? r.explore : []);
      const pageNums = [...new Set(rows.map((r) => r.page))].sort((a, b) => a - b);
      if (renderPage !== "all" && !pageNums.includes(renderPage)) {
        const firstIncomplete = pageNums.find((p) => rows.some((r) => r.page === p && !pickedOf(r)));
        renderPage = firstIncomplete !== undefined ? firstIncomplete : pageNums[0];
      }

      const pageBarHost = h("div", { class: "row wrap", style: "gap:6px;margin-bottom:8px" });
      const filterBarHost = h("div", { class: "row wrap", style: "gap:8px;align-items:center;margin-bottom:10px" });
      const gridHost = h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px" });

      const drawPanels = () => {
        pageBarHost.replaceChildren(
          ...pageNums.map((p) => {
            const pRows = rows.filter((r) => r.page === p);
            const doneCount = pRows.filter((r) => Boolean(pickedOf(r))).length;
            const full = doneCount === pRows.length;
            const active = renderPage === p;
            return h("button", {
              class: active ? "sm primary" : "sm",
              style: !active && full ? "border-color:var(--ok);color:var(--ok)" : "",
              onclick: () => { renderPage = p; drawPanels(); },
            }, `第 ${p} 頁 ${doneCount}/${pRows.length}${full ? " ✓" : ""}`);
          }),
          h("button", {
            class: renderPage === "all" ? "sm primary" : "sm ghost",
            onclick: () => { renderPage = "all"; drawPanels(); },
          }, `全部（${rows.length} 格）`)
        );

        const moreInput = h("input", {
          type: "number", min: "1", max: "8", step: "1", value: String(renderPageMore),
          style: "width:4.5em",
          oninput: (e) => { const n = Number(e.target.value); if (n >= 1 && n <= 8) renderPageMore = n; },
        });
        const pageActions = renderPage !== "all"
          ? [
              h("span", { class: "grow" }),
              h("button", { class: "sm", title: `這一頁每一格畫到 ${target()} 張（固定的前 ${target()} 個 seed，已經有的不重畫）`,
                onclick: () => runRender({ page: renderPage }, `第 ${renderPage} 頁畫到 ${target()} 張`) }, `第 ${renderPage} 頁畫到 ${target()} 張`),
              h("label", { class: "row small", style: "gap:4px;align-items:center" }, "每格再加", moreInput, "張"),
              h("button", { class: "sm primary", title: "這一頁每一格都再多畫幾張（新 seed，舊的候選留著）",
                onclick: () => runRender({ page: renderPage, more: renderPageMore }, `第 ${renderPage} 頁每格再加 ${renderPageMore} 張`) },
                `第 ${renderPage} 頁每格再加 ${renderPageMore} 張`),
            ]
          : [];
        moreInput.addEventListener("input", () => {
          const btn = filterBarHost.querySelector("[data-page-more-btn]");
          if (btn) btn.textContent = `第 ${renderPage} 頁每格再加 ${renderPageMore} 張`;
        });
        if (pageActions.length) pageActions[pageActions.length - 1].setAttribute("data-page-more-btn", "1");

        // 過期（t2c 1.23.0–1.25.0：卡片、畫風、提示詞改了，或補上了當初沒有的卡片）與探索用（角色還沒有卡片）有才出現
        const counts = { stale: rows.filter((r) => r.stale).length, explore: rows.filter((r) => exploreOf(r).length).length };
        const FILTERS = [["all", "全部"], ["unpicked", "只看未選圖"], ["empty", "只看缺圖（0 候選）"],
          ["stale", `只看過期（${counts.stale}）`], ["explore", `只看探索用（${counts.explore}）`]];
        if ((renderFilter === "stale" || renderFilter === "explore") && !counts[renderFilter]) renderFilter = "all";
        filterBarHost.replaceChildren(
          ...FILTERS.filter(([k]) => counts[k] === undefined || counts[k] > 0).map(([k, label]) =>
            h("button", { class: renderFilter === k ? "sm primary" : "sm ghost",
              title: k === "stale" ? "過期＝卡片、畫風或提示詞改了（或補上了當初沒有的卡片），這一格要重畫"
                : k === "explore" ? "探索用＝有角色還沒有卡片：可以選圖，外觀是猜的，補上卡片後會列成過期" : "",
              onclick: () => { renderFilter = k; drawPanels(); } }, label)),
          ...pageActions
        );

        const visible = rows.filter((r) => {
          if (renderPage !== "all" && r.page !== renderPage) return false;
          if (renderFilter === "unpicked") return !pickedOf(r);
          if (renderFilter === "empty") return !(r.candidates || []).length;
          if (renderFilter === "stale") return Boolean(r.stale);
          if (renderFilter === "explore") return exploreOf(r).length > 0;
          return true;
        });

        if (!visible.length) {
          gridHost.replaceChildren(h("div", { class: "muted small" }, "這一頁沒有符合篩選條件的格子。"));
          return;
        }
        gridHost.replaceChildren(...visible.map((row) => {
          const candidates = row.candidates || [];
          const pickedFile = pickedOf(row);   // t2c 的 pick 是 {image, focus, zoom}
          const explore = exploreOf(row);     // 探索用：照樣可以選圖（t2c 1.25.0，決策 D30），只標示
          return h("div", { class: "card", style: "margin:0" },
            h("div", { class: "row" }, h("strong", {}, row.id || ""), h("span", { class: "grow" }),
              row.stale ? h("span", { class: chipClass("warn"), title: (row.stale_reasons || []).join("\n") }, "過期：要重畫") : "",
              h("span", { class: "small muted" },
                `第 ${row.page} 頁　${pickedFile ? "已選" : `${candidates.length} 張候選`}`)),
            row.stale && (row.stale_reasons || []).length
              ? h("ul", { class: "small muted", style: "margin:4px 0" }, row.stale_reasons.map((t) => h("li", {}, t))) : "",
            explore.length ? h("div", { class: "row wrap", style: "gap:4px;margin-top:4px" },
              explore.map((cid) => badge(`探索用：還沒有 ${cid} 的卡片`, "warn"))) : "",
            explore.length ? h("ul", { class: "small muted", style: "margin:4px 0" }, (row.unresolved || []).map((u) => h("li", {},
              `「${u.id}」還沒有卡片`,
              u.suggest && u.suggest.length ? `：你是不是要對應到${u.suggest.map((x) => `「${x}」`).join(" 或 ")}？` : ""))) : "",
            explore.length ? h("div", { class: "small muted" },
              "探索用：這幾個角色的外觀是猜的。可以先選圖、進頁面；補上卡片（或到「分鏡」分頁對應到既有卡片、標為臨時角色）之後，這一格會自動列成過期，再重畫。",
              h("button", { class: "sm ghost", onclick: () => { tab = "storyboard"; FE.store.set(TAB_KEY, tab); show(); } }, "到分鏡頁修角色 →")) : "",
            h("div", { class: "row wrap", style: "margin:6px 0" },
              h("button", { class: candidates.length < target() ? "sm primary" : "sm",
                title: `這一格畫到 ${target()} 張（固定的前 ${target()} 個 seed，已經有的不重畫）`,
                onclick: () => runRender({ panel: row.id, page: row.page }, `${row.id} 畫到 ${target()} 張`) }, `畫到 ${target()} 張`),
              h("button", { class: "sm", title: "這一格再多畫一張（新 seed，舊的候選留著）",
                onclick: () => runRender({ panel: row.id, page: row.page, more: 1 }, `${row.id} 再加 1 張`) }, "再加 1 張")),
            h("div", { class: "row wrap", style: "gap:6px" }, candidates.map((candidate) => {
              const file = (candidate && candidate.file) || String(candidate);   // /panels 給的是 {file, seed, ...}
              const picked = pickedFile === file;
              return h("div", { style: "position:relative" },
                h("img", { src: image(file, "render"), loading: "lazy",
                  style: "width:110px;height:110px;object-fit:cover;border-radius:6px;cursor:pointer" + (picked ? ";outline:3px solid var(--accent)" : ""),
                  title: file,
                  onclick: async () => {
                    try {
                      await api(`${base}/${projectId}/chapter/${chapter}/pick`, { body: { panel: row.id, image: file } });
                      toast("已選這張", "ok");
                      show();
                    } catch (error) { failIt(error); }
                  } }),
                h("button", { class: "sm ghost", disabled: picked,
                  style: "position:absolute;top:0;right:0;padding:0 5px;line-height:1.5;background:rgba(0,0,0,0.55);color:#fff",
                  title: picked ? "已選中的那張不能刪；先改選別張" : "刪掉這張候選圖",
                  onclick: async (event) => {
                    event.stopPropagation();
                    if (picked) return;
                    if (!(await FE.confirm(`刪掉 ${file}？不能復原。`, { danger: true, ok: "刪除" }))) return;
                    try {
                      await api(`${base}/${projectId}/chapter/${chapter}/renders/delete`, { body: { names: [file] } });
                      toast("已刪除 1 張", "ok");
                      show();
                    } catch (error) { failIt(error); }
                  } }, "✕"));
            })),
            promptBlock(row));
        }));
      };

      /* 這一格的提示詞（t2c 1.23.0 P2、1.24.0 P3）：實際送出的正向／負向（依出圖設定的 profile 的格式），
         追加或整段取代，寫進分鏡那一格的 prompt 欄位；存了之後這一格列成過期。 */
      const promptBlock = (row) => {
        const edited = Array.isArray(row.prompt_edit) ? row.prompt_edit : [];
        const host = h("div", { class: "stack", style: "gap:6px;margin-top:6px" });
        const details = h("details", { open: promptOpen.has(row.id), style: "margin-top:8px" },
          h("summary", { class: "small" }, "提示詞",
            edited.length ? h("span", { class: chipClass("warn"), style: "margin-left:6px", title: `手動改了：${edited.join("、")}` }, "已手動修改") : ""),
          host);
        details.addEventListener("toggle", () => {
          if (details.open) promptOpen.add(row.id); else promptOpen.delete(row.id);
          FE.store.set(`${TAB_KEY}_prompt_open`, Array.from(promptOpen));
          if (details.open && !host.childElementCount) loadPrompt(row, host);
        });
        if (details.open) loadPrompt(row, host);
        return details;
      };
      const promptUrl = `${base}/${projectId}/chapter/${chapter}/panel_prompt`;
      const loadPrompt = async (row, host) => {
        host.replaceChildren(h("div", { class: "small muted" }, "讀取中…"));
        try {
          const q = new URLSearchParams({ panel: row.id });
          if (renderProfile) q.set("profile", renderProfile);
          drawPrompt(row, host, await api(`${promptUrl}?${q}`, { signal: ctx.signal }));
        } catch (error) {
          if (error && error.name === "AbortError") return;
          host.replaceChildren(h("div", { class: "small", style: "color:var(--bad)" }, error.message || String(error)));
        }
      };
      const drawPrompt = (row, host, info) => {
        const area = (value, rows, attrs) => {
          const el = h("textarea", Object.assign({ rows, spellcheck: "false", style: "width:100%;font-family:monospace;font-size:12px" }, attrs || {}));
          el.value = value || "";
          return el;
        };
        const pretty = (text) => { try { return JSON.stringify(JSON.parse(text), null, 2); } catch (e) { return text; } };
        const isMoss = (info.format || info.kind) === "moss";
        const add = area(info.edit.add, 2, { placeholder: isMoss ? "接在自動產生的描述後面，例如：dramatic rim light, low angle" : "接在最後一行後面，例如：dramatic rim light, @artist name" });
        const negAdd = area(info.edit.negative_add, 2, { placeholder: "接在負向提示詞後面，例如：extra fingers, blurry" });
        const replace = area(info.edit.replace, 8, { placeholder: "留空＝不取代。填了就原樣送出這一段，不再跟著視覺聖經與分鏡變" });
        const negReplace = area(info.edit.negative_replace, 2, { placeholder: "留空＝不取代" });
        const save = async (editBody) => {
          try {
            await api(promptUrl, { body: { panel: row.id, profile: renderProfile || null, edit: editBody } });
            toast(Object.values(editBody).some((v) => v && String(v).trim()) ? `已存 ${row.id} 的提示詞（下次畫這一格就用新的）` : `已還原 ${row.id} 的提示詞`, "ok");
            show();
          } catch (error) { failIt(error); }
        };
        const current = () => ({ add: add.value, negative_add: negAdd.value, replace: replace.value, negative_replace: negReplace.value });
        const label = (text) => h("div", { class: "small", style: "font-weight:600" }, text);
        host.replaceChildren(
          h("div", { class: "small muted" },
            `profile ${info.profile}（${kindLabel(info.kind)}）· 格式：${isMoss ? "MOSS 的 JSON" : "Anima 的標籤＋句子"} · ${info.width}×${info.height} · seed ${(info.seeds || []).join("、")}`),
          ...(info.warnings || []).map((w) => h("div", { class: "small", style: "color:var(--warn)" }, w)),
          label("實際送出：正向（唯讀）"), area(pretty(info.positive), 6, { readonly: true }),
          label("實際送出：負向（唯讀）"), area(info.negative, 2, { readonly: true }),
          label("追加：正向"), add,
          label("追加：負向"), negAdd,
          h("details", { open: Boolean(info.edit.replace || info.edit.negative_replace) },
            h("summary", { class: "small" }, "整段取代（進階）"),
            h("div", { class: "stack", style: "gap:6px;margin-top:6px" },
              h("div", { class: "row" },
                h("span", { class: "small grow" }, isMoss ? "正向（MOSS-Image 要 JSON：summary＋items）" : "正向"),
                h("button", { class: "sm ghost", title: "把自動產生的提示詞放進來當起點",
                  onclick: () => { replace.value = pretty(info.auto_positive); } }, "複製自動產生的")),
              replace,
              h("span", { class: "small" }, "負向"), negReplace)),
          h("div", { class: "row wrap" },
            h("button", { class: "sm primary", onclick: () => save(current()) }, "存這一格的提示詞"),
            h("button", { class: "sm", disabled: !Object.values(info.edit).some((v) => v),
              onclick: async () => { if (await FE.confirm(`清掉 ${row.id} 的所有手動修改，回到自動產生的提示詞？`, { ok: "還原" })) save({}); } }, "還原成自動產生的"),
            h("span", { class: "small muted" }, "存了之後這一格會列成「過期」，提醒舊的候選圖是用舊提示詞畫的。")));
      };

      drawPanels();
      wrap.append(h("div", { class: "card" }, pageBarHost, filterBarHost, gridHost));
    }


    return wrap;
  }

  /* ---------------------------------------------------------------- 頁面與輸出 */
  async function pagesPane() {
    if (!projectId) return h("div", { class: "card muted" }, "先在「專案」分頁選一個專案。");
    const wrap = h("div");
    const image = (path, kind) => `${base}/${projectId}/chapter/${chapter}/image?kind=${kind}&path=${encodeURIComponent(path)}`;
    const status = await api(`${base}/${projectId}/chapter/${chapter}`, { signal: ctx.signal });
    const pagesOut = Number(status.pages_out) || 0;
    wrap.append(h("div", { class: "card" }, h("h3", {}, `第 ${chapter} 章 · 輸出`),
      h("div", { class: "row wrap" },
        h("button", { class: "sm", onclick: () => runCompose() }, "組版（產生頁面）"),
        ...[["pdf", "下載 PDF"], ["cbz", "下載 CBZ"], ["zip", "下載 PNG（ZIP）"]].map(([kind, label]) => (pagesOut > 0
          ? h("a", { class: "btn sm", href: `${base}/${projectId}/chapter/${chapter}/file?kind=${kind}`, target: "_blank" }, label)
          : h("button", { class: "sm", disabled: true, title: "先按「組版（產生頁面）」" }, label)))),
      pagesOut > 0 ? "" : h("div", { class: "small muted" }, "還沒有頁面圖：先到「出圖」分頁出圖，回來按「組版（產生頁面）」，才能下載 PDF／CBZ／PNG 壓縮檔。")));
    const pages = await api(`${base}/${projectId}/chapter/${chapter}/pages`, { signal: ctx.signal });
    const files = pages.files || [];
    // 探索用的格（t2c 1.25.0，決策 D30）：用了沒有卡片的角色，照樣進頁面；這裡標示、提醒，不阻擋
    const exploreRows = Array.isArray(pages.explore) ? pages.explore : [];
    const exploreOfPage = (file) => {
      const m = /^p(\d+)\.png$/.exec(file);
      return m ? exploreRows.filter((row) => Number(row.page) === Number(m[1])) : [];
    };
    wrap.append(h("div", { class: "card" }, h("h3", {}, "頁面"),
      pages.explore_warning ? h("div", { class: "small", style: "color:var(--warn);margin-bottom:6px" }, pages.explore_warning) : "",
      files.length ? h("div", { class: "row wrap", style: "align-items:flex-start" }, files.map((file) => h("div", { class: "stack", style: "gap:4px;width:160px" },
        h("img", { src: image(file, "page"), style: "width:160px", title: file }),
        ...exploreOfPage(file).map((row) => h("span", { class: chipClass("warn"), title: "這一格的外觀是猜的；補上卡片後會列成過期，到「出圖」分頁重畫" },
          `探索用：第 ${row.slot} 格 ${row.explore.join("、")} 還沒有卡片`)))))
        : h("div", { class: "muted" }, "還沒有頁面圖。")));
    if (lastWarn.chapter === chapter && lastWarn.warnings.length) {
      const shown = lastWarn.warnings.slice(0, 30);
      wrap.append(h("div", { class: "card" }, h("h3", {}, `組版提醒（${lastWarn.warnings.length} 條）`),
        h("div", { class: "small" }, shown.map((text) => h("div", {}, text))),
        lastWarn.warnings.length > shown.length
          ? h("div", { class: "small muted" }, `還有 ${lastWarn.warnings.length - shown.length} 條`) : ""));
    }
    return wrap;
  }
  /* ---------------------------------------------------------------- 嵌字（N5） */

  const LETTER_KIND_LABEL = { speech: "對白", thought: "內心", shout: "喊叫", whisper: "耳語", radio: "廣播", narration: "旁白" };

  async function lettersPane() {
    if (!projectId) return h("div", { class: "card muted" }, "先在「專案」分頁選一個專案。");
    if (lettersState.chapter !== chapter) {
      lettersState = { chapter: chapter, page: 1, panels: {}, plan: null, dirty: false };
    }
    const board = await api(`${base}/${projectId}/chapter/${chapter}/storyboard`, { signal: ctx.signal });
    const boardPages = (storyboardDoc(board).pages) || [];
    if (!boardPages.length) {
      return h("div", { class: "card muted" }, "這一章還沒有分鏡；先跑「切對話 → 改編規劃 → 劇本 → 分鏡」。");
    }
    const pageNos = boardPages.map((page) => Number(page.page)).filter((number) => number > 0);
    if (!pageNos.includes(lettersState.page)) lettersState.page = pageNos[0];

    const saved = await api(`${base}/${projectId}/chapter/${chapter}/letters`, { signal: ctx.signal });
    lettersState.panels = saved.panels || {};     // 伺服器是真相；拖曳就地改這一份
    const planOut = await api(`${base}/${projectId}/chapter/${chapter}/letters/plan?page=${lettersState.page}`, { signal: ctx.signal });
    const plan = (planOut.pages || [])[0] || null;
    lettersState.plan = plan;
    const pageFiles = ((await api(`${base}/${projectId}/chapter/${chapter}/pages`, { signal: ctx.signal })).files) || [];

    const imageSrc = (path, kind) => `${base}/${projectId}/chapter/${chapter}/image?kind=${kind}&path=${encodeURIComponent(path)}&t=${Date.now()}`;
    const size = (plan && plan.size) || [1000, 1414];
    const pct = (value, total) => `${(value / total) * 100}%`;
    const round4 = (value) => Math.round(value * 10000) / 10000;
    const clamp01 = (value) => Math.min(1, Math.max(0, value));
    const status = h("span", { class: "small muted" });
    function markDirty() {
      lettersState.dirty = true;
      status.textContent = "有未存的變更（按「存檔並重組版」才寫檔）";
    }
    function boxStyle(rect, extra) {
      return `position:absolute;left:${pct(rect[0], size[0])};top:${pct(rect[1], size[1])};`
        + `width:${pct(rect[2] - rect[0], size[0])};height:${pct(rect[3] - rect[1], size[1])};${extra || ""}`;
    }
    function findBubble(panelId, index) {
      const entry = lettersState.panels[panelId];
      const bubbles = entry && Array.isArray(entry.bubbles) ? entry.bubbles : null;
      const item = bubbles && bubbles[index];
      return item && typeof item === "object" ? item : null;
    }
    function ensureBubble(panelId, index) {
      const panels = lettersState.panels || (lettersState.panels = {});
      if (!panels[panelId]) panels[panelId] = {};
      const entry = panels[panelId];
      if (!Array.isArray(entry.bubbles)) entry.bubbles = [];
      while (entry.bubbles.length <= index) entry.bubbles.push({});
      if (!entry.bubbles[index]) entry.bubbles[index] = {};
      return entry.bubbles[index];
    }
    function placeBubble(node, panel, bubble, center) {
      node.style.left = pct(center[0] - bubble.rx, size[0]);
      node.style.top = pct(center[1] - bubble.ry, size[1]);
      node.style.width = pct(bubble.rx * 2, size[0]);
      node.style.height = pct(bubble.ry * 2, size[1]);
    }
    function findSfx(panelId, index) {
      const entry = lettersState.panels[panelId];
      const list = entry && Array.isArray(entry.sfx) ? entry.sfx : null;
      const item = list && list[index];
      return item && typeof item === "object" ? item : null;
    }
    function ensureSfx(panelId, index) {
      const panels = lettersState.panels || (lettersState.panels = {});
      if (!panels[panelId]) panels[panelId] = {};
      const entry = panels[panelId];
      if (!Array.isArray(entry.sfx)) entry.sfx = [];
      while (entry.sfx.length <= index) entry.sfx.push({});
      if (!entry.sfx[index]) entry.sfx[index] = {};
      return entry.sfx[index];
    }
    function placeBox(node, rect) {
      node.style.left = pct(rect[0], size[0]);
      node.style.top = pct(rect[1], size[1]);
      node.style.width = pct(rect[2] - rect[0], size[0]);
      node.style.height = pct(rect[3] - rect[1], size[1]);
    }
    function startSfxDrag(event, mode, panel, sfx, node) {
      event.preventDefault();
      event.stopPropagation();
      const bounds = canvas.getBoundingClientRect();
      const pw = panel.rect[2] - panel.rect[0];
      const ph = panel.rect[3] - panel.rect[1];
      const startBox = [sfx.box[0], sfx.box[1], sfx.box[2], sfx.box[3]];
      const bw = startBox[2] - startBox[0];
      const bh = startBox[3] - startBox[1];
      const startPx = ((event.clientX - bounds.left) / bounds.width) * size[0];
      const startPy = ((event.clientY - bounds.top) / bounds.height) * size[1];
      const minW = Math.max(20, pw * 0.04);
      const minH = Math.max(20, ph * 0.04);
      const move = (moveEvent) => {
        const px = ((moveEvent.clientX - bounds.left) / bounds.width) * size[0];
        const py = ((moveEvent.clientY - bounds.top) / bounds.height) * size[1];
        let next;
        if (mode === "resize") {
          const x1 = Math.min(panel.rect[2], Math.max(startBox[0] + minW, startBox[2] + (px - startPx)));
          const y1 = Math.min(panel.rect[3], Math.max(startBox[1] + minH, startBox[3] + (py - startPy)));
          next = [startBox[0], startBox[1], x1, y1];
        } else {
          const dx = px - startPx;
          const dy = py - startPy;
          const x0 = Math.min(panel.rect[2] - bw, Math.max(panel.rect[0], startBox[0] + dx));
          const y0 = Math.min(panel.rect[3] - bh, Math.max(panel.rect[1], startBox[1] + dy));
          next = [x0, y0, x0 + bw, y0 + bh];
        }
        sfx.box = next;
        placeBox(node, next);
        const override = ensureSfx(panel.id, sfx.index);
        override.box = [
          round4(clamp01((next[0] - panel.rect[0]) / pw)),
          round4(clamp01((next[1] - panel.rect[1]) / ph)),
          round4(clamp01((next[2] - panel.rect[0]) / pw)),
          round4(clamp01((next[3] - panel.rect[1]) / ph)),
        ];
        markDirty();
      };
      const stop = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", stop);
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", stop);
    }
    function startDrag(event, field, panel, bubble, node) {
      event.preventDefault();
      event.stopPropagation();
      const bounds = canvas.getBoundingClientRect();
      const width = panel.rect[2] - panel.rect[0];
      const height = panel.rect[3] - panel.rect[1];
      const move = (moveEvent) => {
        const px = ((moveEvent.clientX - bounds.left) / bounds.width) * size[0];
        const py = ((moveEvent.clientY - bounds.top) / bounds.height) * size[1];
        const override = ensureBubble(panel.id, bubble.index);
        if (field === "tail") {
          const rel = [round4(clamp01((px - panel.rect[0]) / width)), round4(clamp01((py - panel.rect[1]) / height))];
          override.tail = rel;
          node.style.left = pct(panel.rect[0] + rel[0] * width, size[0]);
          node.style.top = pct(panel.rect[1] + rel[1] * height, size[1]);
        } else {
          const minX = Math.min(0.5, bubble.rx / width);
          const minY = Math.min(0.5, bubble.ry / height);
          const rel = [round4(Math.min(1 - minX, Math.max(minX, (px - panel.rect[0]) / width))),
            round4(Math.min(1 - minY, Math.max(minY, (py - panel.rect[1]) / height)))];
          override.center = rel;
          placeBubble(node, panel, bubble, [panel.rect[0] + rel[0] * width, panel.rect[1] + rel[1] * height]);
        }
        markDirty();
      };
      const stop = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", stop);
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", stop);
    }

    const canvas = h("div", { id: "comic_letters_canvas",
      style: `position:relative;width:100%;max-width:1080px;aspect-ratio:${size[0]} / ${size[1]};`
        + "background:#1c1c1c;border:1px solid var(--line);user-select:none;touch-action:none;overflow:hidden" });
    const pageName = `p${String(lettersState.page).padStart(3, "0")}.png`;
    const pageFile = pageFiles.find((name) => name === pageName);
    canvas.append(pageFile
      ? h("img", { src: imageSrc(pageFile, "page"), alt: "", draggable: false,
        style: "position:absolute;inset:0;width:100%;height:100%;object-fit:fill;pointer-events:none" })
      : h("div", { class: "small muted", style: "position:absolute;left:8px;top:8px" },
        "這一頁還沒有組版圖；框的位置仍可調，存檔會自動重組版。"));

    if (plan) {
      for (const panel of plan.panels) {
        canvas.append(h("div", { style: boxStyle(panel.rect, "border:1px dashed rgba(120,200,255,.55);pointer-events:none") }));
        canvas.append(h("div", { style: `position:absolute;left:${pct(panel.rect[0], size[0])};top:${pct(panel.rect[1], size[1])};`
          + "color:#8cf;font-size:11px;pointer-events:none" }, panel.id));
        for (const face of panel.faces || []) {
          const detected = panel.faces_source === "detected";       // V6a：偵測到的臉框畫實線
          canvas.append(h("div", { title: detected ? "偵測到的臉框（唯讀）" : "臉框（唯讀）",
            style: boxStyle(face, detected ? "border:2px solid rgba(90,170,255,.9);pointer-events:none"
              : "border:1px dashed rgba(120,255,170,.55);pointer-events:none") }));
        }
        for (const sfx of panel.sfx || []) {
          const box = sfx.box;
          const sfxNode = h("div", { title: `狀聲詞：${sfx.text || ""}（拖框身移動，拖右下角縮放）`,
            style: boxStyle(box, "border:2px dashed rgba(255,210,120,.9);background:rgba(255,190,70,.16);"
              + "cursor:grab;touch-action:none;display:flex;align-items:center;justify-content:center;"
              + "color:#ffd278;font-size:12px;font-weight:600;border-radius:6px") }, sfx.text || "");
          sfxNode.onpointerdown = (event) => startSfxDrag(event, "move", panel, sfx, sfxNode);
          const sfxHandle = h("div", { title: "拖我縮放狀聲詞框",
            style: "position:absolute;right:-4px;bottom:-4px;width:14px;height:14px;border-radius:3px;"
              + "background:#ffd278;border:1px solid #333;cursor:nwse-resize;touch-action:none" });
          sfxHandle.onpointerdown = (event) => startSfxDrag(event, "resize", panel, sfx, sfxNode);
          sfxNode.append(sfxHandle);
          canvas.append(sfxNode);
        }
        for (const bubble of panel.bubbles) {
          const node = h("div", { title: `${LETTER_KIND_LABEL[bubble.kind] || bubble.kind}${bubble.speaker ? "・" + bubble.speaker : ""}（拖我改位置）`,
            style: "position:absolute;border:2px solid rgba(255,255,255,.75);border-radius:8px;background:rgba(0,0,0,.35);"
              + "cursor:grab;touch-action:none;display:flex;align-items:center;justify-content:center;color:#fff;"
              + "font-size:11px;text-align:center;overflow:hidden" },
          `${LETTER_KIND_LABEL[bubble.kind] || bubble.kind}${bubble.order_issue ? " ⚠" : ""}`);
          placeBubble(node, panel, bubble, bubble.center);
          node.onpointerdown = (event) => startDrag(event, "center", panel, bubble, node);
          canvas.append(node);
          if (bubble.tail) {
            const handle = h("div", { title: "拖我改尾巴",
              style: "position:absolute;width:16px;height:16px;margin:-8px 0 0 -8px;border-radius:50%;"
                + "background:#ffd166;border:1px solid #333;cursor:crosshair;touch-action:none" });
            handle.style.left = pct(bubble.tail[0], size[0]);
            handle.style.top = pct(bubble.tail[1], size[1]);
            handle.onpointerdown = (event) => startDrag(event, "tail", panel, bubble, handle);
            canvas.append(handle);
          }
        }
      }
    }

    const list = h("div", { class: "card" }, h("h3", {}, "對話框與狀聲詞"),
      h("div", { class: "small muted" },
        "對話框拖框身改位置、拖黃點改尾巴；狀聲詞拖框身移動、拖右下角縮放。字級 0.5–2.0、行數 1–40；留空＝自動。faces 只顯示，不改。"));
    if (plan) {
      for (const panel of plan.panels) {
        list.append(h("div", { style: "border-top:1px solid var(--line);padding:10px 0" },
          h("div", { class: "row wrap" }, h("strong", {}, panel.id),
            h("span", { class: "small muted" }, `第 ${lettersState.page} 頁第 ${panel.slot} 格`))));
        for (const bubble of panel.bubbles) {
          const over = findBubble(panel.id, bubble.index) || {};
          const text = h("textarea", { rows: 2, style: "width:100%;min-height:3em", placeholder: bubble.text || "（這框沒有台詞）" });
          text.value = typeof over.text === "string" ? over.text : (bubble.text || "");
          text.onchange = () => {
            const target = ensureBubble(panel.id, bubble.index);
            if (text.value === (bubble.text || "")) delete target.text;
            else target.text = text.value;
            markDirty();
          };
          const scale = h("input", { type: "number", min: "0.5", max: "2", step: "0.1", style: "width:6em", placeholder: "自動" });
          scale.value = typeof over.scale === "number" ? over.scale : "";
          scale.onchange = () => {
            const target = ensureBubble(panel.id, bubble.index);
            const value = Number(scale.value);
            if (scale.value === "") delete target.scale;
            else if (value >= 0.5 && value <= 2) target.scale = value;
            else { scale.value = ""; delete target.scale; }
            markDirty();
          };
          const rows = h("input", { type: "number", min: "1", max: "40", step: "1", style: "width:6em", placeholder: "自動" });
          rows.value = typeof over.rows === "number" ? over.rows : "";
          rows.onchange = () => {
            const target = ensureBubble(panel.id, bubble.index);
            const value = Number(rows.value);
            if (rows.value === "") delete target.rows;
            else if (Number.isInteger(value) && value >= 1 && value <= 40) target.rows = value;
            else { rows.value = ""; delete target.rows; }
            markDirty();
          };
          list.append(h("div", { style: "padding:6px 0 2px" },
            h("div", { class: "row wrap" },
              h("span", { class: "small" }, `${bubble.index + 1}. ${LETTER_KIND_LABEL[bubble.kind] || bubble.kind}`),
              bubble.speaker ? h("span", { class: "small muted" }, bubble.speaker) : "",
              h("span", { class: "grow" }),
              h("span", { class: "small muted" }, bubble.auto_center ? "位置：自動" : "位置：手動"),
              bubble.order_issue ? h("span", { class: "small", style: "color:#e6b450" }, `會先讀到第 ${bubble.order_issue} 框`) : ""),
            text,
            h("div", { class: "row wrap" },
              h("label", { class: "small" }, "字級 ", scale),
              h("label", { class: "small" }, "行數 ", rows),
              h("button", { class: "sm ghost", onclick: () => {
                const target = ensureBubble(panel.id, bubble.index);
                delete target.text; delete target.center; delete target.tail; delete target.scale; delete target.rows;
                text.value = bubble.text || ""; scale.value = ""; rows.value = "";
                markDirty();
              } }, "重設這個框"),
              h("button", { class: "sm ghost", onclick: () => {
                delete ensureBubble(panel.id, bubble.index).tail;
                markDirty();
              } }, "尾巴回自動"))));
        }
        for (const sfx of panel.sfx || []) {
          const over = findSfx(panel.id, sfx.index) || {};
          const angle = h("input", { type: "number", min: "-45", max: "45", step: "1", style: "width:6em", placeholder: "-8" });
          angle.value = typeof over.angle === "number" ? over.angle : "";
          angle.onchange = () => {
            const target = ensureSfx(panel.id, sfx.index);
            const value = Number(angle.value);
            if (angle.value === "") delete target.angle;
            else if (Number.isFinite(value) && value >= -45 && value <= 45) target.angle = value;
            else { angle.value = ""; delete target.angle; }
            markDirty();
          };
          const dir = h("select", { onchange: () => {
            const target = ensureSfx(panel.id, sfx.index);
            if (dir.value === "") delete target.vertical;
            else target.vertical = dir.value === "vertical";
            markDirty();
          } },
            [["", "自動"], ["vertical", "直排"], ["horizontal", "橫排"]].map(([v, label]) =>
              h("option", { value: v, selected: (typeof over.vertical === "boolean" ? (over.vertical ? "vertical" : "horizontal") : "") === v }, label)));
          list.append(h("div", { style: "padding:6px 0 2px;border-top:1px dashed var(--line)" },
            h("div", { class: "row wrap", style: "gap:8px;align-items:center" },
              h("span", { class: "small", style: "color:var(--warn);font-weight:600" }, `狀聲詞 ${sfx.index + 1}. ${sfx.text || ""}`),
              h("label", { class: "small" }, "角度 ", angle, "°"),
              h("label", { class: "small" }, "方向 ", dir),
              h("button", { class: "sm ghost", onclick: () => {
                const target = ensureSfx(panel.id, sfx.index);
                delete target.box; delete target.angle; delete target.vertical;
                angle.value = ""; dir.value = "";
                markDirty();
              } }, "重設這個狀聲詞"))));
        }
      }
    }

    const pageSelect = h("select", { value: String(lettersState.page), title: "選一頁來調框", onchange: (event) => {
      const next = Number(event.target.value) || pageNos[0];
      if (next === lettersState.page) return;
      if (lettersState.dirty && !window.confirm("還沒存檔；換頁會丟掉這次的變更。要換頁嗎？")) {
        event.target.value = String(lettersState.page);
        return;
      }
      lettersState.page = next;
      lettersState.dirty = false;
      show();
    } }, pageNos.map((number) => h("option", { value: String(number) }, `第 ${number} 頁`)));

    async function saveLetters() {
      try {
        const out = await api(`${base}/${projectId}/chapter/${chapter}/letters`,
          { method: "PUT", body: { panels: lettersState.panels } });
        lettersState.panels = out.panels || {};
        lettersState.dirty = false;
        toast("嵌字已存", "ok");
        const composed = await api(`${base}/${projectId}/chapter/${chapter}/pages`, { body: {} });
        lastWarn = { chapter: chapter, warnings: (composed && composed.warnings) || [] };
        toast(`重組版：${((composed && composed.pages) || []).length} 頁`, "ok");
        await show();
      } catch (error) { failIt(error); }
    }

    const wrap = h("div");
    wrap.append(h("div", { class: "card" }, h("h3", {}, "嵌字"),
      h("div", { class: "row wrap" },
        h("label", {}, "章號 "),
        h("input", { type: "number", min: 1, value: chapter, style: "width:80px", onchange: (event) => {
          const next = Number(event.target.value) || 1;
          if (next === chapter) return;
          chapter = next;
          FE.store.set(`${TAB_KEY}_chapter`, chapter);
          lettersState = { chapter: chapter, page: 1, panels: {}, plan: null, dirty: false };
          show();
        } }),
        h("label", { class: "small" }, "頁 ", pageSelect),
        status,
        h("button", { class: "primary", onclick: saveLetters }, "存檔並重組版"),
        h("button", { class: "sm ghost", onclick: () => { lettersState.dirty = false; show(); } }, "重新載入")),
      h("div", { class: "small muted" }, "改的是 letters/chNNN.json；存檔後會重組版，頁面圖才是新字。")));
    wrap.append(facesCard(), h("div", { class: "card" }, canvas), list);
    if (lastWarn.chapter === chapter && lastWarn.warnings.length) {
      const shown = lastWarn.warnings.slice(0, 30);
      wrap.append(h("div", { class: "card" }, h("h3", {}, `組版提醒（${lastWarn.warnings.length} 條）`),
        h("div", { class: "small" }, shown.map((message) => h("div", {}, message))),
        lastWarn.warnings.length > shown.length
          ? h("div", { class: "small muted" }, `還有 ${lastWarn.warnings.length - shown.length} 條`) : ""));
    }
    return wrap;
  }

  /* V6a 臉框自動偵測（選用，照 t2c）：沒裝 onnxruntime 或沒有模型時只顯示原因。 */
  function facesCard() {
    const card = h("div", { class: "card row wrap", id: "comic_faces_card", style: "gap:8px;align-items:center" },
      h("span", { class: "small muted" }, "臉框自動偵測：讀取中…"));
    api(`${base}/${projectId}/chapter/${chapter}/faces`).then((info) => {
      const run = async (body) => {
        try {
          const job = await api(`${base}/${projectId}/chapter/${chapter}/faces`, { body });
          toast("開始偵測臉框", "ok");
          if (typeof Panel !== "undefined" && Panel.attach) Panel.attach(job.id);
        } catch (error) { failIt(error); }
      };
      card.replaceChildren(...[
        h("strong", { class: "small" }, "臉框自動偵測"),
        info.ready
          ? h("span", { class: "small" }, info.total ? `已偵測 ${info.done}／${info.total} 張圖` : "這一章還沒有出圖")
          : h("span", { class: "small muted", title: info.reason },
            /pip install/.test(info.reason) ? "未啟用（沒裝 onnxruntime；滑鼠移到這裡看說明）" : "未啟用（還沒下載模型；滑鼠移到這裡看說明）"),
        info.ready && info.total ? h("button", { class: "sm", onclick: () => run({ picks_only: true }) }, "偵測選定的圖") : null,
        info.ready && info.total ? h("button", { class: "sm ghost", onclick: () => run({}) }, "偵測全部候選") : null,
        info.done ? h("span", { class: "small muted" }, "（偵測到的臉框畫實線；嵌字會優先避開）") : null,
      ].filter(Boolean));
    }).catch(() => card.remove());
    return card;
  }

  async function runJob(stages, force) {
    try {
      const job = await api(`${base}/${projectId}/job`, { body: { chapters: [chapter], stages, force: Boolean(force) } });
      toast(`${force ? "重跑" : "開始"}：${stages.map((s) => STAGE_LABEL[s] || s).join("、")}`, "ok");
      if (typeof Panel !== "undefined" && Panel.attach) Panel.attach(job.id);
    } catch (error) { failIt(error); }
  }

  /* 出圖：body 可以只帶 page（這一頁）或 panel＋page（這一格）；有 more＝再加 N 張（新 seed），沒有＝畫到候選張數（留空交給專案設定）。 */
  async function runRender(body, label) {
    try {
      const payload = { ...body };
      const candidates = Number(renderCandidates);
      if (!payload.more && Number.isInteger(candidates) && candidates > 0) payload.candidates = candidates;
      if (renderProfile) payload.profile = renderProfile;   // 出圖設定（出圖、補頁、補格、加畫都帶）：空＝專案設定
      if (renderPreset) payload.preset = renderPreset;
      const job = await api(`${base}/${projectId}/chapter/${chapter}/render`, { body: payload });
      toast(`已送 ComfyUI 出圖：${label || "整章"}`, "ok");
      if (typeof Panel !== "undefined" && Panel.attach) Panel.attach(job.id);
    } catch (error) { failIt(error); }
  }

  /* 組版＋嵌字：出圖之後要先有頁面圖，file?kind=pdf 才拿得到東西（F6）。 */
  async function runCompose() {
    try {
      const out = await api(`${base}/${projectId}/chapter/${chapter}/pages`, { body: {} });
      const pages = (out && out.pages) || [];
      const warnings = (out && out.warnings) || [];
      lastWarn = { chapter: chapter, warnings: warnings };
      toast(`組版完成：${pages.length} 頁`, "ok");
      if (warnings.length) toast(`組版有 ${warnings.length} 條提醒（列在下方）`, "warn");
      await show();
    } catch (error) { failIt(error); }
  }

  /* 字型等 t2c lettering 設定：存進專案自己的 settings.json（D12），不動 vendored default。 */
  async function saveSettings() {
    const value = (id) => { const node = document.getElementById(id); return node ? node.value : ""; };
    try {
      const out = await api(`${base}/${projectId}/settings`, { method: "PUT", body: { lettering: {
        dialogue_font: value("comic_font_dialogue_font"),
        shout_font: value("comic_font_shout_font"),
        narration_font: value("comic_font_narration_font"),
        sfx_font: value("comic_font_sfx_font"),
        vertical: Boolean(document.getElementById("comic_vertical") && document.getElementById("comic_vertical").checked),
        dialogue_pt: Number(value("comic_dialogue_pt")) || 9,
        narration_pt: Number(value("comic_narration_pt")) || 8.5,
      } } });
      toast("漫畫設定已存", "ok");
      const problems = out.problems || [];
      if (problems.length) toast(problems[0], "warn");
      await show();
    } catch (error) { failIt(error); }
  }

  ctx.view(h("h1", {}, "漫畫"), tabs, body);
  drawTabs();
  await show();
};

/* ---- 漫畫已移到 Manga Studio：轉移說明＋舊版開關（features.legacy_comic） ---- */
// 私有版顯示本機搬移指令與資料夾；公開版（tools/export_public.py 會把這行改成 "public"）只連到 MS 的 GitHub。
const COMIC_EDITION = "public";
const MS_GITHUB = "https://github.com/yamasoo/manga-studio";
const MS_MIGRATE_DOC = MS_GITHUB + "#從-t2vn-搬舊漫畫專案";

async function renderComicMove(ctx, st) {
  const bookId = ctx.params.id;
  ctx.crumbs([{ label: "書架", href: "#/" }, { label: bookId, href: `#/book/${bookId}` }, { label: "漫畫" }]);
  const comic = await FE.api(`/api/books/${bookId}/comic`).catch(() => ({ projects: [] }));
  const isPublic = COMIC_EDITION === "public";
  const legacy = Boolean((st.features || {}).legacy_comic);
  const msUrl = (st.suite || {}).ms_url || "";
  const worksDir = (st.paths || {}).works_dir || "";
  const projects = ((comic && comic.projects) || []).filter((p) => !p.broken);
  const copy = (text) => {
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(() => toast("已複製", "ok"), () => toast(text));
    else toast(text);
  };
  const link = (href, label, cls) => h("a", { class: cls || "btn", href, target: "_blank", rel: "noopener" }, label);

  // ---- 開頭：一句話＋按鈕
  const head = h("div", { class: "card stack" },
    h("h1", { style: "margin:0" }, "漫畫已移到 Manga Studio"),
    h("p", { style: "margin:0" }, "頁漫改編（分鏡、出圖、嵌字、組版輸出）改由 Manga Studio 負責，T2VN 專心做視覺小說。"),
    h("div", { class: "row wrap", style: "gap:8px" },
      msUrl ? h("a", { class: "btn btn-primary", href: msUrl + "/", target: "manga_studio", rel: "noopener" }, "開啟 Manga Studio ↗") : "",
      link(MS_GITHUB, "Manga Studio（GitHub）↗")));

  // ---- 怎麼做新的漫畫
  const howto = h("div", { class: "card stack" },
    h("h3", { style: "margin:0" }, "新的漫畫怎麼做"),
    h("ul", { class: "small", style: "margin:0" },
      h("li", {}, "在 Manga Studio 選「匯入小說（轉漫畫）→ 從 Novel Studio 匯入」，正文與角色視覺卡直接讀 Novel Studio 書庫。"),
      h("li", {}, "角色外觀以 Novel Studio 視覺卡為正本；T2VN 外觀卡與 Manga Studio 角色卡各自衍生，彼此不同步。"),
      h("li", {}, "Manga Studio 另外有漫畫翻譯嵌字與分鏡切格萃取。")));

  // ---- 舊專案搬移（沒有舊專案就只留一行）
  let migrate;
  if (!projects.length) {
    migrate = h("div", { class: "card" },
      h("div", { class: "small muted" }, "這本書在 T2VN 裡沒有舊漫畫專案，不用搬移。"));
  } else {
    const list = h("table", {},
      h("thead", {}, h("tr", {}, ["舊專案", "搬到 MS 後的 ID"].concat(isPublic ? [] : ["T2VN 資料夾", ""]).map((label) => h("th", {}, label)))),
      h("tbody", {}, projects.map((p) => {
        const folder = [worksDir, bookId, "comic", p.project_id].join(worksDir.includes("\\") ? "\\" : "/");
        return h("tr", {},
          h("td", {}, h("strong", {}, p.title || p.project_id)),
          h("td", { class: "mono small" }, `${bookId}-${p.project_id}`),
          isPublic ? "" : h("td", { class: "mono small" }, folder),
          isPublic ? "" : h("td", {}, h("button", { class: "sm", onclick: () => copy(folder) }, "複製路徑")));
      })));
    const steps = isPublic
      ? h("p", { class: "small", style: "margin:0" },
        "用 Manga Studio 附的搬移工具 ", h("code", {}, "tools/import_t2vn_comics.py"),
        " 整份複製過去（含選圖、嵌字、劇本與分鏡），T2VN 的原資料夾不會被改動。用法見 ",
        link(MS_MIGRATE_DOC, "Manga Studio 的說明 ↗", ""), "。")
      : (() => {
        const cmd = (dry) => `cd /d <manga-studio>\n.venv\\Scripts\\python.exe tools\\import_t2vn_comics.py "${worksDir || "<works_dir>"}" --book ${bookId}` + (dry ? " --dry-run" : "");
        const box = (text) => h("div", { class: "row", style: "align-items:flex-start;gap:8px" },
          h("pre", { class: "small", style: "white-space:pre-wrap;flex:1;margin:0" }, text),
          h("button", { class: "sm", onclick: () => copy(text) }, "複製"));
        return h("div", { class: "stack" },
          h("div", { class: "small" }, "① 先試跑，只列出會搬哪些："), box(cmd(true)),
          h("div", { class: "small" }, "② 確認後正式搬："), box(cmd(false)),
          h("div", { class: "small" }, "③ 到 Manga Studio 打開搬過去的專案，檢查選圖、嵌字與頁面。"));
      })();
    migrate = h("div", { class: "card stack" },
      h("h3", { style: "margin:0" }, `這本書有 ${projects.length} 個舊漫畫專案`),
      list,
      steps,
      h("div", { class: "small muted" }, "搬移是整份複製、可以重跑（已搬過的會略過）；搬完後兩邊各是一份，改一邊不影響另一邊。舊資料夾要不要刪由你決定。"));
  }

  // ---- 舊版開關
  const toggleBtn = h("button", { class: legacy ? "" : "primary" }, legacy ? "關閉舊版漫畫" : "一鍵啟用舊版漫畫");
  toggleBtn.onclick = async () => {
    const turnOn = !legacy;
    if (turnOn && !(await FE.confirm("在 T2VN 重新打開舊版漫畫分頁？\n\n搬到 Manga Studio 的專案是另一份副本，兩邊各改各的、不會同步。", { ok: "啟用" }))) return;
    toggleBtn.disabled = true;
    try {
      await FE.api("/api/settings", { method: "PUT", body: { features: { legacy_comic: turnOn } } });
      toast(turnOn ? "已啟用舊版漫畫" : "已關閉舊版漫畫", "ok");
      location.hash = turnOn ? `#/book/${bookId}/comic?tab=project` : `#/book/${bookId}/comic`;
      location.reload();
    } catch (error) {
      toggleBtn.disabled = false;
      fail(error);
    }
  };
  const toggle = h("div", { class: "card stack" },
    h("h3", { style: "margin:0" }, "仍要在 T2VN 用舊版漫畫"),
    h("p", { class: "small", style: "margin:0" }, legacy
      ? "目前已啟用：左導覽有完整的漫畫分頁，匯入書時可順便建漫畫專案，同步視覺卡時也會更新漫畫角色卡。"
      : "目前關閉。啟用後左導覽回到完整的漫畫分頁，匯入書時可順便建漫畫專案，同步視覺卡時也會更新漫畫角色卡。"),
    h("div", { class: "row wrap", style: "gap:8px;align-items:center" }, toggleBtn,
      h("span", { class: "small muted" }, "也可以在「設定 → 一般與路徑 → 漫畫（舊版）」切換。舊版之後可能移除。")));

  ctx.view(head, howto, migrate, toggle);
}

FE.PAGES["book/:id/comic"] = async (ctx) => {
  const st = await FE.api("/api/settings").catch(() => ({}));
  if ((st.features || {}).legacy_comic) return legacyComicPage(ctx);
  return renderComicMove(ctx, st);
};

FE.PAGES["book/:id/comic-move"] = async (ctx) => {
  const st = await FE.api("/api/settings").catch(() => ({}));
  return renderComicMove(ctx, st);
};
