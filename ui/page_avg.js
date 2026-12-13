/* 視覺實驗室：圖文差分 AVG（實驗功能）。單張圖或文字 → LLM 劇本與差分計畫 → 差分圖 → 單檔 AVG HTML。#/book/<id>/avg[/<avg_id>] */
"use strict";

const avgTrackers = new Set();


/* 在底圖上拖框：拖框移動、拖右下角方塊改大小。boxes 是 {id: [x0,y0,x1,y1]}（0~1），回傳 {node, boxes}。 */
const BOX_COLORS = ["#2d7ff9", "#e0457b", "#1f9d55", "#d9822b", "#8a4fff", "#0aa5a5"];
function boxEditor(diffs, src, onchange) {
  const boxes = {};
  for (const d of diffs) boxes[d.id] = d.box.slice();
  const img = h("img", { src, style: "display:block;max-width:100%;max-height:560px;user-select:none;transition:filter .15s;filter:brightness(.55) saturate(.55)", draggable: false });
  const dim = h("input", { type: "checkbox", checked: true, onchange: (e) => { img.style.filter = e.target.checked ? "brightness(.55) saturate(.55)" : "none"; } });
  const canvas = h("canvas", { style: "position:absolute;left:0;top:0;touch-action:none;cursor:crosshair" });
  const wrap = h("div", { style: "position:relative;display:inline-block;line-height:0" }, img, canvas);
  let drag = null, selected = diffs.length ? diffs[0].id : "";
  const ids = diffs.map((d) => d.id);
  const label = Object.fromEntries(diffs.map((d) => [d.id, d.label || d.id]));
  function draw() {
    canvas.width = img.clientWidth; canvas.height = img.clientHeight;
    canvas.style.width = img.clientWidth + "px"; canvas.style.height = img.clientHeight + "px";
    const g = canvas.getContext("2d");
    g.clearRect(0, 0, canvas.width, canvas.height);
    g.textBaseline = "middle"; g.font = "bold 14px sans-serif";
    ids.forEach((id, i) => {
      const [x0, y0, x1, y1] = boxes[id], W = canvas.width, H = canvas.height, color = BOX_COLORS[i % BOX_COLORS.length], sel = id === selected;
      const rx = x0 * W, ry = y0 * H, rw = (x1 - x0) * W, rh = (y1 - y0) * H;
      g.fillStyle = color + (sel ? "30" : "18"); g.fillRect(rx, ry, rw, rh);
      g.lineJoin = "round"; g.strokeStyle = "rgba(0,0,0,.85)"; g.lineWidth = (sel ? 4 : 3) + 3; g.strokeRect(rx, ry, rw, rh);   // 黑色外框襯底，亮暗底圖都看得見
      g.strokeStyle = sel ? "#fff" : color; g.lineWidth = sel ? 4 : 3; g.strokeRect(rx, ry, rw, rh);
      if (sel) { g.strokeStyle = color; g.lineWidth = 2; g.strokeRect(rx + 3, ry + 3, rw - 6, rh - 6); }
      const text = label[id], tw = g.measureText(text).width + 14, th = 22;                                                   // 標籤：實心色底＋白字
      const lx = Math.min(Math.max(0, rx), Math.max(0, W - tw)), ly = ry - th >= 0 ? ry - th : Math.min(H - th, ry + rh);
      g.fillStyle = color; g.fillRect(lx, ly, tw, th); g.strokeStyle = "rgba(0,0,0,.85)"; g.lineWidth = 1.5; g.strokeRect(lx, ly, tw, th);
      g.fillStyle = "#fff"; g.shadowColor = "rgba(0,0,0,.9)"; g.shadowBlur = 3; g.fillText(text, lx + 7, ly + th / 2 + 1); g.shadowBlur = 0;
      g.fillStyle = "#fff"; g.fillRect(x1 * W - 9, y1 * H - 9, 18, 18); g.fillStyle = color; g.fillRect(x1 * W - 6, y1 * H - 6, 12, 12);
    });
  }
  const point = (e) => { const r = canvas.getBoundingClientRect(); return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height]; };
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  canvas.addEventListener("pointerdown", (e) => {
    const [x, y] = point(e), W = canvas.width, H = canvas.height;
    for (const id of [selected, ...ids].filter((v, i, a) => v && a.indexOf(v) === i)) {
      const b = boxes[id];
      if (Math.abs(x - b[2]) * W < 12 && Math.abs(y - b[3]) * H < 12) { drag = { id, corner: true, x, y, box: b.slice() }; }
      else if (x >= b[0] && x <= b[2] && y >= b[1] && y <= b[3]) { drag = { id, corner: false, x, y, box: b.slice() }; }
      if (drag) { selected = id; canvas.setPointerCapture(e.pointerId); draw(); onchange && onchange(selected); return; }
    }
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const [x, y] = point(e), dx = x - drag.x, dy = y - drag.y, b = drag.box;
    if (drag.corner) boxes[drag.id] = [b[0], b[1], clamp(b[2] + dx, b[0] + 0.03, 1), clamp(b[3] + dy, b[1] + 0.03, 1)];
    else { const mx = clamp(dx, -b[0], 1 - b[2]), my = clamp(dy, -b[1], 1 - b[3]); boxes[drag.id] = [b[0] + mx, b[1] + my, b[2] + mx, b[3] + my]; }
    draw();
  });
  canvas.addEventListener("pointerup", () => {
    if (!drag) return;
    boxes[drag.id] = boxes[drag.id].map((v) => Math.round(v * 10000) / 10000);
    drag = null; draw(); onchange && onchange(selected, true);
  });
  img.addEventListener("load", draw);
  window.addEventListener("resize", draw);
  if (img.complete) requestAnimationFrame(draw);
  const node = h("div", {}, wrap, h("label", { class: "small", style: "display:block;margin-top:4px" }, dim, " 壓暗底圖（讓框和字更清楚）"));
  return { node, boxes, area: (id) => (boxes[id][2] - boxes[id][0]) * (boxes[id][3] - boxes[id][1]) };
}

/* 兩個入口：#/lab/avg（不屬於任何作品，存在 works/_lab/）、#/book/<id>/avg（舊入口，存在作品裡）。 */
FE.PAGES["lab/avg"] = (ctx) => avgPage(ctx, "_lab");
FE.PAGES["book/:id/avg"] = (ctx) => avgPage(ctx, ctx.params.id);

