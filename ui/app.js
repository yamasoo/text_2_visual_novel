"use strict";
/* 視覺小說工作台：單檔 vanilla JS，不需要建置。資料一律用 textContent 寫入（不拼 innerHTML）。 */

/* ---------------------------------------------------------------- 書架與匯入 */

FE.PAGES.home = async (ctx) => {
  ctx.crumbs([{ label: "書架" }]);
  const [state, data] = await Promise.all([
    FE.api("/api/state", { signal: ctx.signal }),
    FE.api("/api/books", { signal: ctx.signal }),
  ]);
  const srcHint = (ctx.query && ctx.query.source) ? String(ctx.query.source).trim() : "";
  if (srcHint) {
    const existing = (data.books || []).find((b) => b.source_dir === srcHint || b.book_id === srcHint);
    if (existing) {
      FE.go(`#/book/${encodeURIComponent(existing.book_id)}`);
      return;
    }
  }
  const shelf = h("div", { class: "shelf" }, data.books.map((b) => {
    const pct = b.chapters ? Math.round((100 * b.reviewed) / b.chapters) : 0;
    return h("a", { class: "card book", href: `#/book/${b.book_id}` },
      h("div", { class: "row" }, h("strong", { class: "grow" }, b.display_name), badge(b.source_kind === "library" ? "書庫" : "匯入", "info")),
      h("div", { class: "muted small" }, `${b.book_id} · ${b.chapters} 章 · 已標註 ${b.annotated} · 已校對 ${b.reviewed}`),
      h("div", { class: "bar" }, h("i", { style: `width:${pct}%` })));
  }));
  ctx.view(h("h1", {}, "書架"), data.books.length ? shelf : h("p", { class: "muted" }, "還沒有書。從下面匯入第一本。"),
    importPanel(data, state));
  if (srcHint) {
    const candidate = (data.library || []).find((entry) => entry.dir_name === srcHint);
    if (candidate) importLibrary(candidate);
  }
};

function importPanel(data, state) {
  const box = h("div", { class: "card" });
  const tabs = [["library", "從書庫（novel-studio）"], ["file", "TXT／EPUB／MD／DOCX"], ["paste", "貼上文字"]];
  let active = "library";
  const body = h("div", {});
  const tabBar = h("div", { class: "tabs" });
  function draw() {
    tabBar.replaceChildren(...tabs.map(([k, label]) => h("div", { class: tabClass(k === active), onclick: () => { active = k; draw(); } }, label)));
    body.replaceChildren(active === "library" ? libraryTab(data, state) : fileTab(active === "paste"));
  }
  box.append(h("h2", { style: "margin-top:0" }, "匯入新書"), tabBar, body);
  draw();
  return box;
}

function libraryTab(data, state) {
  if (!state.library_exists) return h("p", { class: "muted" }, `找不到書庫資料夾：${state.library}（請檢查 config.yaml 的 book_library.path）`);
  if (!data.library.length) return h("p", { class: "muted" }, `書庫 ${state.library} 裡沒有尚未匯入的書。書庫是唯讀的，只會讀取，不會修改。`);
  return h("table", {}, h("tbody", {}, data.library.map((entry) => h("tr", {},
    h("td", {},
      h("strong", {}, entry.title || entry.dir_name),
      entry.title && entry.title !== entry.dir_name ? h("span", { class: "muted small", style: "margin-left:6px" }, entry.dir_name) : "",
      entry.layout === "v3" ? h("span", { style: "margin-left:6px" }, badge("v3", "info")) : ""),
    h("td", { class: "muted small" },
      `${entry.chapters} 章` + (entry.visual_cards ? ` · 視覺卡 ${entry.visual_cards} 張` : "")),
    h("td", {}, h("button", { class: "primary sm", onclick: () => importLibrary(entry) }, "匯入…"))))));
}

function importLibrary(entry) {
  const nameInput = h("input", { value: entry.title || entry.dir_name, style: "width:100%", "data-autofocus": "" });
  const idInput = h("input", { value: entry.suggested_id || "", placeholder: "留空自動產生", style: "width:100%" });
  // 舊版漫畫（設定開了 features.legacy_comic 才出現）；平常漫畫在 Manga Studio
  const legacyComic = Boolean((window.T2VN_FEATURES || {}).legacy_comic);
  const initComicBox = h("input", { type: "checkbox", checked: FE.store.get("import_init_comic", false) });
  initComicBox.onchange = () => FE.store.set("import_init_comic", initComicBox.checked);
  const run = async (close, goComic) => {
    const id = idInput.value.trim();
    if (id && !/^[a-z][a-z0-9_]{1,30}$/.test(id)) {
      return toast("內部 ID 只能用小寫英文、數字、底線，並以英文字母開頭（2–31 字）；或直接留空自動產生", "bad");
    }
    close();
    try {
      const r = await FE.api("/api/import/library", {
        body: {
          dir_name: entry.dir_name,
          book_id: id,
          display_name: nameInput.value.trim() || entry.title || entry.dir_name,
          lang: entry.lang || "",
          init_comic: legacyComic && (goComic || initComicBox.checked),
        },
      });
      const vc = r.visual_cards && r.visual_cards.created ? r.visual_cards.created.length : 0;
      toast("匯入完成" + (vc ? `（已帶入 ${vc} 張視覺卡）` : "") + (r.comic_project ? "（已建立舊版漫畫專案）" : ""), "ok");
      FE.go(goComic && legacyComic ? `#/book/${encodeURIComponent(r.book_id)}/comic` : `#/book/${encodeURIComponent(r.book_id)}`);
    } catch (error) { fail(error); }
  };

  FE.modal({
    title: "匯入書庫書籍",
    body: h("div", { class: "stack" },
      h("div", {}, h("div", { class: "small muted" }, "顯示書名"), nameInput),
      legacyComic ? h("label", { class: "row small", style: "align-items:center;gap:6px" }, initComicBox, "同時建立舊版漫畫專案（建議改到 Manga Studio 做漫畫）") : "",
      h("details", {},
        h("summary", { class: "small muted", style: "cursor:pointer" }, `進階：自訂內部 ID（預設 ${entry.suggested_id || "自動產生"}）`),
        h("div", { style: "margin-top:6px" }, idInput, h("div", { class: "small muted" }, "一般不需要修改；留空會自動產生不重複的英文 ID。")))),
    foot: (close) => [
      h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"),
      legacyComic ? h("button", { class: "btn", type: "button", onclick: () => run(close, true) }, "匯入並前往舊版漫畫") : "",
      h("button", { class: "btn btn-primary", type: "button", onclick: () => run(close, false) }, "匯入"),
    ],
  });
}

