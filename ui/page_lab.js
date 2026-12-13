/* 視覺實驗室（實驗功能）：立繪或頭像 → 眨眼／開口圖層（立繪另有呼吸預覽）。#/book/<id>/lab[/<asset_id>] */
"use strict";

const labTrackers = new Set();

FE.PAGES["book/:id/lab"] = async (ctx) => {
  const bookId = ctx.params.id;
  const base = `/api/books/${bookId}/lab`;
  const NAMES = { eyes: "眼睛框", mouth: "嘴巴框" };
  const COLORS = { eyes: "#2d7dd2", mouth: "#d1495b" };
  let alive = true;
  const stopAll = () => { alive = false; for (const t of labTrackers) t.close(); labTrackers.clear(); };
  stopAll(); alive = true;
  ctx.signal.addEventListener("abort", stopAll, { once: true });
  ctx.crumbs([{ label: "書架", href: "#/" }, { label: bookId, href: `#/book/${bookId}` }, { label: "視覺實驗室" }]);

  const data = await api(base, { signal: ctx.signal });
  const intro = h("p", { class: "small muted" }, "實驗功能：模型只重畫框裡的眼睛和嘴，原圖不改，也不影響正式匯出。呼吸是立繪播放時的縮放，頭像不呼吸。");
  if (!data.sprites.length) {
    ctx.view(h("h1", {}, "視覺實驗室"), intro, h("div", { class: "card" }, "還沒有處理好的立繪或頭像。先到「素材與畫風」出圖並挑一張。"));
    return;
  }
  const wanted = (ctx.args && ctx.args[0]) || "";
  let row = data.sprites.find((s) => s.asset_id === wanted) || data.sprites.find((s) => s.state) || data.sprites[0];
  const label = (s) => Object.values(s.names)[0] || s.asset_id;

  const picker = h("select", { onchange: (e) => { location.hash = `#/book/${bookId}/lab/${e.target.value}`; } },
    data.sprites.map((s) => h("option", { value: s.asset_id, selected: s.asset_id === row.asset_id }, `${label(s)}（${s.asset_id}）${s.state ? " · 已送入" : ""}`)));

  async function send() {
    try { await api(`${base}/send`, { body: { asset_id: row.asset_id } }); route(); } catch (error) { fail(error); }
  }
  const route = () => {
    const target = `#/book/${bookId}/lab/${row.asset_id}`;
    if (location.hash === target) FE.route(); else FE.go(target);
  };

  if (!row.state || row.stale) {
    ctx.view(h("h1", {}, "視覺實驗室"), intro, h("div", { class: "card" },
      h("div", { class: "row" }, picker),
      row.stale ? h("p", {}, "這張圖換過了。重新送入會清掉之前的圖層。") : "",
      h("p", {}, h("button", { onclick: send }, row.stale ? "重新送入" : "送入實驗室"))));
    return;
  }

  const state = row.state;
  const [W, H] = state.size;
  const images = {};
  const load = (name, bust) => new Promise((resolve) => {
    const img = new Image();
    img.onload = () => { images[name] = img; resolve(); };
    img.onerror = () => { delete images[name]; resolve(); };
    img.src = `${base}/file?path=${encodeURIComponent(`${row.asset_id}/${name}.png`)}&t=${bust}`;
  });
  const loadAll = () => Promise.all(["base", ...Object.keys(state.parts)].map((n) => load(n, Date.now())));
  await loadAll();

  const checker = "background:repeating-conic-gradient(#ccc 0 25%,#eee 0 50%) 50%/16px 16px;border-radius:6px";
  const headshot = row.kind === "headshot";
  const full = h("canvas", { width: W / 2, height: H / 2, style: `width:260px;max-width:100%;${checker}${headshot ? ";display:none" : ""}` });
  const [hx0, hy0, hx1, hy1] = [state.head[0] * W, state.head[1] * H, state.head[2] * W, state.head[3] * H];
  const headW = 420, scale = headW / (hx1 - hx0), headH = Math.round((hy1 - hy0) * scale);
  const head = h("canvas", { width: headW, height: headH, id: "lab_head", style: `width:${headW}px;max-width:100%;touch-action:none;cursor:move;${checker}` });

  const flags = {};
  const toggle = (key, text, checked) => {
    flags[key] = h("input", { type: "checkbox", id: `lab_${key}`, checked });
    return h("label", { style: "margin-right:14px" }, flags[key], " " + text);
  };
  const toggles = h("div", { class: "row", style: "margin:8px 0;flex-wrap:wrap" },
    ...(headshot ? [] : [toggle("breathe", "呼吸", true)]), toggle("blink", "眨眼", true), toggle("talk", "說話", false),
    toggle("hold", "停住看生成結果", false), toggle("boxes", "顯示框", true));

  const note = h("div", { class: "small muted" });
  const boxText = () => {
    const missing = ["eyes", "mouth"].filter((p) => !state.parts[p]);
    const moved = Object.keys(state.parts).filter((p) => String(state.parts[p].box) !== String(state.boxes[p]));
    note.textContent = (missing.length ? `還沒生成：${missing.map((p) => (p === "eyes" ? "閉眼" : "張嘴")).join("、")}。` : "眼、嘴圖層都有了。")
      + (moved.length ? " 框移動過，要重新生成才會對上。" : "");
  };

  /* ---- 拖框：框內拖曳＝移動，右下角＝改大小 ---- */
  let drag = null;
  const point = (e) => {
    const r = head.getBoundingClientRect();
    return [(hx0 + ((e.clientX - r.left) * (headW / r.width)) / scale) / W, (hy0 + ((e.clientY - r.top) * (headH / r.height)) / scale) / H];
  };
  head.addEventListener("pointerdown", (e) => {
    if (!flags.boxes.checked) return;
    const [x, y] = point(e), slack = 10 / scale;
    for (const part of ["mouth", "eyes"]) {
      const b = state.boxes[part];
      const corner = Math.abs(x - b[2]) < slack / W && Math.abs(y - b[3]) < slack / H;
      if (corner || (x >= b[0] && x <= b[2] && y >= b[1] && y <= b[3])) {
        drag = { part, corner, x, y, box: b.slice() };
        head.setPointerCapture(e.pointerId);
        return;
      }
    }
  });
  head.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const [x, y] = point(e), dx = x - drag.x, dy = y - drag.y, b = drag.box;
    const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
    if (drag.corner) {
      state.boxes[drag.part] = [b[0], b[1], clamp(b[2] + dx, b[0] + 0.01, 1), clamp(b[3] + dy, b[1] + 0.005, 1)];
    } else {
      const mx = clamp(dx, -b[0], 1 - b[2]), my = clamp(dy, -b[1], 1 - b[3]);
      state.boxes[drag.part] = [b[0] + mx, b[1] + my, b[2] + mx, b[3] + my];
    }
  });
  head.addEventListener("pointerup", async () => {
    if (!drag) return;
    const part = drag.part;
    drag = null;
    state.boxes[part] = state.boxes[part].map((v) => Math.round(v * 10000) / 10000);
    boxText();
    try { await api(`${base}/${row.asset_id}`, { method: "PUT", body: { boxes: { [part]: state.boxes[part] } } }); } catch (error) { fail(error); }
  });

  /* ---- 播放 ---- */
  let nextBlink = performance.now() + 2000;
  function frame(now) {
    if (!alive || !full.isConnected) return;
    if (now > nextBlink + 130) nextBlink = now + 2200 + Math.random() * 3000;
    const hold = flags.hold.checked;
    const eyes = hold || (flags.blink.checked && now >= nextBlink);
    const mouth = hold || (flags.talk.checked && Math.floor(now / 160) % 2 === 0);
    const layers = [images.base, eyes && images.eyes, mouth && images.mouth].filter(Boolean);
    const zoom = flags.breathe && flags.breathe.checked && !hold ? 1 + 0.004 * (1 - Math.cos((now / 4000) * 2 * Math.PI)) : 1;
    const f = full.getContext("2d");
    f.clearRect(0, 0, full.width, full.height);
    for (const img of layers) f.drawImage(img, 0, full.height * (1 - zoom), full.width, full.height * zoom);
    const g = head.getContext("2d");
    g.clearRect(0, 0, headW, headH);
    for (const img of layers) g.drawImage(img, hx0, hy0, hx1 - hx0, hy1 - hy0, 0, 0, headW, headH);
    if (flags.boxes.checked) {
      g.lineWidth = 2; g.font = "13px sans-serif";
      for (const part of ["eyes", "mouth"]) {
        const b = state.boxes[part];
        const x = (b[0] * W - hx0) * scale, y = (b[1] * H - hy0) * scale, w = (b[2] - b[0]) * W * scale, hh = (b[3] - b[1]) * H * scale;
        g.strokeStyle = g.fillStyle = COLORS[part];
        g.strokeRect(x, y, w, hh);
        g.fillRect(x + w - 5, y + hh - 5, 10, 10);
        g.fillText(NAMES[part], x, y - 4);
      }
    }
    requestAnimationFrame(frame);
  }

  /* ---- 生成 ---- */
  const strength = h("input", { type: "range", min: 0.3, max: 1, step: 0.05, value: state.strength, id: "lab_strength" });
  const strengthText = h("span", { class: "small" }, String(state.strength));
  strength.addEventListener("input", () => { strengthText.textContent = strength.value; });
  const status = h("div", { class: "small" });
  const buttons = [["生成閉眼", ["eyes"]], ["生成張嘴", ["mouth"]], ["兩個都生成", ["eyes", "mouth"]]].map(([text, parts]) =>
    h("button", { class: "sm", onclick: () => generate(parts) }, text));
  async function generate(parts) {
    try {
      await api(`${base}/${row.asset_id}`, { method: "PUT", body: { strength: Number(strength.value) } });
      const job = await api(`${base}/${row.asset_id}/generate`, { body: { parts } });
      Panel.attach(job.id);
      for (const b of buttons) b.disabled = true;
      status.textContent = "生成中…";
      const tracker = FE.jobs.watch(job.id, { base: "/api/fe-jobs", onupdate: () => {}, onend: async (ended) => {
        labTrackers.delete(tracker);
        for (const b of buttons) b.disabled = false;
        const failed = Object.entries((ended.result || {}).failed || {});
        status.textContent = ended.status === "done" && !failed.length ? "完成" : `沒有全部完成：${failed.map(([k, v]) => `${k} ${v}`).join("；") || "看右側面板的紀錄"}`;
        const fresh = (await api(base)).sprites.find((s) => s.asset_id === row.asset_id);
        Object.assign(state.parts, fresh.state.parts);
        await loadAll();
        flags.hold.checked = true;
        boxText();
      } });
      labTrackers.add(tracker);
    } catch (error) { fail(error); }
  }

  /* ---- 做成動態場景：立繪＋背景＋粒子（姿勢：站坐臥躺），輸出單檔 HTML，可另存 Wallpaper Engine 專案 ---- */
  async function sceneCard() {
    if (headshot) return "";
    const opts = await api(`${base}/scene/options`);
    const st = await api(`${base}/${row.asset_id}/scene`);
    const select = (id, items, value) => h("select", { id, style: "min-width:120px" },
      items.map((o) => h("option", { value: o.id, selected: o.id === value }, o.label)));
    const modeSel = select("scene_mode", [{ id: "layers", label: "背景＋人物（立繪）" }, { id: "whole", label: "整張圖（人物＋場景一起）" }], "layers");
    const bgSel = select("scene_bg", opts.backgrounds.map((b) => ({ id: b.asset_id, label: `${Object.values(b.names)[0] || b.asset_id}（${b.asset_id}）` })), "");
    const poseSel = select("scene_pose", opts.poses, "stand");
    const posSel = select("scene_pos", opts.positions, "center");
    const presetSel = select("scene_preset", opts.presets, "clear");
    const moodSel = select("scene_mood", [{ id: "", label: "依預設" }, ...opts.moods], "");
    const wind = h("input", { type: "range", min: 0, max: 5, step: 1, value: 1, id: "scene_wind" });
    const windText = h("span", { class: "small" }, "1");
    wind.addEventListener("input", () => { windText.textContent = wind.value; });
    const we = h("input", { type: "checkbox", id: "scene_we" });
    const clean = h("input", { type: "checkbox", id: "scene_clean", checked: true });
    const out = h("div", { class: "small", style: "margin-top:8px" });
    const show = (info) => {
      out.replaceChildren(
        h("a", { href: `/api/books/${bookId}/lab/${row.asset_id}/scene/file?v=${Date.now()}`, target: "_blank" }, "開啟動態場景（新分頁）"),
        info && info.wallpaper_engine ? h("div", {}, `Wallpaper Engine 專案：${info.wallpaper_engine}（在 Wallpaper Engine 編輯器「開啟既有專案」選 project.json）`) : "");
    };
    if (st.has_scene) show({ wallpaper_engine: st.wallpaper_engine });
    const lab2 = (text, el) => h("label", { style: "margin-right:14px" }, text + " ", el);
    const bgLab = lab2("背景", bgSel), poseLab = lab2("姿勢", poseSel), posLab = lab2("位置", posSel);
    const cleanLab = h("label", {}, clean, " 清掉影子與底噪");
    const wholeHint = h("p", { class: "small muted", style: "display:none" },
      "整張圖模式：這張圖本身就是人物＋場景，不需要背景。整張做視差、粒子、光線；若把人物遮罩（白＝人物）存成 scene/mask.png，人物會單獨呼吸、擺動，另可放 scene/motion.png（白＝頭髮、衣服）讓風只吹那些地方。");
    const syncMode = () => {
      const whole = modeSel.value === "whole";
      for (const el of [bgLab, poseLab, posLab, cleanLab]) el.style.display = whole ? "none" : "";
      wholeHint.style.display = whole ? "" : "none";
    };
    modeSel.addEventListener("change", syncMode);
    const go = h("button", { id: "scene_go", onclick: async () => {
      const whole = modeSel.value === "whole";
      if (!whole && !bgSel.value) { out.textContent = "請先選一張背景。背景要先在「素材與畫風」出圖並挑一張。"; return; }
      go.disabled = true; out.textContent = "組合中…";
      try {
        const info = await api(`${base}/${row.asset_id}/scene`, { body: {
          mode: modeSel.value, bg_asset_id: bgSel.value, pose: poseSel.value, position: posSel.value, preset: presetSel.value, mood: moodSel.value,
          wind: Number(wind.value), wallpaper_engine: we.checked, clean: clean.checked } });
        show(info);
      } catch (error) { out.textContent = ""; fail(error); } finally { go.disabled = false; }
    } }, "做成動態場景");
    return h("div", { class: "card", style: "margin-top:12px" },
      h("h2", {}, "做成動態場景"),
      h("p", { class: "small muted" }, "把這張立繪（含眨眼、開口）放進背景，加上粒子、風、光線，輸出單檔 HTML。姿勢決定大小與接地高度；躺臥用寬度定大小。"),
      opts.backgrounds.length ? "" : h("p", { class: "small" }, "還沒有可用的背景圖：先到「素材與畫風」出背景並挑一張。"),
      h("div", { class: "row", style: "flex-wrap:wrap;gap:8px 14px" },
        lab2("模式", modeSel), bgLab, poseLab, posLab, lab2("粒子預設", presetSel), lab2("氣氛", moodSel),
        h("span", {}, "風力 ", wind, " ", windText), h("label", {}, we, " 同時輸出 Wallpaper Engine 專案"),
        cleanLab),
      wholeHint,
      h("p", {}, go), out);
  }

  boxText();
  const sceneNode = await sceneCard();
  ctx.view(h("h1", {}, "視覺實驗室"), intro,
    h("div", { class: "card" },
      h("div", { class: "row" }, picker, h("code", { class: "small" }, `lab/${row.asset_id}/`)),
      toggles,
      h("div", { style: "display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start" },
        full,
        h("div", { style: `max-width:${headW}px` }, head,
          h("div", { class: "small muted" }, "先把框對準眼睛和嘴（拖框移動、拖右下角方塊改大小），再按生成。"),
          h("div", { class: "row", style: "margin-top:8px" }, h("span", { class: "small" }, "重繪強度"), strength, strengthText),
          h("div", { class: "row", style: "margin-top:8px" }, buttons),
          status, note))),
    sceneNode,
    h("div", { class: "card", style: "margin-top:12px" },
      h("h2", {}, "單張圖出動圖"),
      h("p", { class: "small muted" }, "不是立繪、只有一張「人物＋場景」的圖？到單圖動態場景：自動或手動做人物遮罩，整張做視差、粒子、光線，人物單獨呼吸擺動，輸出單檔 HTML 或 Wallpaper Engine 專案。"),
      h("a", { class: "btn", href: "#/lab/single" }, "開啟單圖動態場景")));
  requestAnimationFrame(frame);
};
