/* 外殼設定：頂列、左導覽、右側任務面板。載入順序：core → globals → jobs → shell → shared → 頁面 → 本檔。 */
"use strict";

(function () {
  const nameCache = new Map();

  async function bookName(bookId) {
    if (!nameCache.has(bookId)) {
      try {
        const data = await FE.api(`/api/books/${bookId}/chapters`);
        nameCache.set(bookId, (data.book.display_name || {})[data.book.lang] || bookId);
      } catch (_) {
        nameCache.set(bookId, bookId);
      }
    }
    return nameCache.get(bookId);
  }

  // 設定只抓一次：頂列連結（suite）與舊版漫畫開關（features.legacy_comic）都用它；改開關後頁面會重新載入。
  const settingsReady = FE.api("/api/settings").then((st) => {
    window.T2VN_FEATURES = (st && st.features) || {};
    return st || {};
  }).catch(() => {
    window.T2VN_FEATURES = {};
    return {};
  });

  // 舊版漫畫（features.legacy_comic 開啟時才出現在左導覽）
  const COMIC_TABS = [
    ["project", "專案與設定"],
    ["layouts", "分鏡版型"],
    ["chapter", "章節與劇本"],
    ["storyboard", "分鏡"],
    ["render", "出圖"],
    ["letters", "嵌字"],
    ["pages", "頁面與輸出"],
  ];

  function comicNav(base, legacy) {
    if (!legacy) {
      return [
        { group: "漫畫（Comic）" },
        { label: "已移到 Manga Studio", href: `${base}/comic`, page: ["book/:id/comic", "book/:id/comic-move"] },
      ];
    }
    return [
      { group: "漫畫（舊版，建議改用 MS）" },
      { label: "轉移到 Manga Studio", href: `${base}/comic-move`, page: "book/:id/comic-move" },
      ...COMIC_TABS.map(([key, label]) => ({
        label,
        href: `${base}/comic?tab=${key}`,
        active: (r) => {
          if (r.page !== "book/:id/comic") return false;
          const cur = (r.query && r.query.tab) || (r.args && r.args[0]) || FE.store.get("comic_tab", "project") || "project";
          return cur === key;
        },
      })),
    ];
  }

  async function navItems(route) {
    const parts = route.parts || [];
    const bookId = parts[0] === "book" ? parts[1] : null;
    const items = [{ group: "書架" }, { label: "書架", href: "#/", page: "home" }];
    if (bookId) {
      const title = await bookName(bookId);
      const base = "#/book/" + bookId;
      const st = await settingsReady;
      const legacy = Boolean(((st && st.features) || {}).legacy_comic);
      items.push(
        { group: `${title} · 共用資源` },
        { label: "總覽", href: `${base}/overview`, page: "book/:id/overview" },
        { label: "角色與外觀", href: `${base}/appearance`, page: ["book/:id/appearance", "book/:id/cast"] },
        { label: "地點與設定集", href: `${base}/bible`, page: "book/:id/bible" },

        { group: "視覺小說（VN）" },
        { label: "章節與校對", href: base, page: ["book/:id", "book/:id/ch/:n"] },
        { label: "素材與畫風", href: `${base}/assets`, page: "book/:id/assets" },
        { label: "音樂", href: `${base}/audio`, page: "book/:id/audio" },
        { label: "語音", href: `${base}/voice`, page: "book/:id/voice" },
        { label: "匯出 Ren'Py", href: `${base}/export`, page: "book/:id/export" },

        ...comicNav(base, legacy)
      );
    }
    // 視覺實驗室：不屬於任何作品，書架與系統之間永遠看得到。立繪（眼口）要用作品裡的立繪，所以連到最近開的那一本。
    if (bookId) FE.store.set("lab_book", bookId);
    const labBook = bookId || FE.store.get("lab_book", "");
    items.push(
      { group: "視覺實驗室" },
      { label: labBook ? "立繪 · 眼口" : "立繪 · 眼口（先開一本作品）", href: labBook ? `#/book/${labBook}/lab` : "#/", page: "book/:id/lab" },
      { label: "單圖動態場景", href: "#/lab/single", page: "lab/single" },
      { label: "圖文差分 AVG", href: "#/lab/avg", page: ["lab/avg", "book/:id/avg"] },
      { label: "短篇小說匯入", href: "#/lab/short", page: "lab/short" },
    );
    items.push({ group: "系統" });
    if (bookId) {
      items.push({ label: "任務紀錄", href: `#/book/${bookId}/jobs`, page: "book/:id/jobs" });
    }
    items.push({ label: "設定", href: "#/settings", page: "settings" });
    return items;
  }

  /* ---- 右側面板：上面是執行者下拉，下面是 fekit 的任務面板 ---- */
  const Executors = (function () {
    const node = h("select", { title: "下一個任務要用的 AI", onchange: (event) => FE.store.set("executor", event.target.value) });
    async function reload() {
      try {
        const state = await FE.api("/api/settings");
        const choices = state.executors.choices;
        const saved = FE.store.get("executor", "");
        node.replaceChildren(
          h("option", { value: "" }, `預設執行者（${state.executors.default}）`),
          ...choices.map((c) => h("option", { value: c.id, selected: c.id === saved }, c.name || c.id)));
        if (saved && !choices.some((c) => c.id === saved)) FE.store.remove("executor");
      } catch (_) {
        node.replaceChildren(h("option", { value: "" }, "預設執行者"));
      }
    }
    return { node, value: () => node.value || "", reload };
  })();
  window.Executors = Executors;

  let panel = null;

  function mountPanel(el, shell) {
    const head = h("div", { class: "row", style: "padding:0 0 var(--sp-2)" },
      h("span", { class: "small muted" }, "執行者"), Executors.node);
    const body = h("div", { style: "flex:1;min-height:0;display:flex;flex-direction:column" });
    el.append(h("div", { class: "stack", style: "height:100%" }, head, body));
    Executors.reload().catch(FE.fail);

    panel = FE.jobs.panel({
      root: body,
      base: "/api/fe-jobs",
      kinds: KIND_LABEL,
      phases: {
        starting: "準備中", waiting: "已送出，等待模型開始回應", streaming: "模型輸出中",
        thinking: "模型思考中", checking: "檢查輸出是否符合規則", repair: "輸出有問題，請模型修正",
        idle: "待命",
      },
      empty: "目前沒有任務。到「章節」勾選章節後按「AI 標註」，模型輸出會在這裡即時顯示。",
      onreveal: () => shell.toggle("panel", true),
      onchange: (job) => shell.badge("panel",
        !job ? null
          : job.status === "running" || job.status === "queued" ? "busy"
          : job.status === "done" ? "ok"
          : job.status === "error" ? "err" : "warn"),
      onend: (job) => {
        if (job.status !== "done" || FE.dirty.is()) return;
        const now = FE.current();
        if (now && (now.page === "book/:id" || now.page === "book/:id/cast")) FE.route();
      },
    });
    window.Panel = panel;
    panel.resume().catch(FE.fail);
  }

  const suiteLink = h("a", {
    class: "chip",
    href: "#",
    target: "t2x_portal",
    rel: "noopener",
    hidden: true,
    title: "回到 t2x-suite 跨管線總覽 Portal",
  }, "Portal ↗");
  const nsLink = h("a", {
    class: "chip",
    href: "#",
    target: "novel_studio",
    rel: "noopener",
    hidden: true,
    title: "回到 Novel Studio 編輯原著與設定集",
  }, "Novel Studio ↗");
  const msLink = h("a", {
    class: "chip",
    href: "#",
    target: "manga_studio",
    rel: "noopener",
    hidden: true,
    title: "到 Manga Studio 做漫畫（漫畫功能已從 T2VN 移出）",
  }, "Manga Studio ↗");
  if (window.T2Themes) T2Themes.init();
  const themeBtn = window.T2Themes ? T2Themes.button("chip") : "";

  /* ---- 頂列本機模型／GPU VRAM／ComfyUI 狀態（比照 NS/MS） ---- */
  const rtPill = h("button", {
    type: "button", class: "chip", title: "本機推論模型與 GPU VRAM 狀態（點擊前往設定）",
    onclick: () => { FE.store.set("settings_tab", "ai"); FE.go("#/settings"); },
  }, "○ 本機引擎");
  const comfyPill = h("button", {
    type: "button", class: "chip", hidden: true, title: "ComfyUI 連線狀態（點擊前往 ComfyUI 設定）",
    onclick: () => { FE.store.set("settings_tab", "comfy"); FE.go("#/settings"); },
  }, "● ComfyUI");
  const freeVramBtn = h("button", {
    type: "button", class: "chip", hidden: true, title: "優先停止本機 LLM（llama / Basalt）釋放顯存，並同步清 ComfyUI 快取",
    onclick: async () => {
      try {
        const r = await FE.api("/api/runtime/vram/release", { method: "POST", body: {} });
        FE.toast(r.message || "已釋放 VRAM", r.ok ? "ok" : "warn");
        setTimeout(() => refreshRuntime(true), 800);
      } catch (e) { FE.fail(e); }
    },
  }, "釋放 VRAM");

  async function refreshRuntime(force = false) {
    try {
      const st = await FE.api(`/api/runtime/status${force ? "?force=true" : ""}`);
      const ll = st.llama || {};
      const g0 = ((st.gpu && st.gpu.gpus) || [])[0] || null;
      const vramTxt = g0 ? ` · ${g0.vram_used_gb}/${g0.vram_total_gb}G` : "";
      if (ll.ready) {
        const name = String(ll.loaded_model || "已連線").replace(/\.(gguf|basalt)$/i, "");
        const shortName = name.length > 20 ? name.slice(0, 20) + "…" : name;
        rtPill.textContent = `● ${shortName}${vramTxt}`;
        rtPill.className = "chip chip-ok";
        rtPill.title = `本機 LLM 執行中：${ll.loaded_model || ""}（${ll.base_url || ""}）${g0 ? ` · ${g0.name} ${g0.util_pct}%` : ""}`;
      } else {
        rtPill.textContent = g0 ? `○ 本機待機${vramTxt}` : "○ 本機引擎";
        rtPill.className = "chip";
        rtPill.title = g0 ? `${g0.name} · VRAM ${g0.vram_used_gb}/${g0.vram_total_gb}G（點擊前往 AI 設定）` : "點擊前往 AI 設定";
      }
      const cf = st.comfyui || {};
      comfyPill.hidden = !cf.ready;
      freeVramBtn.hidden = !(ll.ready || cf.ready);
      if (cf.ready) {
        comfyPill.className = "chip chip-info";
        comfyPill.textContent = cf.vram_total_gb ? `● ComfyUI` : "● ComfyUI";
        comfyPill.title = `ComfyUI 執行中（${cf.base_url}）`;
      }
    } catch (_) {}
  }
  window.T2VNRuntime = { refresh: refreshRuntime };
  refreshRuntime();
  setInterval(() => { if (!document.hidden) refreshRuntime(); }, 15000);

  const chip = h("a", { class: "chip", href: "#/settings", "data-llm-chip": "", title: "AI 設定" }, "AI");
  const topSlot = h("div", { class: "row", style: "gap:6px;align-items:center" }, rtPill, comfyPill, freeVramBtn, themeBtn, suiteLink, nsLink, msLink, chip);

  const T2VN_REPO = "yamasoo/text_2_visual_novel";
  const repoUrl = `https://github.com/${T2VN_REPO}`;
  const navFoot = h("div", { class: "nav-foot-links" },
    h("a", { href: `${repoUrl}#readme`, target: "_blank", rel: "noopener", title: "使用說明（README）" }, "? ", h("span", {}, "說明")),
    h("a", { href: repoUrl, target: "_blank", rel: "noopener", title: "GitHub 專案" }, "GitHub"),
    h("a", { href: `${repoUrl}/issues/new`, target: "_blank", rel: "noopener", title: "回報問題" }, "回報問題"),
    window.T2VNUpdate ? T2VNUpdate.badgeButton() : null);

  settingsReady.then((st) => {
    const suite = (st && st.suite) || {};
    if (suite.suite_url) {
      suiteLink.href = suite.suite_url + "/";
      suiteLink.hidden = false;
    }
    if (suite.ns_url) {
      nsLink.href = suite.ns_url + "/";
      nsLink.hidden = false;
    }
    if (suite.ms_url) {
      msLink.href = suite.ms_url + "/";
      msLink.hidden = false;
    }
    const upd = (st && st.updates) || {};
    if (window.T2VNUpdate && upd.auto_check !== false) {
      T2VNUpdate.check(false, { silent: true, channel: upd.channel || "stable" });
    }
  }).catch(() => {});

  FE.shell.mount({
    brand: { label: "視覺小說工作台", mark: "幕" },
    nav: navItems,
    panel: mountPanel,
    panel_label: "AI",
    slots: { top: topSlot, nav_foot: navFoot },
    sizes: { nav: { width: 190 }, panel: { max: 720, width: 380 } },
  });

  refreshChip();
})();