function fileTab(pasteOnly) {
  const form = { files: [], paths: [], text: "", opts: { lang: "zh-TW", convert: false, mode: "auto", numbering: "auto" } };
  const result = h("div", {});
  const names = h("div", { class: "muted small" });
  const fileInput = h("input", { type: "file", multiple: true, accept: ".txt,.md,.markdown,.docx,.epub", onchange: async (e) => {
    form.files = [];
    for (const f of e.target.files) form.files.push({ name: f.name, data: await fileToBase64(f) });
    showNames();
  } });
  const pathInput = h("input", { placeholder: "本機檔案路徑，例如 C:\\Users\\me\\Documents\\book.epub", style: "width:min(520px,100%)" });
  const textInput = h("textarea", { rows: 8, placeholder: "把整本或幾章的文字貼在這裡（章節標題用「第一章」「第1章」「Chapter 1」等寫法會自動拆章）", oninput: (e) => { form.text = e.target.value; } });
  function showNames() { names.textContent = [...form.files.map((f) => f.name), ...form.paths].join("、"); }
  const source = pasteOnly ? [textInput] : [
    h("div", { class: "row" }, h("span", { class: "muted" }, "選擇檔案："), fileInput),
    h("div", { class: "row", style: "margin-top:6px" }, h("span", { class: "muted" }, "或本機路徑："), pathInput,
      h("button", { onclick: () => { if (pathInput.value.trim()) { form.paths.push(pathInput.value.trim()); pathInput.value = ""; showNames(); } } }, "加入"),
      h("button", { onclick: () => browseFiles((p) => { form.paths.push(p); showNames(); }) }, "瀏覽…")), names];
  const opts = h("div", { class: "row", style: "margin:10px 0" },
    h("label", {}, "語言 ", select([["zh-TW", "繁體中文"], ["en", "English"], ["ja", "日本語"]], "zh-TW", (v) => { form.opts.lang = v; })),
    h("label", {}, "拆章方式 ", select([["auto", "自動"], ["chapter", "只認「第X章」"], ["markdown", "只認 # 標題"], ["spine", "EPUB：每個檔一章"]], "auto", (v) => { form.opts.mode = v; })),
    h("label", {}, "編號 ", select([["auto", "沿用標題（不連續就重編）"], ["sequential", "依順序重編"]], "auto", (v) => { form.opts.numbering = v; })),
    h("label", {}, h("input", { type: "checkbox", onchange: (e) => { form.opts.convert = e.target.checked; } }), " 簡體轉台灣繁體"),
    h("label", {}, h("input", { type: "checkbox", onchange: (e) => { form.opts.preface_as_chapter = e.target.checked; } }), " 開頭的文字當一章"),
    h("button", { class: "primary", onclick: preview }, "預覽拆章"));
  async function preview() {
    try {
      const data = await api("/api/import/preview", { body: { files: form.files, paths: form.paths, text: form.text, opts: form.opts } });
      result.replaceChildren(previewTable(data, form));
    } catch (error) { fail(error); }
  }
  return h("div", {}, ...source, opts, result);
}

function previewTable(data, form) {
  const skip = new Set(), titles = {};
  const firstSrc = (data.sources && data.sources[0] && data.sources[0].name) ? data.sources[0].name.replace(/\.[^.]+$/, "") : "";
  const nameInput = h("input", { value: firstSrc, placeholder: "書名（可中文）", style: "width:200px" });
  const bookId = h("input", { placeholder: "內部 ID（留空自動產生）", pattern: "[a-z][a-z0-9_]{1,30}", style: "width:180px" });
  const legacyComic = Boolean((window.T2VN_FEATURES || {}).legacy_comic);
  const initComicBox = h("input", { type: "checkbox", checked: FE.store.get("import_init_comic", false) });
  initComicBox.onchange = () => FE.store.set("import_init_comic", initComicBox.checked);
  const rows = data.chapters.map((c) => h("tr", {},
    h("td", {}, h("input", { type: "checkbox", checked: true, onchange: (e) => { e.target.checked ? skip.delete(c.no) : skip.add(c.no); } })),
    h("td", {}, c.no),
    h("td", {}, h("input", { value: c.title, style: "width:200px", oninput: (e) => { titles[c.no] = e.target.value; } })),
    h("td", {}, c.chars),
    h("td", {}, c.flags.map((f) => badge(f, "warn"))),
    h("td", { class: "muted small" }, c.head)));
  const commit = async (goComic) => {
    const id = bookId.value.trim();
    if (id && !/^[a-z][a-z0-9_]{1,30}$/.test(id)) return toast("內部 ID 只能用小寫英文、數字、底線，並以英文字母開頭（2–31 字）；或留空自動產生", "bad");
    try {
      const r = await api("/api/import/commit", {
        body: {
          files: form.files, paths: form.paths, text: form.text,
          book_id: id, display_name: nameInput.value.trim() || id,
          init_comic: legacyComic && (goComic || initComicBox.checked),
          opts: { ...form.opts, skip: [...skip], titles },
        },
      });
      toast("匯入完成" + (r.comic_project ? "（已建立舊版漫畫專案）" : ""), "ok");
      FE.go(goComic && legacyComic ? `#/book/${r.book_id}/comic` : `#/book/${r.book_id}`);
    } catch (error) { fail(error); }
  };
  return h("div", {},
    data.warnings.map((w) => h("div", { class: chipClass("warn"), style: "display:block;margin:4px 0;white-space:normal" }, w)),
    h("div", { style: "max-height:300px;overflow:auto;margin:8px 0" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "匯入"), h("th", {}, "章號"), h("th", {}, "章名"), h("th", {}, "字數"), h("th", {}, "提醒"), h("th", {}, "開頭"))), h("tbody", {}, rows))),
    h("div", { class: "row" },
      nameInput,
      bookId,
      legacyComic ? h("label", { class: "row small", style: "align-items:center;gap:4px" }, initComicBox, "同時建立舊版漫畫專案") : "",
      h("button", { class: "primary", onclick: () => commit(false) }, `匯入 ${data.chapters.length} 章`),
      legacyComic ? h("button", { onclick: () => commit(true) }, "匯入並前往舊版漫畫") : ""));
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