async function avgPage(ctx, bookId) {
  const GLOBAL = bookId === "_lab";
  const route = GLOBAL ? "#/lab/avg" : `#/book/${bookId}/avg`;
  const base = `/api/books/${bookId}/avg`;
  const stopAll = () => { for (const t of avgTrackers) t.close(); avgTrackers.clear(); };
  stopAll();
  ctx.signal.addEventListener("abort", stopAll, { once: true });
  ctx.crumbs(GLOBAL ? [{ label: "書架", href: "#/" }, { label: "視覺實驗室" }, { label: "圖文差分 AVG" }]
    : [{ label: "書架", href: "#/" }, { label: bookId, href: `#/book/${bookId}` }, { label: "圖文差分 AVG" }]);

  const data = await api(base, { signal: ctx.signal });
  const wanted = (ctx.args && ctx.args[0]) || "";
  const current = data.items.find((i) => i.id === wanted) || data.items[0] || null;
  const meta = current ? await api(`${base}/${current.id}`, { signal: ctx.signal }) : null;
  const refresh = () => FE.router && FE.router.reload ? FE.router.reload() : location.reload();
  const go = (id) => { location.hash = `${route}${id ? "/" + id : ""}`; };
  const status = h("div", { class: "small", style: "min-height:1.4em" });
  const say = (text) => { status.textContent = text; if (status.parentElement) status.parentElement.style.display = text ? "" : "none"; };

  /* ---- 新增 ---- */
  const nameInput = h("input", { placeholder: "名稱（選填）", style: "width:100%" });
  const textInput = h("textarea", { rows: 4, style: "width:100%", placeholder: "文字描述或補充提示詞。只給文字時，會先請 AI 寫出出圖提示詞，再用 ComfyUI 出底圖。" });
  const fileInput = h("input", { type: "file", accept: "image/png,image/jpeg,image/webp" });
  async function create() {
    try {
      const file = fileInput.files[0];
      const image_b64 = file ? await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = no; r.readAsDataURL(file); }) : "";
      const made = await api(base, { body: { name: nameInput.value || (file ? file.name.replace(/\.[^.]+$/, "") : ""), text: textInput.value, image_b64 } });
      go(made.id);
    } catch (error) { fail(error); }
  }
  const createCard = h("div", { class: "card" },
    h("h3", {}, "新增"),
    h("div", { class: "stack" }, nameInput, fileInput, textInput,
      h("div", { class: "small muted" }, "圖片裡的提示詞（Forge／A1111 的 parameters）會自動讀取，用來判斷題材（刀劍、槍擊、機器人、宇宙戰）。"),
      h("button", { onclick: create }, "建立")));

  const list = h("div", { class: "card" }, h("h3", {}, "清單"),
    data.items.length ? h("div", { class: "stack" }, data.items.map((i) =>
      h("div", { class: "row" },
        h("a", { href: `${route}/${i.id}`, style: i.id === (current && current.id) ? "font-weight:600" : "" }, i.title),
        badge(i.genre || "未判斷", ""), i.planned ? badge(i.plan_source === "llm" ? "AI 計畫" : i.plan_source === "edited" ? "已編輯" : "規則版", "info") : "",
        i.html ? badge("已封裝", "ok") : ""))) : h("div", { class: "muted small" }, "還沒有項目。"));

  if (!meta) {
    ctx.view(h("h1", {}, "圖文差分 AVG"), h("p", { class: "muted small" }, "實驗功能：丟一張動作類插圖（或一段文字），自動配好氣氛、粒子、特效、劇本，必要時局部重繪出差分，輸出單檔 HTML。"), createCard, list);
    return;
  }

  /* ---- 目前項目 ---- */
  const folder = `${meta.id}`;
  const plan = meta.plan;
  const adultEnabled = Boolean((window.T2VN_FEATURES || {}).adult_mode);
  const rating = h("input", { type: "checkbox", id: "avg_r18", checked: adultEnabled });
  const llmFlag = h("input", { type: "checkbox", checked: true, id: "avg_llm" });
  const diffFlag = h("input", { type: "checkbox", checked: !plan || plan.with_diffs !== false, id: "avg_diffs" });
  const busy = (flag) => { for (const b of document.querySelectorAll(".avg-btn")) b.disabled = flag; };
  const btn = (text, fn, cls) => h("button", { class: `sm avg-btn ${cls || ""}`, onclick: async () => { busy(true); try { await fn(); } catch (e) { fail(e); } finally { busy(false); } } }, text);

  async function makePlan() {
    say(llmFlag.checked ? "AI 正在寫劇本與差分計畫…（本機模型可能要一兩分鐘）" : "產生規則版…");
    const result = await api(`${base}/${meta.id}/plan`, { body: { use_llm: llmFlag.checked, with_diffs: diffFlag.checked, rating: (adultEnabled && rating.checked) ? "r18" : "all", executor: window.Executors ? Executors.value() : "" } });
    if (result.plan.llm_error) toast(`AI 計畫失敗，已退回規則版：${result.plan.llm_error}`, "bad");
    go(meta.id); location.reload();
  }
  function track(job, doneText) {
    Panel.attach(job.id); busy(true); say("進行中…");
    const tracker = FE.jobs.watch(job.id, { base: "/api/fe-jobs", onupdate: () => {}, onend: (ended) => {
      avgTrackers.delete(tracker); busy(false);
      const failed = Object.entries((ended.result || {}).failed || {});
      say(ended.status === "done" && !failed.length ? doneText : `沒有全部完成：${failed.map(([k, v]) => `${k} ${v}`).join("；") || "看右側面板的紀錄"}`);
      location.reload();
    } });
    avgTrackers.add(tracker);
  }
  const preview = h("img", { src: `${base}/file?path=${folder}/source.png&t=${Date.now()}`, style: "max-width:100%;max-height:420px;border-radius:6px", onerror: (e) => { e.target.style.display = "none"; } });
  const haveDiffs = new Set(meta.diff_files || []);
  async function discard(kind, id, text) {
    if (!confirm(text)) return;
    await api(`${base}/${meta.id}/generated/${kind}/${id}`, { method: "DELETE" }); say("已棄用，需要的話按「重生」"); location.reload();
  }
  const genActions = (kind, id, route, name, has) => h("div", { class: "row", style: "gap:4px;margin-top:4px;flex-wrap:wrap" },
    btn(has ? "重生" : "生成", async () => { track(await api(`${base}/${meta.id}/${route}`, { body: { ids: [id] } }), `${name}完成`); }, "gen"),
    has ? btn("棄用", async () => discard(kind, id, `棄用「${id}」這張${name}？（檔案會刪掉，計畫與框位置不變）`), "danger") : "");
  const diffThumbs = plan ? plan.diffs.map((d) => h("div", { class: "card", style: "width:150px" },
    h("img", { src: `${base}/file?path=${folder}/diff_${d.id}.png&t=${Date.now()}`, style: "width:100%", onerror: (e) => { e.target.replaceWith(h("div", { class: "muted small" }, "尚未生成")); } }),
    h("div", { class: "small" }, `${d.label}（${d.id}）`), h("div", { class: "small muted" }, `${d.group}${d.rating === "r18" ? " · 成人向" : ""}`),
    genActions("diff", d.id, "diffs", "差分", haveDiffs.has(d.id)))) : [];

  const diffsBox = h("textarea", { rows: 9, style: "width:100%;font-family:monospace", spellcheck: false }, plan ? JSON.stringify(plan.diffs, null, 2) : "");
  const scriptBox = h("textarea", { rows: 14, style: "width:100%;font-family:monospace", spellcheck: false }, plan ? JSON.stringify(plan.script, null, 2) : "");
  const closeupsBox = h("textarea", { rows: 8, style: "width:100%;font-family:monospace", spellcheck: false }, plan ? JSON.stringify(plan.closeups || [], null, 2) : "[]");
  const moodBox = h("input", { value: plan ? plan.mood : "", style: "width:140px" });
  const particleBox = h("input", { value: plan ? plan.particle : "", style: "width:140px" });
  async function savePlan() {
    let diffs, script, closeups;
    try { diffs = JSON.parse(diffsBox.value || "[]"); script = JSON.parse(scriptBox.value || "[]"); closeups = JSON.parse(closeupsBox.value || "[]"); } catch (e) { throw new Error("差分、特寫或劇本不是合法的 JSON：" + e.message); }
    await api(`${base}/${meta.id}/plan`, { method: "PUT", body: { diffs, script, closeups, spots: spotsNow(), anchors: anchorsNow(), mood: moodBox.value, particle: particleBox.value } });
    say("已儲存"); location.reload();
  }

  const noImage = !current.has_image;
  const confirmed = Boolean(plan && plan.boxes_confirmed);
  const needBoxes = Boolean(plan && plan.diffs.length);
  const spots = (plan && plan.spots) || [];
  const ANCHOR_LABEL = { tip: "刀尖", muzzle: "槍口", hit: "命中點" };
  const anchors = { ...((plan && plan.anchors) || {}) };
  const anchorBox = ([x, y]) => [Math.max(0, x - 0.025), Math.max(0, y - 0.025), Math.min(1, x + 0.025), Math.min(1, y + 0.025)];
  const editor = plan && (plan.diffs.length || spots.length || Object.keys(anchors).length) && !noImage
    ? boxEditor([...plan.diffs, ...spots.map((sp) => ({ id: sp.id, label: "✦" + (sp.label || sp.id), box: sp.box })),
        ...Object.entries(anchors).map(([k, pt]) => ({ id: "anchor_" + k, label: "◎" + (ANCHOR_LABEL[k] || k), box: anchorBox(pt) }))], `${base}/file?path=${folder}/source.png&t=${Date.now()}`) : null;
  const anchorsNow = () => Object.fromEntries(Object.keys(anchors).map((k) => {
    const b = editor && editor.boxes["anchor_" + k]; return [k, b ? [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2] : anchors[k]];
  }));
  const spotsNow = () => spots.map((sp) => ({ ...sp, box: editor && editor.boxes[sp.id] ? editor.boxes[sp.id] : sp.box }));
  const masks = meta.masks || [];
  const projectInput = h("input", { value: data.export_project || "", placeholder: "Ren'Py 專案資料夾（裡面要有 game）", style: "width:100%" });
  async function confirmBoxes() {
    const diffs = JSON.parse(diffsBox.value || "[]");
    for (const d of diffs) if (editor && editor.boxes[d.id]) d.box = editor.boxes[d.id];
    const big = diffs.filter((d) => (d.box[2] - d.box[0]) * (d.box[3] - d.box[1]) > 0.3).map((d) => d.label || d.id);
    if (big.length) throw new Error(`這些框太大（超過整張圖的 30%，局部重繪做不到）：${big.join("、")}。請縮小或從 JSON 刪掉。`);
    let script;
    try { script = JSON.parse(scriptBox.value || "[]"); } catch (e) { throw new Error("劇本不是合法的 JSON：" + e.message); }
    let closeups; try { closeups = JSON.parse(closeupsBox.value || "[]"); } catch (e) { throw new Error("特寫不是合法的 JSON：" + e.message); }
    await api(`${base}/${meta.id}/plan`, { method: "PUT", body: { diffs, script, closeups, spots: spotsNow(), anchors: anchorsNow(), mood: moodBox.value, particle: particleBox.value, boxes_confirmed: true } });
    say("框位置已確認"); location.reload();
  }
  /* 差分筆刷：框是方的，臉是斜的 → 直接塗要重繪的地方（塗了就以塗的為準，框自動變成外框） */
  const brushHost = h("div", {}), subjHost = h("div", {});
  function brush(diff, url) {
    const host = diff.subject ? subjHost : brushHost;
    url = url || `${base}/${meta.id}/mask/${diff.id}`;
    const [w, h0] = meta.size, scale = Math.min(1, 640 / w);
    const view = h("canvas", { width: Math.round(w * scale), height: Math.round(h0 * scale), style: "display:block;max-width:100%;touch-action:none;cursor:crosshair" });
    const paint = document.createElement("canvas"); paint.width = view.width; paint.height = view.height;
    const img = new Image(); img.src = `${base}/file?path=${folder}/source.png&t=${Date.now()}`;
    const size = h("input", { type: "range", min: 3, max: 60, value: 16 });
    let erase = false, down = false, last = null;
    const redraw = () => { const g = view.getContext("2d"); g.clearRect(0, 0, view.width, view.height); if (img.complete) g.drawImage(img, 0, 0, view.width, view.height); g.globalAlpha = 0.55; g.drawImage(paint, 0, 0); g.globalAlpha = 1; };
    const pos = (e) => { const r = view.getBoundingClientRect(); return [(e.clientX - r.left) * view.width / r.width, (e.clientY - r.top) * view.height / r.height]; };
    const stroke = (x, y) => { const g = paint.getContext("2d"); g.lineCap = g.lineJoin = "round"; g.lineWidth = Number(size.value); g.globalCompositeOperation = erase ? "destination-out" : "source-over"; g.strokeStyle = "#ff3b6b"; g.beginPath(); g.moveTo(last ? last[0] : x, last ? last[1] : y); g.lineTo(x, y); g.stroke(); last = [x, y]; redraw(); };
    view.addEventListener("pointerdown", (e) => { down = true; last = null; view.setPointerCapture(e.pointerId); stroke(...pos(e)); });
    view.addEventListener("pointermove", (e) => { if (down) stroke(...pos(e)); });
    view.addEventListener("pointerup", () => { down = false; last = null; });
    img.onload = redraw;
    /* 之前塗過（手塗或 AI 自動抓的）就先載入，直接在上面補塗或擦掉 */
    const oldName = diff.subject ? (diff.id === "subject" ? "subject_mask.png" : `actor_${diff.id}_mask.png`) : `diff_${diff.id}_mask.png`;
    const hadMask = diff.subject ? (diff.id === "subject" ? subjectInfo.has_mask : diff.id === "weapon" ? subjectInfo.has_weapon : subjectInfo.has_foe) : masks.includes(diff.id);
    if (hadMask) {
      const old = new Image();
      old.onload = () => {
        const t = document.createElement("canvas"); t.width = paint.width; t.height = paint.height;
        const tg = t.getContext("2d"); tg.drawImage(old, 0, 0, t.width, t.height);
        const px = tg.getImageData(0, 0, t.width, t.height);
        for (let i = 0; i < px.data.length; i += 4) { const on = px.data[i] > 127; px.data[i] = 255; px.data[i + 1] = 59; px.data[i + 2] = 107; px.data[i + 3] = on ? 255 : 0; }
        paint.getContext("2d").putImageData(px, 0, 0); redraw();
      };
      old.src = `${base}/file?path=${folder}/${oldName}&t=${Date.now()}`;
    }
    async function save() {
      const m = document.createElement("canvas"); m.width = meta.size[0]; m.height = meta.size[1];
      const g = m.getContext("2d"); g.drawImage(paint, 0, 0, m.width, m.height);
      const px = g.getImageData(0, 0, m.width, m.height);
      for (let i = 0; i < px.data.length; i += 4) { const on = px.data[i + 3] > 80 ? 255 : 0; px.data[i] = px.data[i + 1] = px.data[i + 2] = on; px.data[i + 3] = 255; }
      g.putImageData(px, 0, 0);
      await api(url, { method: "PUT", body: { image_b64: m.toDataURL("image/png") } });
      say(diff.subject ? "主體遮罩已存，請到步驟 5 封裝" : `「${diff.label || diff.id}」的區域已存，請再按「確認框位置」`); location.reload();
    }
    host.replaceChildren(h("div", { class: "small muted" }, `${diff.subject ? `塗出「${diff.label}」的範圍（只塗它本身，不要塗到旁邊的背景）。` : `塗出「${diff.label || diff.id}」要重繪的地方（斜的、不規則都行；只塗要改的那一小塊，不要塗整張臉）。`}${hadMask ? "之前的區域（手塗或 AI 自動抓的）已經顯示出來，可以直接補塗，或勾橡皮擦擦掉多的地方，再按儲存。" : ""}`), view,
      h("div", { class: "row small" }, "筆刷", size, h("label", {}, h("input", { type: "checkbox", onchange: (e) => { erase = e.target.checked; } }), " 橡皮擦"),
        btn("儲存這個區域", save, "primary"), btn("全部清掉重塗", async () => { paint.getContext("2d").clearRect(0, 0, paint.width, paint.height); redraw(); }), masks.includes(diff.id) ? btn("改回方框", async () => { await api(`${base}/${meta.id}/mask/${diff.id}`, { method: "DELETE" }); location.reload(); }, "danger") : ""));
  }
  const anchorRow = h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;margin-top:6px" }, "特效定位點（按了再到圖上拖）：",
      ["tip", "muzzle", "hit"].map((k) => btn(`${anchors[k] ? "✓ " : "＋"}${ANCHOR_LABEL[k]}`, async () => {
        if (!anchors[k]) anchors[k] = [0.5, 0.4];
        await api(`${base}/${meta.id}/plan`, { method: "PUT", body: { anchors: { ...anchorsNow(), [k]: anchors[k] }, boxes_confirmed: false } }); location.reload();
      })), "斬擊打在刀尖、開槍閃光在槍口、命中火花在命中點。");
  const subjectInfo = meta.subject || { has_mask: false, poses: [], moves: [] };
  const poseId = h("input", { placeholder: "姿勢 id（如 raised）", style: "width:150px" });
  const poseFile = h("input", { type: "file", accept: "image/png" });
  const subjectCard = plan && !noImage ? h("div", {},
    h("div", { class: "small muted" }, "刀劍、槍戰、機器人戰鬥常見的表現：背景固定，人物或機體單獨前衝、後座、下劈、晃動，配效果線、閃光、震動。先指定主體（自動或筆刷），封裝後引擎會把主體切出來、原位置補成背景。斬擊、開槍、命中的步驟會自動配動作；也可在劇本步驟寫 \"move\": \"lunge\"。"),
    h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;margin-top:6px" },
      btn("自動抓主體（ComfyUI）", async () => { track(await api(`${base}/${meta.id}/subject-auto`, { body: {} }), "主體遮罩完成，請到步驟 5 封裝"); }, "gen"),
      btn("用筆刷塗主體", async () => brush({ id: "subject", label: "主體", subject: true }, `${base}/${meta.id}/subject/mask`)),
      subjectInfo.has_mask ? [badge("已有主體遮罩", "ok"), btn("移除全部", async () => { await api(`${base}/${meta.id}/subject/all`, { method: "DELETE" }); location.reload(); }, "danger")] : ""),
    subjectInfo.has_mask ? h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;margin-top:6px" },
      "另外可獨立出：",
      btn("塗武器（刀劍槍）", async () => brush({ id: "weapon", label: "武器", subject: true }, `${base}/${meta.id}/subject/mask_weapon`)),
      subjectInfo.has_weapon ? [badge("有武器", "ok"), btn("×", async () => { await api(`${base}/${meta.id}/subject/mask_weapon`, { method: "DELETE" }); location.reload(); }, "danger")] : "",
      btn("塗對手", async () => brush({ id: "foe", label: "對手", subject: true }, `${base}/${meta.id}/subject/mask_foe`)),
      subjectInfo.has_foe ? [badge("有對手", "ok"), btn("×", async () => { await api(`${base}/${meta.id}/subject/mask_foe`, { method: "DELETE" }); location.reload(); }, "danger")] : "") : "",
    h("div", { class: "small muted" }, "武器會跟著主體動，再自己擺動（轉軸在握把＝武器和主體相接處），所以武器要塗到握住的手。對手獨立移動，命中時自動被打退。"),
    h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;margin-top:8px" }, "換姿勢（透明背景 PNG，和底圖同比例、人物在同位置，例如舉刀／下劈）：", poseId, poseFile,
      btn("上傳姿勢", async () => {
        if (!poseFile.files[0] || !poseId.value) throw new Error("請填姿勢 id 並選一張去背的 PNG");
        const b64 = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = no; r.readAsDataURL(poseFile.files[0]); });
        await api(`${base}/${meta.id}/subject/${poseId.value.trim()}`, { method: "PUT", body: { image_b64: b64 } }); say("姿勢已上傳，請到步驟 5 封裝"); location.reload();
      })),
    subjectInfo.poses.length ? h("div", { class: "row small", style: "gap:8px;margin-top:6px" }, "已有姿勢：", subjectInfo.poses.map((pid) => h("span", {}, `${pid} `, btn("×", async () => { await api(`${base}/${meta.id}/subject/${pid}`, { method: "DELETE" }); location.reload(); }, "danger")))) : "",
    h("div", { class: "small muted", style: "margin-top:6px" }, `劇本步驟可用：move（主體）、moves（{weapon:…, foe:…}）：${(subjectInfo.moves || []).join("、")}，或 {dx,dy,rot,scale,dur,back}；pose／poses（姿勢 id，main＝原圖姿勢；對手姿勢上傳時 id 前加 foe__）；sfx：${(subjectInfo.sfx || []).join("、")}（沒寫會依特效自動配，網頁右上有「音效開／關」）；特效可寫 {"type":"slash","anchor":"tip"}；進階特效（斬擊波 wave、延遲斬痕 delayed_cut、衝擊畫格 impactframe、定格 hitstop、推近 zoompunch、擬聲字 onomato、技名 banner、彈道 tracer、熄滅 snuff 等）可加 dir／color／power／n／text 參數，完整清單見 docs/40。有主體位移時，表情差分會被主體蓋住，兩者擇一。`),
    subjHost) : "";
  const presets = data.expression_presets || [];
  function addPreset(pr) {
    const list = JSON.parse(diffsBox.value || "[]");
    let id = pr.id, n = 2; while (list.some((d) => d.id === id)) id = `${pr.id}_${n++}`;
    list.push({ id, group: "expression", label: pr.label, box: [0.4, 0.2, 0.6, 0.32], prompt: pr.prompt, strength: 0.6, rating: "all" });
    diffsBox.value = JSON.stringify(list, null, 2); say(`已加入「${pr.label}」：下面按「儲存修改」後，在圖上把它拖到臉上、或用筆刷塗出區域`);
  }
  /* 表情特寫小分鏡：型式與位置由規則決定；這裡可以把小框拖到想要的位置（拖過就記成手動位置，重新產生計畫時才會被蓋掉） */
  const cuOpt = data.closeup_options || {};
  const cuFiles = new Set(meta.closeup_files || []);
  const closeupPlacer = () => {
    const layout = meta.closeup_layout || [];
    if (!layout.length || noImage) return "";
    const stage = h("div", { style: "position:relative;display:inline-block;max-width:320px;user-select:none;overflow:hidden;border-radius:6px" },
      h("img", { src: `${base}/file?path=${folder}/source.png&t=${Date.now()}`, style: "width:100%;display:block;border-radius:6px;opacity:.85" }));
    for (const c of layout) {
      const wide = c.style === "band" || c.style === "full";
      const chip = h("div", { title: `${c.label}（${c.style}）`, style: `position:absolute;cursor:${wide ? "ns-resize" : "move"};border:2px solid #ff5c93;background:rgba(255,92,147,.25);color:#fff;font-size:11px;text-align:center;` +
        (c.style === "full" ? "left:0;top:0;width:100%;height:100%;pointer-events:none;" : wide ? `left:0;width:100%;height:22%;top:${(c.y - 0.11) * 100}%;` : `width:${c.size * 100}%;aspect-ratio:1;left:${(c.x - c.size / 2) * 100}%;top:${c.y * 100}%;transform:translateY(-50%);border-radius:${c.style === "round" ? "50%" : "4px"};`) }, c.label);
      let drag = null;
      chip.onpointerdown = (e) => { drag = true; chip.setPointerCapture(e.pointerId); e.preventDefault(); };
      chip.onpointermove = (e) => {
        if (!drag) return;
        const r = stage.getBoundingClientRect(); const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
        if (wide) chip.style.top = `${(y - 0.11) * 100}%`; else { chip.style.left = `${(x - c.size / 2) * 100}%`; chip.style.top = `${y * 100}%`; }
        chip.dataset.pos = JSON.stringify([Math.round(x * 1000) / 1000, Math.round(y * 1000) / 1000]);
      };
      chip.onpointerup = () => {
        drag = null; if (!chip.dataset.pos) return;
        const list = JSON.parse(closeupsBox.value || "[]"); const item = list.find((q) => q.id === c.id);
        if (item) { item.pos = JSON.parse(chip.dataset.pos); closeupsBox.value = JSON.stringify(list, null, 2); say("特寫位置已改（按下面「儲存修改」才會存）"); }
      };
      stage.appendChild(chip);
    }
    return stage;
  };
  const closeupThumbs = plan && plan.closeups && plan.closeups.length ? plan.closeups.map((c) => h("div", { class: "card", style: "width:130px" },
    h("img", { src: `${base}/file?path=${folder}/closeup_${c.id}.png&t=${Date.now()}`, style: "width:100%", onerror: (e) => { e.target.replaceWith(h("div", { class: "muted small" }, "尚未生成")); } }),
    h("div", { class: "small" }, `${c.label}（${c.id}）`), h("div", { class: "small muted" }, `${c.view} · ${c.emotion} · ${c.style || (cuOpt.moods || {})[c.mood] || ""}`),
    genActions("closeup", c.id, "closeups", "特寫", cuFiles.has(c.id)))) : [];
  const htmlLinks = meta.built ? h("div", { class: "row", style: "gap:10px 14px;flex-wrap:wrap;align-items:center" },
    h("a", { href: `${base}/${meta.id}/html?t=${Date.now()}`, target: "_blank" }, "開啟預覽 HTML（一般向）"),
    h("a", { class: "sm", href: `${base}/${meta.id}/html?download=1&t=${Date.now()}` }, "⬇ 下載預覽 HTML"),
    (adultEnabled && meta.built.r18) ? h("a", { href: `${base}/${meta.id}/html?adult=true&t=${Date.now()}`, target: "_blank" }, "開啟成人向完整版 HTML") : "",
    (adultEnabled && meta.built.r18) ? h("a", { class: "sm", href: `${base}/${meta.id}/html?adult=true&download=1&t=${Date.now()}` }, "⬇ 下載完整版 HTML") : "") : h("div", { class: "muted small" }, "還沒有封裝。");

  /* ================= 版面：由上而下、由左而右，一步一個可折疊區塊 =================
     ① 素材 → ② 計畫 → ③ 對位 → ④ 生成素材（選用）→ ⑤ 封裝與輸出。
     按鈕顏色：藍＝這一步的主要動作；橘＝送到 ComfyUI 生成（要等）；紅框＝移除；灰＝一般。
     目前該做的那一步預設展開並標藍框，做完的標綠色勾，其餘折疊。 */
  avgStyle();
  const hasPlan = Boolean(plan);
  const placed = !needBoxes || confirmed;
  const cur = !hasPlan ? 2 : (noImage ? 2 : (!placed ? 3 : (meta.built ? 5 : 4)));
  const done = { 1: true, 2: hasPlan && !noImage, 3: hasPlan && placed, 4: false, 5: Boolean(meta.built) };
  const sub = (title, hint, open, ...kids) => h("details", { class: "avg-sub", open: open ? "" : null }, h("summary", {}, title, hint ? h("span", { class: "muted small" }, "　" + hint) : ""), h("div", { class: "avg-body" }, ...kids));
  const step = (n, title, hint, state, ...kids) => h("details", { class: `avg-step ${n === cur ? "cur" : ""} ${state === "done" ? "done" : ""}`, open: n === cur ? "" : null },
    h("summary", {}, h("span", { class: "avg-num" }, state === "done" ? "✓" : String(n)), h("strong", {}, title), h("span", { class: "muted small" }, hint),
      h("span", { class: "avg-state" }, state === "done" ? badge("完成", "ok") : state === "opt" ? badge("選用", "") : n === cur ? badge("現在做這步", "info") : "")),
    h("div", { class: "avg-body" }, ...kids));

  const topbar = h("details", { class: "avg-top" }, h("summary", {}, h("strong", {}, meta.title), " ", badge(meta.info.label, ""), " ",
      plan ? badge(plan.source === "llm" ? "AI 計畫" : plan.source === "edited" ? "已編輯" : "規則版", "info") : badge("尚無計畫", "warn"), " ",
      h("code", { class: "small" }, `avg/${meta.id}/`), h("span", { class: "muted small" }, "　▾ 切換或新增項目")),
    h("div", { class: "avg-cols", style: "margin-top:10px" }, createCard, list));

  /* ① 素材 */
  const s1 = step(1, "素材", "一張圖或一段文字", "done",
    h("div", { class: "avg-cols" },
      h("div", {}, noImage ? h("div", { class: "muted" }, "純文字項目：先在步驟 2 產生計畫（會寫出出圖提示詞），再出底圖。") : preview),
      h("div", {}, meta.prompt && meta.prompt.positive ? h("div", {}, h("div", { class: "small muted" }, "讀到的提示詞（用來判斷題材）"), h("pre", { class: "log", style: "max-height:220px;overflow:auto" }, meta.prompt.positive)) : h("div", { class: "muted small" }, "圖片裡沒有讀到提示詞。"),
        meta.mode === "text" && plan ? h("div", { class: "small" }, "出圖提示詞：", h("code", {}, plan.image_prompt || "（空）")) : "")));

  /* ② 計畫 */
  const s2 = step(2, "計畫", "氣氛、粒子、特效與劇本（AI 或規則）", done[2] ? "done" : "todo",
    h("div", { class: "avg-cols" },
      h("div", { class: "stack" },
        h("label", { class: "small" }, llmFlag, " 用 AI 寫（執行者看右側選單）"),
        h("label", { class: "small" }, diffFlag, " 要差分（眼口局部重繪；不勾就只用特效與表情特寫）"),
        adultEnabled ? h("label", { class: "small" }, rating, " 允許成人向差分") : "",
        h("div", { class: "row", style: "gap:8px;flex-wrap:wrap" }, btn(hasPlan ? "重新產生計畫" : "產生計畫", makePlan, hasPlan ? "" : "primary"),
          meta.mode === "text" && hasPlan ? btn("出底圖（ComfyUI）", async () => { track(await api(`${base}/${meta.id}/base`, { body: {} }), "底圖完成"); }, "gen") : ""),
        hasPlan ? h("div", { class: "small muted" }, "重新產生會覆蓋下面手動改過的內容。") : ""),
      hasPlan ? h("div", { class: "stack" },
        plan.llm_error ? h("div", { class: "small", style: "color:var(--bad, #b33)" }, `AI 失敗，已退回規則版：${plan.llm_error}`) : "",
        h("div", { class: "row small" }, "氣氛", moodBox, "粒子", particleBox),
        h("div", { class: "small muted" }, "氣氛／粒子／鏡頭／特效可用的名稱以 t2vn_cg 為準，不認得的會被略過。"),
        plan.dropped && plan.dropped.length ? h("div", { class: "small", style: "color:var(--bad, #b33)" }, plan.dropped.map((t) => h("div", {}, "已略過：" + t))) : "") : h("div", { class: "muted small" }, "按左邊的「產生計畫」開始。")),
    hasPlan ? sub("劇本（JSON，可直接改）", `${plan.script.length} 步`, false, scriptBox, h("div", { class: "row" }, btn("儲存修改", savePlan, "primary"))) : "");

  const locked = (n, title) => h("div", { class: "avg-step locked" }, h("div", { class: "avg-lock" }, h("span", { class: "avg-num" }, String(n)), h("strong", {}, title), h("span", { class: "muted small" }, "　先完成上一步")));
  let s3 = locked(3, "對位"), s4 = locked(4, "生成素材"), s5 = locked(5, "封裝與輸出");

  if (hasPlan) {
    /* ③ 對位：左邊圖、右邊操作 */
    s3 = step(3, "對位", "把框、光點、定位點拖到圖上對的位置", done[3] ? "done" : "todo",
      noImage ? h("div", { class: "muted small" }, "底圖還沒有，先在步驟 2 出底圖。") : h("div", { class: "avg-cols" },
        h("div", {}, editor ? editor.node : h("div", { class: "muted small" }, "這張圖沒有需要對位的框或光點。")),
        h("div", { class: "stack" },
          h("div", { class: "small muted" }, "拖框移動、拖右下角白方塊改大小。AI 看不到圖，位置只是猜的；框越小越準，超過整張圖 30% 的框做不出好結果。"),
          h("div", { class: "small", style: "line-height:1.7" },
            h("div", {}, h("b", {}, "彩色框"), "（沒有符號）＝差分：這塊會被局部重繪（眨眼、嘴型）。"),
            h("div", {}, h("b", {}, "✦ 光點"), "＝發光處：特效要放光的地方，例如機器人的感應器、眼燈、槍口、飾品。程式自動找「顏色特別亮或特別不同」的小區域，最多 3 個；不是重繪，只是在這裡疊光暈、閃光、色調、熄滅、結霜、燃燒。"),
            h("div", {}, h("b", {}, "◎ 定位點"), "＝斬擊打在刀尖、閃光在槍口、火花在命中點。")),
          anchorRow,
          needBoxes ? h("div", { class: "row" }, btn(confirmed ? "已確認（改了框要再按一次）" : "確認框位置", confirmBoxes, confirmed ? "" : "primary")) : h("div", { class: "small muted" }, "沒有差分框，不用確認。"),
          h("div", { class: "small" }, "✦ 光點：", spots.length ? spots.map((sp) => h("span", { style: "margin-right:8px;white-space:nowrap" }, `${sp.label || sp.id} `,
              btn("×", async () => { await api(`${base}/${meta.id}/plan`, { method: "PUT", body: { spots: spotsNow().filter((q) => q.id !== sp.id), anchors: anchorsNow(), boxes_confirmed: false } }); location.reload(); }, "danger"))) : "（沒有）",
            spots.length < 3 ? btn("＋新增光點", async () => {
              let n = 1; while (spots.some((q) => q.id === `spot${n}`)) n++;
              await api(`${base}/${meta.id}/plan`, { method: "PUT", body: { spots: [...spotsNow(), { id: `spot${n}`, label: `光點${n}`, box: [0.45, 0.4, 0.55, 0.48], color: "#5affdc" }], anchors: anchorsNow(), boxes_confirmed: false } }); location.reload();
            }) : "",
            h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;margin-bottom:6px" },
              btn("自動偵測部位（臉／眼／口／胸／下陰）", async () => {
                say("正在偵測部位並寫入定位點…");
                const det = await api(`${base}/${meta.id}/detect-parts`, { body: {} });
                const found = Object.keys(det.parts || {});
                toast(found.length ? `已偵測並寫入定位：${found.join("、")}` : "未偵測到部位", found.length ? "ok" : "warn");
                location.reload();
              }, "primary")),
            h("div", { class: "muted" }, "劇本用 glow／flare／tint／aura／snuff／frost／burn 加 \"spot\": \"spot1\" 指到它；光點不夠準就直接拖，或按 × 刪掉。")),
          needBoxes ? sub("標出眼睛／嘴的位置", "只給眨眼、嘴型這種很小的差分", false,
            h("div", { class: "small muted" }, "選一個差分，在圖上塗一小塊標出位置，可以非常小。情緒轉折請用步驟 4 的「表情特寫」。機器人／太空題材不用重繪，用 ✦ 光點加光效。"),
            h("div", { class: "row", style: "flex-wrap:wrap;gap:6px" }, plan.diffs.map((d) => btn(`${d.label || d.id}${masks.includes(d.id) ? " ✓" : ""}`, async () => brush(d)))), brushHost) : "",
          presets.length ? h("div", { class: "row", style: "flex-wrap:wrap;gap:6px" }, h("span", { class: "small" }, "加表情差分："), presets.map((pr) => btn(pr.label, async () => addPreset(pr)))) : "")));

    /* ④ 生成素材（選用） */
    const hasCu = Boolean(plan.closeups && plan.closeups.length);
    s4 = step(4, "生成素材", "差分圖、表情特寫、主體位移（都是選用，不要就跳過）", "opt",
      needBoxes ? sub("差分圖", `${plan.diffs.length} 個`, true,
        diffThumbs.length ? h("div", { style: "display:flex;gap:10px;flex-wrap:wrap" }, diffThumbs) : "",
        h("div", { class: "row" }, btn(needBoxes && !confirmed ? "先到步驟 3 確認框位置" : "生成差分（ComfyUI）", async () => {
          if (needBoxes && !confirmed) { say("請先在步驟 3 把每個框拖到對的地方，再按「確認框位置」。"); return; }
          track(await api(`${base}/${meta.id}/diffs`, { body: {} }), "差分完成");
        }, "gen"))) : "",
      sub("表情特寫（小分鏡）", hasCu ? `${plan.closeups.length} 個` : "AI 沒有給", hasCu,
        h("div", { class: "small muted" }, "情緒轉折用特寫：另外生成一張臉部特寫，在畫面浮出小框（像漫畫的特寫格），不用在原圖重畫臉。AI 決定視角、情緒、氣氛與大小；型式與位置由程式依氣氛決定，可拖動調整。視線跟著框的位置走（框在左朝右看、在右朝左、在下朝上、在最上緣朝下），所以拖動位置後要重新生成。背景固定為單純背景並排除其他人物。劇本步驟用 \"closeup\": \"<id>\" 顯示。"),
        h("div", { class: "avg-cols" }, h("div", {}, closeupPlacer()), h("div", {}, closeupsBox)),
        h("div", { class: "small muted" }, `view：${(cuOpt.views || []).join("／")}；emotion：${Object.keys(cuOpt.emotions || {}).join("／")}；mood：${Object.keys(cuOpt.moods || {}).join("／")}；size：${(cuOpt.sizes || []).join("／")}；side：${(cuOpt.sides || []).join("／")}；style：${(cuOpt.styles || []).join("／")}`),
        closeupThumbs.length ? h("div", { style: "display:flex;gap:10px;flex-wrap:wrap" }, closeupThumbs) : "",
        h("div", { class: "row" }, btn("儲存修改", savePlan, "primary"), btn("生成特寫圖（ComfyUI）", async () => { track(await api(`${base}/${meta.id}/closeups`, { body: {} }), "特寫完成"); }, "gen"))),
      subjectCard ? sub("主體位移（動作戲：背景不動、主體單獨移動）", subjectInfo.has_mask ? "已有主體遮罩" : "尚未設定", subjectInfo.has_mask, subjectCard) : "");

    /* ⑤ 封裝與輸出 */
    s5 = step(5, "封裝與輸出", "封裝成單檔 HTML，需要再匯出到 Ren'Py", done[5] ? "done" : "todo",
      h("div", { class: "row", style: "gap:8px;flex-wrap:wrap" }, btn("封裝 HTML", async () => { await api(`${base}/${meta.id}/build`, { body: {} }); say("已封裝"); location.reload(); }, "primary")),
      htmlLinks,
      sub("匯出到 Ren'Py", "選用", false,
        h("div", { class: "small" }, "Ren'Py 專案資料夾（裡面要有 game）：", projectInput),
        h("div", { class: "row" }, btn("匯出到 Ren'Py", async () => {
          const r = await api(`${base}/${meta.id}/export`, { body: { project: projectInput.value } });
          say(`已匯出 ${r.files.length} 個檔到 ${r.project}。劇本裡用 call ${r.label}` + (r.r18_label ? `（成人向：call ${r.r18_label}）` : ""));
        })),
        h("div", { class: "small muted" }, "Ren'Py 匯出目前只帶氣氛、粒子、差分與 flare／muzzle，其餘特效、特寫、主體位移不會帶過去。")));
  }

  const advanced = hasPlan ? h("details", { class: "avg-sub" }, h("summary", {}, "進階：直接改差分 JSON"), h("div", { class: "avg-body" }, diffsBox, h("div", { class: "row" }, btn("儲存修改", savePlan, "primary")))) : "";
  const footer = h("div", { class: "avg-foot", style: "display:none" }, status);

  ctx.view(h("h1", {}, "圖文差分 AVG"),
    h("p", { class: "muted small" }, "實驗功能：由上到下做 ① 素材 → ② 計畫 → ③ 對位 → ④ 生成素材（選用）→ ⑤ 封裝。差分只重畫框裡的像素，一般向 HTML 不含成人向差分；輸出在 avg/ 資料夾，不影響正式匯出。"),
    topbar, s1, s2, s3, s4, s5, advanced, footer);
}

