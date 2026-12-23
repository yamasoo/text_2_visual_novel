/* 視覺實驗室：單張圖出動圖。一張圖（人物＋場景）→ 視差、粒子、光線的單檔 HTML，可另存 Wallpaper Engine 專案。#/lab/single[/<id>] */
"use strict";

const singleTrackers = new Set();

FE.PAGES["lab/single"] = async (ctx) => {
  const base = "/api/lab/single";
  const stopAll = () => { for (const t of singleTrackers) t.close(); singleTrackers.clear(); };
  stopAll();
  ctx.signal.addEventListener("abort", stopAll, { once: true });
  ctx.crumbs([{ label: "書架", href: "#/" }, { label: "視覺實驗室" }, { label: "單圖動態場景" }]);

  const data = await api(base, { signal: ctx.signal });
  const wanted = (ctx.args && ctx.args[0]) || "";
  const item = data.items.find((i) => i.id === wanted) || data.items[0] || null;
  const opts = data.options;
  const go = (id) => { location.hash = `#/lab/single${id ? "/" + id : ""}`; };
  const status = h("div", { class: "small", style: "min-height:1.4em;margin-top:6px" });
  const say = (t) => { status.textContent = t; };
  const toB64 = (blob) => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = no; r.readAsDataURL(blob); });

  /* ---- 新增 ---- */
  const nameInput = h("input", { placeholder: "名稱（選填）", style: "width:100%" });
  const fileInput = h("input", { type: "file", accept: "image/png,image/jpeg,image/webp" });
  const createCard = h("div", { class: "card" }, h("h3", {}, "新增一張圖"),
    h("div", { class: "stack" }, nameInput, fileInput,
      h("button", { onclick: async () => {
        try {
          const file = fileInput.files[0];
          if (!file) throw new Error("請先選一張圖");
          const made = await api(base, { body: { name: nameInput.value || file.name.replace(/\.[^.]+$/, ""), image_b64: await toB64(file) } });
          go(made.id);
        } catch (e) { fail(e); }
      } }, "建立")));
  const list = h("div", { class: "card" }, h("h3", {}, "清單"),
    data.items.length ? h("div", { class: "stack" }, data.items.map((i) => h("div", { class: "row" },
      h("a", { href: `#/lab/single/${i.id}`, style: item && i.id === item.id ? "font-weight:600" : "" }, i.title),
      i.has_mask ? badge("有遮罩", "info") : badge("無遮罩", ""), i.has_scene ? badge("已做成", "ok") : "")))
      : h("div", { class: "muted small" }, "還沒有項目。"));

  const intro = h("p", { class: "muted small" }, "把一張人物＋場景的圖做成動態場景：整張圖做視差、粒子、光線。有人物遮罩時，人物會再單獨呼吸、擺動（頭髮、衣服另有擺動遮罩可選）。不依附任何作品。");
  if (!item) { ctx.view(h("h1", {}, "單圖動態場景"), intro, createCard, list); return; }

  /* ---- 遮罩：自動／手動（上傳或塗） ---- */
  const imgUrl = (name) => `${base}/file?path=${item.id}/${name}&t=${Date.now()}`;
  const busy = (flag) => { for (const b of document.querySelectorAll(".single-btn")) b.disabled = flag; };
  const btn = (text, fn, cls) => h("button", { class: `sm single-btn ${cls || ""}`, onclick: async () => { busy(true); try { await fn(); } catch (e) { fail(e); } finally { busy(false); } } }, text);

  const KIND = {   // 筆刷種類：顏色、檔名、有沒有舊的、按鈕字
    mask: { col: [255, 59, 107], file: "mask.png", has: item.has_mask, save: "儲存人物遮罩", done: "人物遮罩已存" },
    motion: { col: [45, 127, 249], file: "motion.png", has: item.has_motion, save: "儲存擺動遮罩", done: "擺動遮罩已存" },
    jiggle: { col: [186, 68, 255], file: "jiggle.png", has: item.has_jiggle, save: "儲存局部彈性遮罩", done: "局部彈性遮罩已存" },
    eyes: { col: [255, 170, 0], file: "face_eyes_mask.png", has: (item.face_masks || []).includes("eyes"), save: "儲存眼睛區域", done: "眼睛區域已存" },
    mouth: { col: [0, 190, 120], file: "face_mouth_mask.png", has: (item.face_masks || []).includes("mouth"), save: "儲存嘴巴區域", done: "嘴巴區域已存" },
  };
  const hex = (c) => `rgb(${c[0]},${c[1]},${c[2]})`;

  function painter(kind) {
    const [w, h0] = item.size, scale = Math.min(1, 640 / w);
    const view = h("canvas", { width: Math.round(w * scale), height: Math.round(h0 * scale), style: "display:block;max-width:100%;touch-action:none;cursor:crosshair" });
    const paint = document.createElement("canvas"); paint.width = view.width; paint.height = view.height;
    const img = new Image(); img.src = imgUrl("source.png");
    const K = KIND[kind];
    const existing = K.has ? Object.assign(new Image(), { src: imgUrl(K.file) }) : null;
    const size = h("input", { type: "range", min: 4, max: 80, value: 24 });
    let erase = false, down = false, last = null;
    const redraw = () => {
      const g = view.getContext("2d");
      g.clearRect(0, 0, view.width, view.height);
      if (img.complete) g.drawImage(img, 0, 0, view.width, view.height);
      g.globalAlpha = 0.5; g.drawImage(paint, 0, 0); g.globalAlpha = 1;
    };
    const stroke = (x, y) => {
      const g = paint.getContext("2d");
      g.lineCap = g.lineJoin = "round"; g.lineWidth = Number(size.value);
      g.globalCompositeOperation = erase ? "destination-out" : "source-over";
      g.strokeStyle = hex(K.col);
      g.beginPath(); g.moveTo(last ? last[0] : x, last ? last[1] : y); g.lineTo(x, y); g.stroke();
      last = [x, y]; redraw();
    };
    const pos = (e) => { const r = view.getBoundingClientRect(); return [(e.clientX - r.left) * view.width / r.width, (e.clientY - r.top) * view.height / r.height]; };
    view.addEventListener("pointerdown", (e) => { down = true; last = null; view.setPointerCapture(e.pointerId); stroke(...pos(e)); });
    view.addEventListener("pointermove", (e) => { if (down) stroke(...pos(e)); });
    view.addEventListener("pointerup", () => { down = false; last = null; });
    img.onload = () => { if (existing && !existing.complete) return; redraw(); };
    if (existing) existing.onload = () => {   // 把舊遮罩（白＝要的）轉成色塊接著塗
      const t = document.createElement("canvas"); t.width = paint.width; t.height = paint.height;
      const tg = t.getContext("2d"); tg.drawImage(existing, 0, 0, t.width, t.height);
      const px = tg.getImageData(0, 0, t.width, t.height), out = paint.getContext("2d").createImageData(t.width, t.height);
      const col = K.col;
      for (let i = 0; i < px.data.length; i += 4) if (px.data[i] > 127) { out.data[i] = col[0]; out.data[i + 1] = col[1]; out.data[i + 2] = col[2]; out.data[i + 3] = 255; }
      paint.getContext("2d").putImageData(out, 0, 0); redraw();
    };
    async function save() {
      const m = document.createElement("canvas"); m.width = item.size[0]; m.height = item.size[1];
      const g = m.getContext("2d"); g.fillStyle = "#000"; g.fillRect(0, 0, m.width, m.height);
      const tmp = document.createElement("canvas"); tmp.width = m.width; tmp.height = m.height;
      const tg = tmp.getContext("2d"); tg.drawImage(paint, 0, 0, tmp.width, tmp.height);
      const px = tg.getImageData(0, 0, tmp.width, tmp.height);
      for (let i = 0; i < px.data.length; i += 4) { const on = px.data[i + 3] > 80 ? 255 : 0; px.data[i] = px.data[i + 1] = px.data[i + 2] = on; px.data[i + 3] = 255; }
      g.putImageData(px, 0, 0);
      await api(`${base}/${item.id}/mask/${kind}`, { method: "PUT", body: { image_b64: m.toDataURL("image/png") } });
      say(K.done); location.reload();
    }
    const node = h("div", { class: "stack" }, view,
      h("div", { class: "row small" }, "筆刷大小", size,
        h("label", {}, h("input", { type: "checkbox", onchange: (e) => { erase = e.target.checked; } }), " 橡皮擦"),
        btn("清空畫布", () => { paint.getContext("2d").clearRect(0, 0, paint.width, paint.height); redraw(); }),
        btn(K.save, save, "primary")));
    return node;
  }

  const paintHost = h("div", {});
  const HINT = {
    mask: "用筆刷把「人物」塗起來（紅色＝人物）。邊緣不用很準，內縮、羽化會自動處理。",
    motion: "把會隨風擺動的「頭髮、衣服」塗起來（藍色）。",
    jiggle: "把會隨律動與喘息產生軟彈晃動的區域塗起來（紫色＝局部彈性 jiggle_mask，NSFW 動態模式專用）。",
    eyes: "把「眼睛」塗起來（橘色）。臉是斜的就順著斜的塗，兩隻眼睛塗在同一張遮罩裡；只塗眼睛本身，不要塗到整張臉。",
    mouth: "把「嘴巴」塗起來（綠色），順著嘴的形狀塗。",
  };
  const showPainter = (kind) => { paintHost.replaceChildren(h("div", { class: "small muted" }, HINT[kind]), painter(kind)); };
  const upload = (kind) => h("input", { type: "file", accept: "image/png,image/jpeg", onchange: async (e) => {
    const f = e.target.files[0]; if (!f) return;
    try { await api(`${base}/${item.id}/mask/${kind}`, { method: "PUT", body: { image_b64: await toB64(f) } }); say("遮罩已上傳（白＝要的部分）"); location.reload(); } catch (err) { fail(err); }
  } });

  function track(job, doneText, trackOpts) {
    const tOpts = trackOpts || {};
    Panel.attach(job.id); busy(true); say(tOpts.startText || "進行中…（請看右側任務面板）");
    const tracker = FE.jobs.watch(job.id, { base: "/api/fe-jobs", onupdate: () => {}, onend: (ended) => {
      singleTrackers.delete(tracker); busy(false);
      if (ended.status === "done") {
        say(doneText);
        toast(doneText, "ok");
        location.reload();
        return;
      }
      const logs = Array.isArray(ended.log) ? ended.log : [];
      const errLine = [...logs].reverse().find((l) => typeof l === "string" && l.startsWith("error:")) || "";
      const detail = (ended.error || errLine.replace(/^error:\s*/, "") || ended.note || "沒有完成，請看右側任務面板紀錄").trim();
      say(`沒有完成：${detail}`);
      toast(detail, "err");
      if (typeof tOpts.onError === "function") tOpts.onError(detail);
    } });
    singleTrackers.add(tracker);
  }

  /* ---- 設定與輸出 ---- */
  const adultEnabled = Boolean((window.T2VN_FEATURES || {}).adult_mode);
  const sel = (items, value) => h("select", {}, items.map((o) => h("option", { value: o.id, selected: o.id === value }, o.label)));
  const o = item.options || {};
  const fxAnchors = JSON.parse(JSON.stringify(o.fx_anchors || {}));
  let pickTarget = "";
  const ANCHOR_META = {
    blush: { label: "臉紅", color: "#ff5c93" },
    splash: { label: "飛濺", color: "#38bdf8" },
    loupe: { label: "放大鏡", color: "#f59e0b" },
  };
  const anchorOverlay = h("div", { style: "position:absolute;inset:0;pointer-events:none" });
  const anchorStatus = h("span", { class: "small muted" }, "");
  const renderAnchors = () => {
    const dots = [];
    const summary = [];
    for (const [k, m] of Object.entries(ANCHOR_META)) {
      const pt = fxAnchors[k];
      if (!Array.isArray(pt) || pt.length < 2) continue;
      const x = Math.max(0, Math.min(1, Number(pt[0])));
      const y = Math.max(0, Math.min(1, Number(pt[1])));
      summary.push(`${m.label}(${Math.round(x * 100)}%,${Math.round(y * 100)}%)`);
      dots.push(h("div", {
        style: `position:absolute;left:${(x * 100).toFixed(2)}%;top:${(y * 100).toFixed(2)}%;transform:translate(-50%,-50%);width:14px;height:14px;border-radius:50%;background:${m.color};border:2px solid #fff;box-shadow:0 0 6px rgba(0,0,0,.6)`,
      }, h("span", {
        style: `position:absolute;left:16px;top:-4px;white-space:nowrap;font-size:11px;font-weight:700;color:#fff;background:${m.color};padding:1px 5px;border-radius:4px`,
      }, m.label)));
    }
    anchorOverlay.replaceChildren(...dots);
    anchorStatus.textContent = pickTarget
      ? `正在指定「${ANCHOR_META[pickTarget].label}」位置：請點擊下方預覽圖`
      : (summary.length ? `已指定位置：${summary.join(" · ")}` : "未指定時自動用臉部偵測／預設位置");
  };
  const previewImg = h("img", {
    src: imgUrl("source.png"),
    style: "display:block;width:auto;height:auto;max-width:100%;max-height:420px;object-fit:contain;border-radius:6px",
    onclick: (e) => {
      if (!pickTarget) return;
      const r = previewImg.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const x = Math.max(0, Math.min(1, Number(((e.clientX - r.left) / r.width).toFixed(3))));
      const y = Math.max(0, Math.min(1, Number(((e.clientY - r.top) / r.height).toFixed(3))));
      fxAnchors[pickTarget] = [x, y];
      pickTarget = "";
      previewImg.style.cursor = "";
      renderAnchors();
    },
  });
  const previewStage = h("div", { style: "position:relative;display:inline-block;align-self:flex-start;max-width:100%" }, previewImg, anchorOverlay);
  const pickBtn = (key, cls) => h("button", {
    class: `sm ${cls || ""}`,
    onclick: () => {
      pickTarget = pickTarget === key ? "" : key;
      previewImg.style.cursor = pickTarget ? "crosshair" : "";
      renderAnchors();
    },
  }, `點圖定「${ANCHOR_META[key].label}」`);
  renderAnchors();
  const presetSel = sel(opts.presets, o.preset || "clear");
  const moodSel = sel([{ id: "", label: "依預設" }, ...opts.moods], o.mood || "");
  const fitSel = sel([
    { id: "auto", label: "自動（直圖完整／橫圖填滿）" },
    { id: "fit", label: "完整顯示（直圖不裁切）" },
    { id: "cover", label: "填滿畫面" },
  ], o.fit_mode || "auto");
  const wind = h("input", { type: "range", min: 0, max: 5, step: 1, value: o.wind ?? 1 });
  const windText = h("span", { class: "small" }, String(wind.value));
  wind.addEventListener("input", () => { windText.textContent = wind.value; });
  const fxScale = h("input", { type: "range", min: 0.4, max: 2.2, step: 0.05, value: o.fx_scale ?? 1.0 });
  const fxScaleText = h("span", { class: "small" }, `${Math.round(Number(fxScale.value) * 100)}%`);
  fxScale.addEventListener("input", () => { fxScaleText.textContent = `${Math.round(Number(fxScale.value) * 100)}%`; });
  const useMask = h("input", { type: "checkbox", checked: o.use_mask !== false });
  const we = h("input", { type: "checkbox", checked: Boolean(o.wallpaper_engine) });
  const adultFx = h("input", { type: "checkbox", checked: Boolean(adultEnabled && o.adult_fx) });
  const rhythmSel = sel([
    { id: "0", label: "0 停" }, { id: "1", label: "1 慢" }, { id: "2", label: "2 中" }, { id: "3", label: "3 快" }, { id: "4", label: "4 衝刺" },
  ], String(o.rhythm ?? 1));
  const nsfwLoopSel = sel([
    { id: "", label: "（手動控制）" },
    ...(o.loop_timeline && o.loop_timeline.length ? [{ id: "custom_prompt", label: o.loop_title || "✨ Prompt 專屬編排" }] : []),
    { id: "auto_escalate", label: "自動漸進演進（慢試探→升溫→衝刺→高潮→餘韻）" },
    { id: "cowgirl", label: "騎乘上下（90° 高彈性＋漸進高潮）" },
    { id: "doggystyle", label: "後入斜衝（30° 斜推＋推近衝擊＋速度線）" },
    { id: "missionary", label: "壓倒親密（65° 前推＋心跳＋漸強臉紅）" },
    { id: "oral_service", label: "口部侍奉（低幅高頻＋臉部特寫＋臉紅）" },
    { id: "foreplay_tease", label: "前戲挑逗（無抽插・深呼吸＋心跳＋臉紅）" },
    { id: "climax_loop", label: "高潮衝刺（高速＋定時閃白＋飛濺＋放射模糊）" },
    { id: "afterglow_rest", label: "事後餘韻（慢喘息＋柔微臉紅＋靜謐心跳）" },
  ], o.nsfw_loop || (o.loop_timeline && o.loop_timeline.length ? "custom_prompt" : "auto_escalate"));
  const promptTa = h("textarea", {
    rows: 2,
    style: "width:100%;font-family:monospace;font-size:12px",
    placeholder: "自動從 PNG metadata 讀取（或手動貼上原圖 Prompt，供自動配對體位／AI 編排專屬循環）",
  }, item.prompt || "");
  const loopStatus = h("div", { class: "small muted" },
    (o.loop_timeline && o.loop_timeline.length) ? `已存專屬循環「${o.loop_title || "Prompt 專屬編排"}」（${o.loop_timeline.length} 段）` : "");
  const out = h("div", { class: "small", style: "margin-top:8px" });
  const facePrompt = h("input", { placeholder: "這張圖的提示詞（選填，例：1girl, silver hair, blue eyes）", style: "min-width:260px;flex:1" });
  const faceStrength = h("input", { type: "range", min: 0.3, max: 0.8, step: 0.05, value: 0.5 });
  const faceStrengthText = h("span", { class: "small" }, "0.5");
  faceStrength.addEventListener("input", () => { faceStrengthText.textContent = faceStrength.value; });
  const showResult = (r) => out.replaceChildren(
    h("div", { class: "row", style: "gap:10px;flex-wrap:wrap;align-items:center" },
      h("a", { href: `${base}/${item.id}/scene?v=${Date.now()}`, target: "_blank" }, "開啟動態場景（新分頁）"),
      h("a", { class: "sm", href: `${base}/${item.id}/scene?download=1&v=${Date.now()}` }, "⬇ 下載單檔 HTML（可分享）"),
      r && r.adult_fx ? badge(r.face_detected ? "NSFW 特效 · 已自動偵測臉部" : "NSFW 特效", "warn") : ""),
    r && r.note ? h("div", { style: "color:var(--bad,#b33)" }, r.note) : "",
    r && r.wallpaper_engine ? h("div", {}, `Wallpaper Engine 專案：${r.wallpaper_engine}（在 Wallpaper Engine 編輯器「開啟既有專案」選 project.json）`) : "");
  if (item.has_scene) showResult(null);
  const maskLabel = { none: "沒有遮罩（只做視差與粒子）", auto: "自動遮罩", manual: "手動遮罩" }[item.mask_source] || "";

  ctx.view(h("h1", {}, "單圖動態場景"), intro,
    h("div", { style: "display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start" },
      h("div", { style: "flex:2;min-width:340px" },
        foldCard(`目前素材 · ${item.title}`, { tone: "main", open: true, badge: `${item.size[0]}×${item.size[1]}`, badgeKind: "info" },
          h("div", { class: "row", style: "flex-wrap:wrap;gap:6px" },
            h("code", { class: "small" }, `works/_lab/single/${item.id}/`),
            badge(maskLabel, item.has_mask ? "info" : ""),
            item.has_jiggle ? badge("有彈性遮罩", "warn") : "",
            (item.detected_parts && Object.keys(item.detected_parts).length) ? badge(`已偵測：${Object.keys(item.detected_parts).join(" / ")}`, "ok") : ""),
          h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center" },
            btn("自動偵測部位（臉／眼／口／胸／下陰）", async () => {
              say("正在偵測部位…");
              const det = await api(`${base}/${item.id}/detect-parts`, { body: { make_jiggle: adultEnabled } });
              Object.assign(fxAnchors, det.fx_anchors || {});
              renderAnchors();
              const found = Object.keys(det.parts || {});
              const msg = found.length
                ? `已偵測：${found.join("、")}${det.jiggle_saved ? "（已自動產生彈性遮罩 jiggle.png）" : ""}`
                : "未偵測到部位";
              say(msg + (adultEnabled && !det.body_model_ready ? "；提示：可到「設定 → 一般與路徑 → 建議安裝的模型」一鍵下載 NudeNet 偵測胸／下陰" : ""));
              toast(msg, found.length ? "ok" : "warn");
              if (det.jiggle_saved) setTimeout(() => location.reload(), 900);
            }, "primary"),
            pickBtn("blush", "adult"),
            adultEnabled ? pickBtn("splash", "adult") : "",
            pickBtn("loupe", "primary"),
            h("button", { class: "sm ghost", onclick: () => { for (const k of Object.keys(fxAnchors)) delete fxAnchors[k]; pickTarget = ""; previewImg.style.cursor = ""; renderAnchors(); } }, "重設位置"),
            anchorStatus),
          previewStage,
          item.has_mask ? h("details", {}, h("summary", { class: "small" }, "看人物遮罩（白＝人物）"), h("img", { src: imgUrl("mask.png"), style: "align-self:flex-start;width:auto;height:auto;max-width:100%;max-height:300px;object-fit:contain;background:#000" })) : ""),
        foldCard("① 人物／擺動／彈性遮罩（選用）", { tone: "gen", open: true, hint: "橘＝送 ComfyUI，紅＝移除" },
          h("div", { class: "small muted" }, "有遮罩時，人物會單獨呼吸、擺動，背景只做視差；沒有遮罩就整張一起動。"),
          h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;margin-top:6px" },
            btn("自動人物遮罩（ComfyUI）", async () => { track(await api(`${base}/${item.id}/auto-mask`, { body: {} }), "自動遮罩完成"); }, "gen"),
            btn("手動：用筆刷塗人物", async () => showPainter("mask"), "primary"),
            h("label", { class: "small" }, "上傳 ", upload("mask")),
            item.has_mask ? btn("移除遮罩", async () => { await api(`${base}/${item.id}/mask/mask`, { method: "DELETE" }); location.reload(); }, "danger") : ""),
          h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;margin-top:8px" },
            h("span", { class: "small" }, "擺動遮罩（頭髮／衣服）："),
            btn("筆刷塗擺動", async () => showPainter("motion"), "primary"), h("label", { class: "small" }, "上傳 ", upload("motion")),
            item.has_motion ? btn("移除", async () => { await api(`${base}/${item.id}/mask/motion`, { method: "DELETE" }); location.reload(); }, "danger") : ""),
          adultEnabled ? h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;margin-top:8px" },
            h("span", { class: "small" }, "局部彈性遮罩（jiggle，NSFW）："),
            btn("筆刷塗彈性區", async () => showPainter("jiggle"), "adult"), h("label", { class: "small" }, "上傳 ", upload("jiggle")),
            item.has_jiggle ? btn("移除", async () => { await api(`${base}/${item.id}/mask/jiggle`, { method: "DELETE" }); location.reload(); }, "danger") : "") : "",
          paintHost),
        foldCard("② 眼睛、嘴巴（眨眼與說話，選用）", { tone: "ai", open: false },
          h("div", { class: "small muted" }, "用筆刷塗出眼睛、嘴巴的位置，ComfyUI 局部重繪成「閉眼」「張嘴」圖層。"),
          h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;margin-top:6px" },
            h("span", { class: "small" }, "眼睛："), btn("塗眼睛", async () => showPainter("eyes"), "primary"),
            (item.face_masks || []).includes("eyes") ? btn("移除", async () => { await api(`${base}/${item.id}/mask/eyes`, { method: "DELETE" }); location.reload(); }, "danger") : "",
            item.face_layers && item.face_layers.includes("eyes") ? badge("已生成", "ok") : "",
            h("span", { class: "small", style: "margin-left:10px" }, "嘴巴："), btn("塗嘴巴", async () => showPainter("mouth"), "primary"),
            (item.face_masks || []).includes("mouth") ? btn("移除", async () => { await api(`${base}/${item.id}/mask/mouth`, { method: "DELETE" }); location.reload(); }, "danger") : "",
            item.face_layers && item.face_layers.includes("mouth") ? badge("已生成", "ok") : ""),
          h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;margin-top:8px" },
            facePrompt, h("label", { class: "small" }, "重繪強度 ", faceStrength, " ", faceStrengthText),
            btn("生成眼口圖層（ComfyUI）", async () => {
              const parts = (item.face_masks || []);
              if (!parts.length) throw new Error("請先塗眼睛或嘴巴的區域並儲存");
              track(await api(`${base}/${item.id}/faces`, { body: { parts, prompt: facePrompt.value, strength: Number(faceStrength.value) } }), "眼口圖層完成，請再按「做成動態場景」");
            }, "gen")),
          item.face_layers && item.face_layers.length ? h("div", { class: "row", style: "gap:10px;margin-top:8px" },
            item.face_layers.map((k) => h("div", { class: "small" }, k === "eyes" ? "閉眼圖層" : "張嘴圖層",
              h("div", {}, h("img", { src: imgUrl(`face_${k}.png`), style: "max-width:240px;max-height:160px;background:#555;border-radius:4px" }))))) : ""),
        foldCard("③ 封裝動態場景", { tone: "out", open: true },
          h("div", { class: "row", style: "flex-wrap:wrap;gap:8px 14px" },
            h("label", {}, "版面比率 ", fitSel),
            h("label", {}, "粒子預設 ", presetSel), h("label", {}, "氣氛 ", moodSel), h("span", {}, "風力 ", wind, " ", windText),
            h("label", {}, useMask, " 使用人物遮罩"), h("label", {}, we, " 同時輸出 Wallpaper Engine")),
          adultEnabled ? h("div", { class: "stack", style: "gap:8px;padding:8px 10px;border-radius:8px;background:color-mix(in srgb,#e84393 10%,transparent)" },
            h("div", { class: "row", style: "flex-wrap:wrap;gap:10px;align-items:center" },
              h("label", { class: "small", style: "font-weight:600" }, adultFx, " 啟用 NSFW 動態特效（膚色臉紅／律動／彈性／飛濺／放大框／多段演進循環）"),
              h("label", { class: "small" }, "循環編排 ", nsfwLoopSel),
              h("label", { class: "small" }, "預設律動 ", rhythmSel),
              h("span", { class: "small" }, "特效大小 ", fxScale, " ", fxScaleText)),
            promptTa,
            h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center" },
              btn("WD14 反推標籤（0 VRAM）", async () => {
                loopStatus.textContent = "正在用本機 WD14 ONNX 反推圖片標籤…";
                const r = await api(`${base}/${item.id}/wd14-tag`, { body: {} });
                promptTa.value = r.prompt || "";
                loopStatus.textContent = `✔ WD14 已反推 ${r.tags ? r.tags.length : 0} 個標籤（${r.model || "wd14"}）`;
                toast("WD14 標籤反推完成", "ok");
              }, "gen"),
              btn("依 Prompt 自動配對體位", async () => {
                const r = await api(`${base}/${item.id}/plan-loop`, { body: { prompt: promptTa.value, use_llm: false } });
                nsfwLoopSel.value = r.nsfw_loop;
                loopStatus.textContent = `✔ 已依 Prompt 配對體位預設：${r.nsfw_loop}`;
                toast(`已配對：${r.nsfw_loop}`, "ok");
              }, "primary"),
              btn("AI 依 Prompt 編排專屬循環", async () => {
                loopStatus.textContent = "AI 正在依原圖 Prompt 編排多段循環時間軸…";
                const r = await api(`${base}/${item.id}/plan-loop`, { body: { prompt: promptTa.value, use_llm: true, executor: window.Executors ? Executors.value() : "" } });
                if (r.llm_error) toast("AI 失敗已退回體位配對：" + r.llm_error, "warn");
                else toast(`已生成專屬循環「${r.loop_title}」（${(r.loop_timeline || []).length} 段）`, "ok");
                location.reload();
              }, "adult"),
              loopStatus)) : "",
          h("p", {}, btn("做成動態場景", async () => {
            say("組合中…");
            const r = await api(`${base}/${item.id}/build`, {
              body: {
                preset: presetSel.value, mood: moodSel.value, wind: Number(wind.value),
                use_mask: useMask.checked, wallpaper_engine: we.checked,
                fit_mode: fitSel.value, adult_fx: adultEnabled && adultFx.checked,
                rhythm: Number(rhythmSel.value), nsfw_loop: nsfwLoopSel.value,
                fx_anchors: fxAnchors, fx_scale: Number(fxScale.value),
              },
            });
            showResult(r); say("完成");
          }, "ok")), out, status,
          (() => {
            const rFmt = h("select", {}, [["mp4", "MP4（H.264）"], ["webm", "WebM（VP9）"], ["gif", "GIF 動圖"], ["webp", "WebP 動圖"]].map(([v, l]) => h("option", { value: v }, l)));
            const rSec = h("input", { type: "number", min: 1, max: 60, step: 1, value: 6, style: "width:66px" });
            const rFps = h("select", {}, [[24, "24 fps"], [30, "30 fps"], [16, "16 fps"]].map(([v, l]) => h("option", { value: v }, l)));
            const rSize = h("select", {}, [
              ["source", `跟隨原圖（${item.size[0]}×${item.size[1]}）`],
              ["1280x720", "1280×720（720p）"],
              ["1920x1080", "1920×1080（1080p）"],
            ].map(([v, l]) => h("option", { value: v }, l)));
            const renders = item.renders || [];
            const latest = renders[0] || null;
            const previewNode = latest
              ? (latest.format === "mp4" || latest.format === "webm"
                  ? h("video", {
                      src: `${base}/${item.id}/video?name=${encodeURIComponent(latest.name)}&v=${Date.now()}`,
                      loop: true, controls: true, muted: true, playsinline: true,
                      style: "display:block;max-width:100%;max-height:360px;border-radius:6px;margin-top:8px;background:#000",
                    })
                  : h("img", {
                      src: `${base}/${item.id}/video?name=${encodeURIComponent(latest.name)}&v=${Date.now()}`,
                      style: "display:block;max-width:100%;max-height:360px;border-radius:6px;margin-top:8px",
                    }))
              : "";
            const renderLinks = renders.length
              ? h("div", { class: "row small", style: "flex-wrap:wrap;gap:8px;margin-top:6px" },
                  h("span", { class: "muted" }, "已輸出："),
                  ...renders.slice(0, 6).map((rf) => h("a", {
                    href: `${base}/${item.id}/video?name=${encodeURIComponent(rf.name)}&download=1`,
                  }, `⬇ ${rf.name}（${rf.size_kb} KB）`)))
              : "";
            return h("div", { style: "margin-top:12px;padding-top:10px;border-top:1px dashed var(--line)" },
              h("div", { class: "small", style: "font-weight:600;margin-bottom:6px" }, "輸出無縫循環影片／動圖（0 VRAM · Playwright + ffmpeg）"),
              h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;align-items:center" },
                h("label", { class: "small" }, "格式 ", rFmt),
                h("label", { class: "small" }, "秒數 ", rSec),
                h("label", { class: "small" }, "幀率 ", rFps),
                h("label", { class: "small" }, "解析度 ", rSize),
                btn("輸出影片／動圖", async () => {
                  const j = await api(`${base}/${item.id}/render`, {
                    body: {
                      format: rFmt.value,
                      seconds: Number(rSec.value) || 6,
                      fps: Number(rFps.value) || 24,
                      size: rSize.value,
                    },
                  });
                  track(j, "影片／動圖輸出完成");
                }, "primary")),
              renderLinks,
              previewNode);
          })(),
          (() => {
            const pDur = h("input", { type: "number", min: 2, max: 15, step: 1, value: 5, style: "width:64px" });
            const pSize = h("select", {}, [
              ["auto", "自動安全畫布（保留原比例 ~0.44MP，16GB 穩）"],
              ["auto_hd", "自動進階畫布（保留原比例 ~0.60MP）"],
              ["832x480", "832×480（16:9 橫圖）"],
              ["736x576", "736×576（4:3 橫圖）"],
              ["576x736", "576×736（3:4 直圖）"],
              ["480x832", "480×832（9:16 直圖）"],
              ["640x640", "640×640（1:1 方形）"],
              ["1344x768", "1344×768（16:9 高解析／高 VRAM）"],
              ["768x1344", "768×1344（9:16 高解析／高 VRAM）"],
            ].map(([v, l]) => h("option", { value: v }, l)));
            const pSteps = h("input", { type: "number", min: 1, max: 100, step: 1, placeholder: "自動", style: "width:64px" });
            const pTurbo = h("input", { type: "checkbox", checked: true });
            pTurbo.addEventListener("change", () => {
              pSteps.value = "";
            });
            const pTiledVae = h("input", { type: "checkbox", checked: true });
            const pAudioMode = h("select", {}, [
              ["off", "靜音（推薦：後製接 TTS/配樂）"],
              ["ambient", "僅環境音（關人聲/配樂）"],
              ["full", "原生影音（關 Turbo 較穩）"],
            ].map(([v, l]) => h("option", { value: v }, l)));
            const pMotionPreset = h("select", {}, [
              ["gentle_idle", "輕微呼吸／髮絲飄動"],
              ["forward_back", "前後律動／推進往復"],
              ["vertical_bounce", "上下起伏／垂直律動"],
              ["side_sway", "左右搖擺／橫向律動"],
              ["lean_in", "向前傾身／靠近鏡頭"],
              ["lean_back", "向後仰身／遠離鏡頭"],
              ["circular_roll", "環狀起伏／柔波轉動"],
              ["custom", "自訂動作描述"],
            ].map(([v, l]) => h("option", { value: v }, l)));
            const pMotionPace = h("select", {}, [
              ["slow", "緩慢／輕柔"],
              ["medium", "適中／自然"],
              ["fast", "急促／強烈"],
            ].map(([v, l]) => h("option", { value: v }, l)));
            pMotionPace.value = "medium";
            const pCameraIntensity = h("select", {}, [
              ["locked", "鎖定機位（無晃動）"],
              ["subtle", "微幅呼吸（輕漂）"],
              ["handheld", "手持跟拍（中晃）"],
              ["intense", "劇烈運鏡（強震推拉）"],
            ].map(([v, l]) => h("option", { value: v }, l)));
            pCameraIntensity.value = "subtle";
            const appendTag = (inputEl, text) => {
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
            const chipRow = (label, chips, targetEl) => h("div", { class: "row", style: "flex-wrap:wrap;gap:4px;align-items:center;margin-top:4px" },
              h("span", { class: "small muted", style: "min-width:56px" }, label),
              ...chips.map(([lbl, val]) => h("button", {
                type: "button",
                class: "btn small",
                style: "padding:1px 6px;font-size:11px",
                onclick: () => appendTag(targetEl, val),
              }, lbl)));

            const pSubjectAction = h("input", {
              type: "text",
              placeholder: "主體動作敘述（建議英文，描述人物身體／表情／手部動作，如 blinks gently and brushes hair aside）",
              style: "flex:1;min-width:220px",
            });
            const pCameraNote = h("input", {
              type: "text",
              placeholder: "鏡頭／運鏡細節（建議英文，如 Push In with small amplitude at slow speed）",
              style: "flex:1;min-width:220px",
            });
            const pSoundNote = h("input", {
              type: "text",
              placeholder: "聲音／環境音（建議英文，對應 overall_soundscape，留空依音訊模式決定）",
              style: "flex:1;min-width:220px",
            });
            const pVoiceLang = h("select", {}, [
              ["Chinese", "中文 [Chinese]"],
              ["Japanese", "日文 [Japanese]"],
              ["English", "英文 [English]"],
              ["Korean", "韓文 [Korean]"],
            ].map(([v, l]) => h("option", { value: v }, l)));
            const pVoiceStyle = h("input", {
              type: "text",
              placeholder: "語氣／音色（英文，如 in a soft whisper）",
              style: "width:180px",
            });
            const pVoiceNote = h("input", {
              type: "text",
              placeholder: "選填台詞（直接填原文，會包進 <d>[語言] 台詞</d>）",
              style: "flex:1;min-width:200px",
            });
            const pBgmStyle = h("select", {}, [
              ["none", "無配樂（N/A）"],
              ["jazz", "Jazz 爵士"],
              ["blues", "藍調 Blues"],
              ["rock", "Rock 搖滾"],
              ["piano", "鋼琴 Piano"],
              ["violin", "提琴 Violin"],
            ].map(([v, l]) => h("option", { value: v }, l)));
            const pBgmTempo = h("select", {}, [
              ["slow", "慢"],
              ["medium", "中"],
              ["fast", "快"],
            ].map(([v, l]) => h("option", { value: v }, l)));
            pBgmTempo.value = "medium";
            const pSeed = h("input", { type: "number", min: 0, step: 1, placeholder: "隨機", style: "width:96px" });
            const pLoop = h("input", { type: "checkbox", checked: true });
            const pPrompt = h("textarea", {
              rows: 3,
              placeholder: "留空則自動由原圖與時間軸產生 MiniMax H3 英文 Prompt；按「匯出 MiniMax 參考幀包」可先預覽並微調草稿。",
              style: "width:100%;margin-top:6px;font-family:var(--mono,monospace);font-size:12px",
            });
            const packOut = h("div", { class: "stack small", style: "margin-top:6px" });
            if (item.has_anim_pack) {
              packOut.append(h("div", { class: "row" },
                h("a", { href: `${base}/${item.id}/anim-pack.zip` }, "⬇ 下載既有 MiniMax 參考幀包（ZIP）")));
            }
            return h("div", { style: "margin-top:12px;padding-top:10px;border-top:1px dashed var(--line)" },
              h("div", { class: "small", style: "font-weight:600;margin-bottom:6px" }, "MiniMax H3 Ref2VA + Multiframe AI 動畫（參考幀包／一鍵送 ComfyUI 產出 MP4）"),
              h("div", { class: "small muted", style: "margin-bottom:6px" }, "本機 H3-Base 建議以英文撰寫鏡頭與音景；只有 <d> 台詞可直接填中文／日文／英文。點快捷鈕可快速增減詞彙並手動修改。"),
              h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;align-items:center" },
                h("label", { class: "small" }, "目標秒數 ", pDur),
                h("label", { class: "small" }, "畫布 ", pSize),
                h("label", { class: "small" }, "步數 ", pSteps),
                h("label", { class: "small" }, pTurbo, " Turbo LoRA 加速"),
                h("label", { class: "small" }, pTiledVae, " Tiled VAE 省顯存"),
                h("label", { class: "small" }, "音訊 ", pAudioMode),
                h("label", { class: "small" }, "種子 ", pSeed),
                h("label", { class: "small" }, pLoop, " 尾幀釘回原圖（無縫循環 frame_idx = -1）")),
              h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;align-items:center;margin-top:6px" },
                h("label", { class: "small" }, "動作方向 ", pMotionPreset),
                h("label", { class: "small" }, "節奏 ", pMotionPace),
                h("label", { class: "small" }, "運鏡 ", pCameraIntensity),
                adultEnabled ? btn("從上方循環編排帶入", () => {
                  const loopMap = {
                    auto_escalate: { preset: "forward_back", cam: "handheld", cNote: "gradual escalation from gentle drift to energetic push-in", sNote: "soft breathing building into rhythmic cloth rustle" },
                    cowgirl: { preset: "vertical_bounce", cam: "handheld", cNote: "vertical bounce with natural hair rebound and slight upward tilt", sNote: "rhythmic cloth rustle, soft breathing" },
                    doggystyle: { preset: "forward_back", cam: "intense", cNote: "forward-back depth thrusting with dynamic push-and-pull shock framing", sNote: "energetic cloth rustle, breathless panting" },
                    missionary: { preset: "forward_back", cam: "subtle", cNote: "close-angle forward rocking motion with slow push-in", sNote: "quiet indoor room tone, soft warm breathing" },
                    oral_service: { preset: "lean_in", cam: "subtle", cNote: "tight close-up with small fast head motion", sNote: "quiet room tone, soft gentle breathing" },
                    foreplay_tease: { preset: "gentle_idle", cam: "locked", cNote: "slow deep chest rise and soft gaze", sNote: "quiet room tone, gentle heartbeat and soft breathing" },
                    climax_loop: { preset: "forward_back", cam: "intense", cNote: "rapid high-energy motion, rhythmic camera shake, brief bright highlight pulse and radial motion blur", sNote: "intense breathless panting, rapid cloth rustle" },
                    afterglow_rest: { preset: "gentle_idle", cam: "subtle", cNote: "slow recovering breathing, relaxed shoulders, gentle camera pull-out", sNote: "quiet room tone, slow calm sighs" },
                  };
                  const chosen = loopMap[nsfwLoopSel.value];
                  if (chosen) {
                    pMotionPreset.value = chosen.preset;
                    pCameraIntensity.value = chosen.cam;
                    pCameraNote.value = chosen.cNote;
                    pSoundNote.value = chosen.sNote;
                  }
                  const rVal = Number(rhythmSel.value);
                  if (!Number.isNaN(rVal)) {
                    pMotionPace.value = rVal >= 3 ? "fast" : (rVal <= 1 ? "slow" : "medium");
                  }
                  toast("已從上方循環編排帶入建議的動作／節奏／運鏡，可再手動微調", "ok");
                }, "gen") : ""),
              h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center;margin-top:6px" },
                h("span", { class: "small muted", style: "min-width:56px" }, "主體動作"), pSubjectAction),
              chipRow("預設動作", [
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
              ], pSubjectAction),
              h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center;margin-top:6px" },
                h("span", { class: "small muted", style: "min-width:56px" }, "鏡頭/運鏡"), pCameraNote),
              chipRow("快捷運鏡", [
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
              ], pCameraNote),
              h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center;margin-top:6px" },
                h("span", { class: "small muted", style: "min-width:56px" }, "聲音/環境"), pSoundNote),
              chipRow("快捷音景", [
                ["室內安靜", "quiet indoor room tone"],
                ["衣料摩擦", "gentle cloth rustle"],
                ["輕微呼吸", "soft subtle breathing"],
                ["微風聲", "soft breeze rustling"],
                ["窗外雨聲", "gentle rain tapping outside the window"],
                ["完全靜音 N/A", "N/A"],
              ], pSoundNote),
              h("div", { class: "row", style: "flex-wrap:wrap;gap:6px;align-items:center;margin-top:6px" },
                h("span", { class: "small muted", style: "min-width:56px" }, "語音/台詞"), pVoiceLang, pVoiceStyle, pVoiceNote),
              chipRow("語氣快捷", [
                ["溫柔低語", "in a soft gentle whisper"],
                ["輕喘氣音", "in a breathless quiet tone"],
                ["平靜旁白(閉嘴)", "in an off-screen voiceover while lips stay closed"],
                ["緊張急促", "in a hurried tense voice"],
              ], pVoiceStyle),
              h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;align-items:center;margin-top:6px" },
                h("span", { class: "small muted", style: "min-width:56px" }, "BGM 配樂"),
                pBgmStyle,
                h("label", { class: "small" }, "節奏 ", pBgmTempo)),
              pPrompt,
              h("div", { class: "row", style: "flex-wrap:wrap;gap:8px;align-items:center;margin-top:6px" },
                btn("匯出 MiniMax 參考幀包", async () => {
                  const res = await api(`${base}/${item.id}/anim-pack`, {
                    body: {
                      duration_sec: Number(pDur.value) || 5,
                      fps: 24,
                      loop_back: pLoop.checked,
                      audio_mode: pAudioMode.value,
                      motion_preset: pMotionPreset.value,
                      motion_pace: pMotionPace.value,
                      camera_intensity: pCameraIntensity.value,
                      subject_action: pSubjectAction.value.trim(),
                      camera_note: pCameraNote.value.trim(),
                      sound_note: pSoundNote.value.trim(),
                      voice_note: pVoiceNote.value.trim(),
                      voice_lang: pVoiceLang.value,
                      voice_style: pVoiceStyle.value.trim(),
                      bgm_style: pBgmStyle.value,
                      bgm_tempo: pBgmTempo.value,
                    },
                  });
                  if (res.prompt) pPrompt.value = res.prompt;
                  packOut.replaceChildren(
                    h("div", { class: "row", style: "gap:8px;flex-wrap:wrap" },
                      badge(`${res.ref_count} 張參考幀 · ${res.total_frames} 幀 · 建議 ${res.recommended_size}`, "ok"),
                      h("a", { href: `${base}/${item.id}/anim-pack.zip?v=${Date.now()}` }, `⬇ 下載參考幀包 ZIP（${res.zip_size_kb} KB）`)));
                  toast("已匯出 MiniMax 參考幀包，可微調 Prompt 後直接送 ComfyUI", "ok");
                }, "gen"),
                btn("一鍵送 ComfyUI 產出 MP4", async () => {
                  const rawSeed = String(pSeed.value || "").trim();
                  const rawSteps = String(pSteps.value || "").trim();
                  const j = await api(`${base}/${item.id}/minimax`, {
                    body: {
                      duration_sec: Number(pDur.value) || 5,
                      fps: 24,
                      loop_back: pLoop.checked,
                      size: pSize.value,
                      steps: rawSteps === "" ? null : Number(rawSteps),
                      turbo: pTurbo.checked,
                      tiled_vae: pTiledVae.checked,
                      audio_mode: pAudioMode.value,
                      motion_preset: pMotionPreset.value,
                      motion_pace: pMotionPace.value,
                      camera_intensity: pCameraIntensity.value,
                      subject_action: pSubjectAction.value.trim(),
                      camera_note: pCameraNote.value.trim(),
                      sound_note: pSoundNote.value.trim(),
                      voice_note: pVoiceNote.value.trim(),
                      voice_lang: pVoiceLang.value,
                      voice_style: pVoiceStyle.value.trim(),
                      bgm_style: pBgmStyle.value,
                      bgm_tempo: pBgmTempo.value,
                      seed: rawSeed === "" ? null : Number(rawSeed),
                      prompt: pPrompt.value.trim(),
                    },
                  });
                  track(j, "MiniMax H3 MP4 產出完成", {
                    startText: "已送出 MiniMax H3 任務，等待 ComfyUI 算圖…",
                    onError: (msg) => {
                      packOut.replaceChildren(h("div", {
                        class: "small",
                        style: "color:var(--err,#e5484d);padding:8px;border:1px solid var(--err,#e5484d);border-radius:6px;white-space:pre-wrap",
                      }, `MiniMax 送算失敗：${msg}`));
                    },
                  });
                }, "primary")),
              packOut);
          })())),
      h("div", { style: "flex:1;min-width:280px" },
        foldCard("新增一張圖", { tone: "main", open: false }, createCard),
        foldCard(`已有項目（${data.items.length}）`, { tone: "sys", open: true }, list))));
};