/* ---------------------------------------------------------------- 書：章節、角色、任務 */

FE.PAGES["book/:id"] = async (ctx) => viewBook(ctx.params.id, "chapters", ctx);
FE.PAGES["book/:id/cast"] = async (ctx) => viewBook(ctx.params.id, "cast", ctx);

async function viewBook(bookId, tab, ctx) {
  const data = await FE.api(`/api/books/${bookId}/chapters`, { signal: ctx.signal });
  const lang = data.book.lang;
  const name = (data.book.display_name || {})[lang] || bookId;
  ctx.crumbs([{ label: "書架", href: "#/" }, { label: name }]);
  const selected = new Set();
  const force = h("input", { type: "checkbox" });

  const checks = [];
  const rows = data.chapters.map((c) => {
    const [stateLabel, stateKind] = STATE_LABEL[c.scenes_state];
    const [outlineLabel, outlineKind] = OUTLINE_LABEL[c.outline];
    const box = h("input", { type: "checkbox", onchange: (e) => { e.target.checked ? selected.add(c.chapter_no) : selected.delete(c.chapter_no); } });
    checks.push([c.chapter_no, box]);
    return h("tr", {}, h("td", {}, box), h("td", {}, c.chapter_no), h("td", {}, h("a", { href: `#/book/${bookId}/ch/${c.chapter_no}` }, c.title)),
      h("td", {}, c.char_count), h("td", {}, badge(outlineLabel, outlineKind)), h("td", {}, badge(stateLabel, stateKind)),
      h("td", {}, c.scene_count || ""), h("td", {}, h("a", { href: `#/book/${bookId}/ch/${c.chapter_no}` }, c.scenes_state === "none" ? "開啟" : "校對")));
  });
  const pickAll = h("input", { type: "checkbox", onchange: (e) => checks.forEach(([n, box]) => { box.checked = e.target.checked; e.target.checked ? selected.add(n) : selected.delete(n); }) });

  async function runJob(kind) {
    if (!selected.size) return toast("先勾選要處理的章節", "bad");
    try {
      const body = { kind, chapters: [...selected], force: force.checked };
      const executor = Executors.value();
      if (executor) body.executor = executor;
      const started = await FE.api(`/api/books/${bookId}/jobs`, { body });
      Panel.attach(started.id);
    } catch (error) { fail(error); }
  }
  async function buildProto() {
    try {
      const built = await api(`/api/books/${bookId}/prototype`, { body: { chapters: [...selected] } });
      toast(`原型已建好：${built.scenes} 場、${built.lines} 句` + (built.style_added.length ? `（新增 ${built.style_added.length} 個地點／時段到 style.json）` : ""));
      window.open(`/api/books/${bookId}/prototype/index.html`, "_blank");
    } catch (error) { fail(error); }
  }

  async function syncLibraryChapters() {
    try {
      const diff = await FE.api(`/api/books/${bookId}/chapters/sync-library`);
      if (!diff.has_library) return toast("這本書沒有對應的書庫資料夾", "bad");
      if (!diff.added.length && !diff.modified.length) {
        return toast(`書庫章節已是最新（共 ${diff.unchanged} 章）`, "ok");
      }
      const includeMod = h("input", { type: "checkbox", checked: false });
      const parts = [];
      if (diff.added.length) {
        const list = diff.added.map((c) => `第 ${c.chapter_no} 章 ${c.title}`).slice(0, 8).join("、")
          + (diff.added.length > 8 ? `…（共 ${diff.added.length} 章）` : "");
        parts.push(h("div", {}, h("strong", {}, `新增 ${diff.added.length} 章：`), list));
      }
      if (diff.modified.length) {
        const list = diff.modified.map((c) => `第 ${c.chapter_no} 章` + (c.has_scenes ? "（已有劇本）" : "")).slice(0, 8).join("、")
          + (diff.modified.length > 8 ? `…（共 ${diff.modified.length} 章）` : "");
        parts.push(
          h("div", {}, h("strong", {}, `原稿已修訂 ${diff.modified.length} 章：`), list),
          h("label", { class: "row small", style: "align-items:center;gap:6px" },
            includeMod, "一併更新原稿已修訂的舊章（僅更新正文段落，不動既有 VN 劇本）")
        );
      }
      FE.modal({
        title: "從 Novel Studio 書庫同步章節",
        body: h("div", { class: "stack" }, ...parts),
        foot: (close) => [
          h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"),
          h("button", {
            class: "btn btn-primary",
            type: "button",
            onclick: async () => {
              close();
              try {
                const r = await FE.api(`/api/books/${bookId}/chapters/sync-library`, {
                  method: "POST",
                  body: { include_modified: includeMod.checked },
                });
                const msg = `同步完成：新增 ${r.added.length} 章` + (r.updated.length ? `、更新 ${r.updated.length} 章` : "");
                toast(msg, "ok");
                if (r.added.length || r.updated.length) FE.route();
              } catch (err) { fail(err); }
            },
          }, "開始同步"),
        ],
      });
    } catch (error) { fail(error); }
  }
  const hasLibrary = data.book && data.book.source && data.book.source.kind === "library";

  const chapterPane = h("div", {},
    h("div", { class: "card" },
      h("div", { class: "row" },
        h("button", { title: "讀正文建立各章章綱與角色表", onclick: () => runJob("extract") }, "抽取章綱與角色"),
        h("button", { class: "primary", title: "把小說正文拆成視覺小說的場、旁白、台詞、說話者、表情、背景地點與 BGM（寫入 scenes/）", onclick: () => runJob("annotate") }, "AI 標註（轉 VN 劇本）"),
        h("label", { class: "small" }, force, " 覆蓋已有結果"),
        h("span", { class: "grow" }),
        hasLibrary ? h("button", { title: "唯讀檢查書庫是否有續寫的新章節，安全增量匯入（不動已校對劇本）", onclick: syncLibraryChapters }, "同步書庫新章") : "",
        h("button", { onclick: buildProto }, "建立可玩原型（勾選章；不勾＝全部）")),
      h("div", { class: "small muted", style: "margin-top:8px" },
        "流程：① 抽取章綱與角色（建立章綱與角色表）→ ② AI 標註（將正文拆成 VN 場景、說話者、表情、背景地點與 BGM）→ ③ 逐章校對 → ④ 建立原型或到「素材與畫風」生圖。")),
    h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, pickAll), h("th", {}, "章"), h("th", {}, "章名"), h("th", {}, "字數"), h("th", {}, "章綱"), h("th", {}, "標註"), h("th", {}, "場數"), h("th", {}))), h("tbody", {}, rows)));
  const tabs = h("div", { class: "tabs" },
    h("a", { class: tabClass(tab === "chapters"), href: `#/book/${bookId}` }, "章節"),
    h("a", { class: tabClass(tab === "cast"), href: `#/book/${bookId}/cast` }, "角色表"));
  ctx.view(h("h1", {}, name), tabs, tab === "cast" ? await castPane(bookId, lang, ctx) : chapterPane);
}