function avgStyle() {
  if (document.getElementById("avg-style")) return;
  const el = document.createElement("style"); el.id = "avg-style";
  el.textContent = `
  .avg-top,.avg-step{border:1px solid var(--line);border-radius:10px;background:var(--paper);margin-bottom:12px}
  .avg-top>summary,.avg-step>summary{padding:10px 14px;cursor:pointer;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
  .avg-step.cur{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent)}
  .avg-step.locked{opacity:.55;padding:0}
  .avg-lock{padding:10px 14px;display:flex;gap:10px;align-items:center}
  .avg-num{display:inline-flex;width:24px;height:24px;border-radius:50%;background:var(--line);align-items:center;justify-content:center;font-size:13px;font-weight:700}
  .avg-step.cur .avg-num{background:var(--accent);color:#fff}
  .avg-step.done .avg-num{background:#1f9d55;color:#fff}
  .avg-state{margin-left:auto}
  .avg-body{padding:4px 14px 14px;display:flex;flex-direction:column;gap:10px}
  .avg-top>.avg-cols{padding:0 14px 14px}
  .avg-sub{border-top:1px dashed var(--line);margin:0 14px}
  .avg-sub>summary{cursor:pointer;padding:8px 0;font-weight:600}
  .avg-sub>.avg-body{padding:0 0 12px}
  .avg-step>.avg-sub:first-of-type{margin-top:0}
  .avg-cols{display:grid;grid-template-columns:minmax(260px,5fr) minmax(300px,6fr);gap:16px;align-items:start}
  @media (max-width:820px){.avg-cols{grid-template-columns:1fr}}
  button.gen{background:#d9822b;color:#fff;border-color:#d9822b}
  button.gen:disabled,button.primary:disabled{opacity:.5}
  button.danger{background:transparent;color:#c0392b;border-color:#c0392b}
  .avg-foot{position:sticky;bottom:0;background:var(--paper);border:1px solid var(--line);border-radius:10px;padding:6px 14px;margin-top:12px;z-index:5}`;
  document.head.appendChild(el);
}