async function castPane(bookId, lang, ctx) {
  const doc = await FE.api(`/api/books/${bookId}/cast`, { signal: ctx.signal });
  const chars = doc.characters;
  const body = h("tbody", {});
  function draw() {
    body.replaceChildren(...Object.entries(chars).map(([id, c]) => {
      const isPlayer = c.role === "player";
      return h("tr", {},
        h("td", { class: "small" }, id),
        h("td", {}, h("input", { value: c.names[lang] || "", oninput: (e) => { c.names[lang] = e.target.value; } })),
        h("td", {}, h("input", { value: (c.aliases || []).join("、"), oninput: (e) => { c.aliases = e.target.value.split(/[、,，]/).map((s) => s.trim()).filter(Boolean); } })),
        h("td", {}, isPlayer ? "內心獨白" : select(ROLES, c.role, (v) => { c.role = v; })),
        h("td", {}, isPlayer ? "" : h("input", { type: "number", min: 0, max: 360, value: c.hue ?? 0, style: "width:64px", oninput: (e) => { c.hue = Number(e.target.value); } })),
        h("td", {}, isPlayer ? "" : select(SHAPES, c.shape || "small", (v) => { c.shape = v; })),
        h("td", {}, isPlayer ? "" : h("input", { value: (c.one_line || {})[lang] || "", oninput: (e) => { c.one_line = e.target.value ? { [lang]: e.target.value } : undefined; } })),
        h("td", { style: "white-space:nowrap" }, isPlayer ? "" : h("span", { class: "row", style: "gap:4px" },
          h("a", { class: "btn sm", href: `#/book/${encodeURIComponent(bookId)}/appearance?char=${encodeURIComponent(id)}` }, "外觀 →"),
          h("button", { class: "ghost sm", title: "刪除", onclick: () => { delete chars[id]; draw(); } }, "✕"))));
    }));
  }
  draw();
  const newId = h("input", { placeholder: "新角色 id（英文）", style: "width:150px" });
  const add = () => {
    const id = newId.value.trim();
    if (!/^[a-z][a-z0-9_]{1,62}$/.test(id) || chars[id]) return toast("id 只能用小寫英文、數字、底線，且不可重複", "bad");
    chars[id] = { names: { [lang]: id }, aliases: [], role: "minor", hue: 0, shape: "small" };
    newId.value = ""; draw();
  };
  const save = async () => {
    try {
      for (const c of Object.values(chars)) if (!c.one_line) delete c.one_line;
      await api(`/api/books/${bookId}/cast`, { method: "PUT", body: doc }); toast("角色表已存檔");
    } catch (error) { fail(error); }
  };
  return h("div", {}, h("p", { class: "muted small" }, "id 是程式用的英文代號（建立後不要改）；名稱、別名是顯示與判斷用的原文寫法。色相與體型用在剪影立繪。"),
    h("table", { class: "cast-table" }, h("thead", {}, h("tr", {}, ["id", "名稱", "別名（、分隔）", "定位", "色相", "體型", "一句話", ""].map((t) => h("th", {}, t)))), body),
    h("div", { class: "row", style: "margin-top:10px" }, newId, h("button", { onclick: add }, "新增角色"), h("button", { class: "primary", onclick: save }, "存檔")));
}

/* ---------------------------------------------------------------- 校對編輯器 */

FE.PAGES["book/:id/ch/:n"] = async (ctx) => viewEditor(ctx.params.id, Number(ctx.params.n), ctx);

async function viewEditor(bookId, number, ctx) {
  const [data, castDoc, book] = await Promise.all([
    FE.api(`/api/books/${bookId}/chapters/${number}`, { signal: ctx.signal }),
    FE.api(`/api/books/${bookId}/cast`, { signal: ctx.signal }),
    FE.api(`/api/books/${bookId}/chapters`, { signal: ctx.signal }),
  ]);
  const lang = book.book.lang;
  const bible = await FE.api(`/api/books/${bookId}/bible`, { signal: ctx.signal }).catch(() => ({ locations: [], bgm: [] }));
  const labels = { locs: Object.fromEntries(bible.locations.map((e) => [e.id, e.label])), bgms: Object.fromEntries(bible.bgm.map((e) => [e.id, e.label])) };
  const bookName = (book.book.display_name || {})[lang] || bookId;
  const chapter = data.chapter;
  ctx.crumbs([{ label: "書架", href: "#/" }, { label: bookName, href: `#/book/${bookId}` }, { label: `第 ${number} 章 ${chapter.title}` }]);
  if (!data.scenes) {
    ctx.view(h("h1", {}, `第 ${number} 章 ${chapter.title}`), h("div", { class: "card" }, h("p", {}, "這一章還沒有標註。"),
      h("button", { class: "primary", onclick: async () => {
        try { const body = { kind: "annotate", chapters: [number] };
        const executor = Executors.value();
        if (executor) body.executor = executor;
        const job = await FE.api(`/api/books/${bookId}/jobs`, { body }); toast("已開始標註，完成後重新整理本頁；進度在章節頁看"); Panel.attach(job.id); FE.go(`#/book/${bookId}`); } catch (error) { fail(error); }
      } }, "用 AI 標註這一章")));
    return;
  }
  const doc = data.scenes;
  const paragraphs = chapter.paragraphs;
  const chars = castDoc.characters;
  const charPairs = Object.entries(chars).map(([id, c]) => [id, id === "player" ? "（主角內心）" : `${c.names[lang] || id}`]);
  let issues = data.issues || [];
  let status = data.status;
  let onlyFlagged = false;
  let hot = null;
  // 推斷說話者的標記跟著行物件走（_flag），不寫進檔案
  for (const [s, l] of data.flags || []) { const line = doc.scenes[s] && doc.scenes[s].lines[l]; if (line) line._flag = true; }

  const sourcePane = h("div", { class: "card source" });
  const genericBox = h("div", {});
  const sceneList = h("div", {});
  // datalist 與來源清單不隨編輯變動：只建一次；章節內容只動 sceneList 的子節點。
  const locs = [...new Set([...data.known_locations, ...bible.locations.map((e) => e.id)])];
  const bgms = [...new Set([...data.known_bgm, ...bible.bgm.map((e) => e.id)])];
  const scenesPane = h("div", {},
    genericBox,
    h("datalist", { id: "locs" }, locs.map((v) => h("option", { value: v }, labels.locs[v] || ""))),
    h("datalist", { id: "bgms" }, bgms.map((v) => h("option", { value: v }, labels.bgms[v] || ""))),
    sceneList);
  const statusChip = h("span", {});
  const issueChip = h("span", {});
  const saveBtn = h("button", { class: "primary", onclick: () => save(null) }, "存檔 (Ctrl+S)");

  function touch() { FE.dirty.set(true); saveBtn.textContent = "存檔 (Ctrl+S) ●"; scheduleCheck(); }
  let checkTimer = null;
  let checkTicket = 0;
  function scheduleCheck() {
    clearTimeout(checkTimer);
    const ticket = ++checkTicket;
    checkTimer = setTimeout(async () => {
      try {
        const result = await api(`/api/books/${bookId}/chapters/${number}/check`, { body: { doc: strip(doc) } });
        // 等回應期間又有新改動：這份 issues 對不上現在的 doc，丟掉（新的一次檢查會接手）
        if (ticket !== checkTicket) return;
        issues = result.issues; drawIssues(); drawSource();
      } catch (_) { /* 檢查失敗不打斷編輯 */ }
    }, 600);
  }
  const strip = (d) => JSON.parse(JSON.stringify(d, (k, v) => (k.startsWith("_") ? undefined : v)));

  async function save(newStatus) {
    try {
      const result = await api(`/api/books/${bookId}/chapters/${number}/scenes`, { method: "PUT", body: { doc: strip(doc), status: newStatus || (status === "none" ? "draft" : undefined) } });
      issues = result.issues;
      // 伺服器可能重編了 scene_id、補了出場名單：同步回來，保留 _flag
      result.doc.scenes.forEach((s, i) => { s.lines.forEach((line, j) => { const old = doc.scenes[i] && doc.scenes[i].lines[j]; if (old && old._flag) line._flag = true; }); });
      doc.scenes = result.doc.scenes;
      if (newStatus) status = newStatus;
      FE.dirty.set(false); saveBtn.textContent = "存檔 (Ctrl+S)";
      toast("已存檔"); drawAll();
    } catch (error) { fail(error); }
  }
  function onKey(e) { if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); save(null); } }
  document.addEventListener("keydown", onKey);
  ctx.signal.addEventListener("abort", () => {
    document.removeEventListener("keydown", onKey);
    clearTimeout(checkTimer);
  }, { once: true });

  function usedParas() {
    const map = new Map();
    doc.scenes.forEach((s, i) => s.lines.forEach((line) => { if (line.source_para != null && !map.has(line.source_para)) map.set(line.source_para, i); }));
    return map;
  }
  function drawSource() {
    const used = usedParas();
    const top = sourcePane.scrollTop;
    sourcePane.replaceChildren(h("div", { class: "muted small", style: "margin-bottom:6px" }, `原文（${paragraphs.length} 段）。橘底＝還沒被任何一行用到。`),
      ...paragraphs.map((p) => h("div", { class: "para" + (used.has(p.para_no) ? "" : " unused") + (hot === p.para_no ? " hot" : ""), id: "para-" + p.para_no },
        h("span", { class: "no" }, p.para_no), h("span", {}, p.text))));
    sourcePane.scrollTop = top;
  }
  function focusPara(no) {
    hot = no; drawSource();
    const el = document.getElementById("para-" + no); if (el) el.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  // 記住場景區裡的焦點（哪一場、哪一行、哪個欄位、選取範圍），重建後還原。
  function captureFocus() {
    const el = document.activeElement;
    if (!el || !sceneList.contains(el)) return null;
    const card = el.closest("[data-s]");
    if (!card) return null;
    const row = el.closest("[data-l]");
    const rec = { s: Number(card.dataset.s), l: row ? Number(row.dataset.l) : null, field: el.dataset.field || null };
    if (typeof el.selectionStart === "number") { rec.start = el.selectionStart; rec.end = el.selectionEnd; }
    return rec;
  }
  function restoreFocus(rec) {
    if (!rec || !rec.field) return;
    const card = sceneList.children[rec.s];
    if (!card) return;
    const scope = rec.l == null ? card : card.querySelector(`.line[data-l="${rec.l}"]`);
    const el = scope && scope.querySelector(`[data-field="${rec.field}"]`);
    if (!el || el.disabled) return;
    el.focus({ preventScroll: true });
    if (typeof rec.start === "number" && el.setSelectionRange) {
      try { el.setSelectionRange(rec.start, rec.end); } catch (_) { /* number 等欄位沒有選取範圍 */ }
    }
  }

  function noteNodes(mine) {
    return mine.map((i) => h("span", { class: "note " + i.level }, (i.level === "error" ? "✖ " : "⚠ ") + i.message));
  }
  function drawIssueHeader() {
    const errors = issues.filter((i) => i.level === "error").length, warns = issues.filter((i) => i.level === "warning").length;
    issueChip.className = chipClass(errors ? "bad" : warns ? "warn" : "ok");
    issueChip.textContent = errors ? `${errors} 個錯誤（不能存）` : warns ? `${warns} 個提醒` : "沒有問題";
    const [label, kind] = status === "none" ? ["未標註", ""] : STATE_LABEL[status];
    statusChip.className = chipClass(kind); statusChip.textContent = label;
  }
  function drawGeneric() {
    const generic = issues.filter((i) => i.scene == null);
    genericBox.replaceChildren(...(generic.length ? [h("div", { class: "card" }, generic.map((i) => h("div", { class: "note " + i.level }, (i.level === "error" ? "✖ " : "⚠ ") + i.message)))] : []));
  }
  // 檢查完成時只改既有 DOM 上的標記，不重建 scenes（才不會把焦點與捲動位置洗掉）
  function refreshIssueMarks() {
    drawGeneric();
    doc.scenes.forEach((scene, s) => {
      const card = sceneList.children[s];
      if (!card) return;
      scene.lines.forEach((line, l) => {
        const row = card.querySelector(`.line[data-l="${l}"]`);
        if (!row) return;
        const mine = issuesFor(s, l);
        row.classList.toggle("has-error", mine.some((i) => i.level === "error"));
        const notes = row.querySelector(".notes");
        if (!notes) return;
        notes.replaceChildren(...noteNodes(mine));
        notes.hidden = !mine.length;
      });
    });
  }

  function drawIssues() {
    drawIssueHeader();
    // 「只看 flagged」時，列是否顯示本身就取決於 issues，只能重建（drawScenes 會還原焦點）
    if (onlyFlagged) { drawScenes(); return; }
    refreshIssueMarks();
  }

  function issuesFor(s, l) { return issues.filter((i) => i.scene === s && i.line === l); }

  function lineRow(scene, s, line, l) {
    const type = line.type;
    const mine = issuesFor(s, l);
    const row = h("div", { class: `line type-${type}` + (line._flag ? " flag" : "") + (mine.some((i) => i.level === "error") ? " has-error" : ""), "data-l": l });
    const changed = () => { touch(); };
    // 只重畫受影響的那一列；「只看 flagged」時列的去留取決於 issues／_flag，改重畫這一場
    const redraw = (focus) => { if (onlyFlagged) drawScene(s, focus); else drawRow(s, l, focus); };
    const typeSel = select([["narration", "旁白"], ["dialogue", "台詞"], ["direction", "演出"]], type, (v) => {
      convertLine(scene, line, v); changed(); redraw({ s, l, field: "type" });
    }, "type");
    typeSel.dataset.field = "type";
    if (type === "choice") { row.append(h("div", { class: "idx" }, l + 1), h("div", {}, "選項"), h("div", { style: "grid-column:3/-1" }, "（互動選項請直接編輯檔案；編輯器暫不支援）")); return row; }
    let speaker = h("span", {});
    if (type === "dialogue") {
      speaker = select(charPairs, line.speaker, (v) => { line.speaker = v; line._flag = false; changed(); redraw({ s, l, field: "speaker" }); });
      speaker.dataset.field = "speaker";
    }
    const expr = type === "dialogue" && line.speaker !== "player" ? select(EXPRS, line.expr || "neutral", (v) => { line.expr = v; changed(); }) : h("span", {});
    if (expr.tagName === "SELECT") expr.dataset.field = "expr";
    if (type === "direction") {
      const effectSel = select(EFFECTS, line.effect || "none", (v) => { line.effect = v; changed(); });
      effectSel.dataset.field = "effect";
      row.append(h("div", { class: "idx" }, l + 1), typeSel, effectSel, h("span", {}), h("span", {}), h("span", {}), acts());
    } else {
      const count = h("div", { class: "count" + ((line.text || "").length > 90 ? " over" : "") }, `${(line.text || "").length}/90`);
      const text = h("textarea", { rows: 1, "data-field": "text", oninput: (e) => { line.text = e.target.value; count.textContent = `${line.text.length}/90`; count.className = "count" + (line.text.length > 90 ? " over" : ""); autosize(e.target); changed(); } });
      text.value = line.text || ""; setTimeout(() => autosize(text), 0);
      const para = h("input", { type: "number", min: 1, max: paragraphs.length, value: line.source_para, style: "width:54px", title: "來源段落", "data-field": "para", oninput: (e) => { line.source_para = Number(e.target.value); changed(); }, onfocus: () => focusPara(line.source_para) });
      const cell = h("div", { class: "textcell" }, text, count);
      if (type === "narration") row.append(h("div", { class: "idx" }, l + 1), typeSel, cell, para, acts());
      else row.append(h("div", { class: "idx" }, (line._flag ? "?" : "") + (l + 1)), typeSel, speaker, expr, cell, para, acts());
    }
    function acts() {
      return h("div", { class: "acts" },
        // 上移／下移會換到別列、新增／刪除會位移後面各列的索引：整場重畫（只動這一場）
        h("button", { class: "ghost sm", title: "上移", "data-field": "up", disabled: l === 0, onclick: () => { const f = captureFocus(); move(scene.lines, l, -1); changed(); drawScene(s, f && { ...f, l: l - 1 }); } }, "↑"),
        h("button", { class: "ghost sm", title: "下移", "data-field": "down", disabled: l === scene.lines.length - 1, onclick: () => { const f = captureFocus(); move(scene.lines, l, 1); changed(); drawScene(s, f && { ...f, l: l + 1 }); } }, "↓"),
        h("button", { class: "ghost sm", title: "在下面新增一行旁白", "data-field": "add", onclick: () => { scene.lines.splice(l + 1, 0, { type: "narration", text: "", source_para: line.source_para || 1 }); changed(); drawScene(s, { s, l: l + 1, field: "text" }); } }, "＋"),
        h("button", { class: "ghost sm", title: "從這一行開始另成一場", "data-field": "split", disabled: l === 0, onclick: () => splitScene(s, l) }, "✂"),
        h("button", { class: "ghost sm", title: "刪除這一行", "data-field": "del", onclick: () => { const f = captureFocus(); scene.lines.splice(l, 1); changed(); drawScene(s, f && { ...f, l: Math.min(l, scene.lines.length - 1) }); } }, "✕"));
    }
    row.append(h("div", { class: "notes", hidden: !mine.length }, noteNodes(mine)));
    return row;
  }

  function convertLine(scene, line, type) {
    const base = { source_para: line.source_para || 1 };
    for (const k of Object.keys(line)) delete line[k];
    Object.assign(line, base);
    line.type = type;
    if (type === "narration") line.text = "";
    if (type === "dialogue") { line.speaker = charPairs.find(([id]) => id !== "player")?.[0] || "player"; line.expr = "neutral"; line.text = ""; }
    if (type === "direction") { line.effect = "shake"; delete line.source_para; }
  }
  const move = (arr, i, d) => { const [item] = arr.splice(i, 1); arr.splice(i + d, 0, item); };
  const autosize = (el) => { el.style.height = "auto"; el.style.height = el.scrollHeight + 2 + "px"; };

  function splitScene(s, l) {
    const active = captureFocus();
    const scene = doc.scenes[s];
    const copy = JSON.parse(JSON.stringify(scene));
    copy.title = undefined; delete copy.title;
    copy.lines = scene.lines.splice(l);
    copy.cast = JSON.parse(JSON.stringify(scene.cast || []));
    doc.scenes.splice(s + 1, 0, copy);
    // 被切走的行（含原本的焦點列）現在在新的一場；其餘留在原場。
    const target = active && (active.l != null && active.l >= l ? { ...active, s: s + 1, l: active.l - l } : active);
    touch(); drawScenes(target);
  }
  function mergeNext(s) {
    const active = captureFocus();
    const a = doc.scenes[s], b = doc.scenes[s + 1];
    const base = a.lines.length;
    a.lines.push(...b.lines);
    for (const m of b.cast || []) if (!(a.cast || []).some((x) => x.char_id === m.char_id)) a.cast.push(m);
    doc.scenes.splice(s + 1, 1);
    const target = active && (active.l != null && active.s === s + 1 ? { ...active, s, l: base + active.l } : active);
    touch(); drawScenes(target);
  }

  function sceneCard(scene, s) {
    const title = (scene.title && scene.title[lang]) || "";
    const titleInput = h("input", { class: "title", value: title, placeholder: "場名", "data-field": "title", oninput: (e) => { scene.title = e.target.value ? { [lang]: e.target.value } : undefined; if (!scene.title) delete scene.title; touch(); } });
    const locInput = h("input", { value: scene.location_id, list: "locs", title: "地點 id（英文）", "data-field": "location", oninput: (e) => { scene.location_id = e.target.value.trim(); touch(); } });
    const timeSel = select(TIMES, scene.time_of_day, (v) => { scene.time_of_day = v; touch(); });
    timeSel.dataset.field = "time";
    const weatherSel = select(WEATHER, scene.weather || "", (v) => { v ? (scene.weather = v) : delete scene.weather; touch(); });
    weatherSel.dataset.field = "weather";
    const bgmInput = h("input", { value: scene.bgm || "", list: "bgms", placeholder: "bgm id", title: "背景音樂 id（英文）", "data-field": "bgm", oninput: (e) => { e.target.value.trim() ? (scene.bgm = e.target.value.trim()) : delete scene.bgm; touch(); } });
    const head = h("div", { class: "scene-head" },
      h("strong", {}, `場 ${s + 1}`), titleInput, locInput, timeSel, weatherSel, bgmInput,
      h("span", { class: "grow" }),
      h("button", { class: "ghost sm", "data-field": "scene_up", disabled: s === 0, onclick: () => { const f = captureFocus(); move(doc.scenes, s, -1); touch(); drawScenes(f && { ...f, s: s - 1 }); } }, "↑場"),
      h("button", { class: "ghost sm", "data-field": "scene_down", disabled: s === doc.scenes.length - 1, onclick: () => { const f = captureFocus(); move(doc.scenes, s, 1); touch(); drawScenes(f && { ...f, s: s + 1 }); } }, "↓場"),
      h("button", { class: "ghost sm", "data-field": "scene_merge", disabled: s === doc.scenes.length - 1, onclick: () => mergeNext(s) }, "與下一場合併"),
      h("button", { class: "ghost sm", "data-field": "scene_del", disabled: doc.scenes.length === 1, onclick: async () => { if (await FE.confirm("刪除整場？", { danger: true, ok: "刪除" })) { doc.scenes.splice(s, 1); touch(); drawScenes(null); } } }, "刪除場"));
    const present = new Set((scene.cast || []).map((m) => m.char_id));
    const members = (scene.cast || []).map((m, i) => {
      const exprSel = select(EXPRS, m.expr || "neutral", (v) => { m.expr = v; touch(); });
      exprSel.dataset.field = "cast_expr_" + i;
      const posSel = select(POS, m.pos || "center", (v) => { m.pos = v; touch(); });
      posSel.dataset.field = "cast_pos_" + i;
      return h("span", { class: "member" }, (chars[m.char_id]?.names[lang]) || m.char_id, exprSel, posSel,
        h("button", { class: "ghost sm", "data-field": "cast_del_" + i, onclick: () => { scene.cast.splice(i, 1); touch(); drawScene(s, null); } }, "✕"));
    });
    const addSel = select([["", "＋加入角色"], ...charPairs.filter(([id]) => id !== "player" && !present.has(id))], "", (v) => { if (v) { scene.cast.push({ char_id: v, expr: "neutral", pos: "center" }); touch(); drawScene(s); } });
    addSel.dataset.field = "cast_add";
    const cast = h("div", { class: "scene-cast" }, h("span", { class: "muted" }, "出場："), ...members, addSel);
    const lines = scene.lines.map((line, l) => ({ line, l })).filter(({ line, l }) => !onlyFlagged || line._flag || issuesFor(s, l).length)
      .map(({ line, l }) => lineRow(scene, s, line, l));
    return h("div", { class: "scene", "data-s": s }, head, cast, ...(lines.length ? lines : [h("div", { class: "muted small", style: "padding:10px" }, "（沒有符合的行）")]));
  }
  // 只重畫一場（場內改動）；場數/順序有變時才整章重建，兩者都會還原焦點。
  function drawScene(s, focus) {
    const active = focus === undefined ? captureFocus() : focus;
    const old = sceneList.children[s];
    if (!old || !doc.scenes[s]) { drawScenes(active); return; }
    old.replaceWith(sceneCard(doc.scenes[s], s));
    restoreFocus(active);
  }
  // 只重畫一列（改型別／說話者）；列不存在時退回重畫這一場。
  function drawRow(s, l, focus) {
    const scene = doc.scenes[s];
    const card = sceneList.children[s];
    const old = card && card.querySelector(`.line[data-l="${l}"]`);
    if (!scene || !old || !scene.lines[l]) { drawScene(s, focus); return; }
    const active = focus === undefined ? captureFocus() : focus;
    old.replaceWith(lineRow(scene, s, scene.lines[l], l));
    restoreFocus(active);
  }
  function drawScenes(focus) {
    const active = focus === undefined ? captureFocus() : focus;
    drawGeneric();
    sceneList.replaceChildren(...doc.scenes.map(sceneCard));
    restoreFocus(active);
  }
  function drawAll() { drawIssueHeader(); drawScenes(); drawSource(); }

  const prev = number > 1 ? h("a", { href: `#/book/${bookId}/ch/${number - 1}` }, "← 上一章") : "";
  const next = book.chapters.some((c) => c.chapter_no === number + 1) ? h("a", { href: `#/book/${bookId}/ch/${number + 1}` }, "下一章 →") : "";
  const bar = h("div", { class: "editor-bar" }, h("strong", {}, `第 ${number} 章　${chapter.title}`), statusChip, issueChip, h("span", { class: "grow" }),
    h("label", { class: "small" }, h("input", { type: "checkbox", onchange: (e) => { onlyFlagged = e.target.checked; drawScenes(); } }), " 只看 ? 與有提醒的行"),
    prev, next, saveBtn, h("button", { onclick: () => save("reviewed") }, "存檔並標為已校對"));
  ctx.view(bar, h("div", { class: "editor" }, sourcePane, scenesPane));
  drawAll();
}

/* ---------------------------------------------------------------- 設定 */
