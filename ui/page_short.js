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

  const sceneCards = plan ? plan.scenes.map((sc) => {
    const pKeys = Object.keys(sc.detected_parts || {});
    return h("div", { class: "card stack", style: "width:230px" },
      h("img", {
        src: `${base}/file?path=${encodeURIComponent(`${meta.id}/scene_${sc.id}.png`)}&t=${Date.now()}`,
        style: "width:100%;border-radius:6px;background:#181822;min-height:120px;object-fit:cover",
        onerror: (e) => { e.target.replaceWith(h("div", { class: "small muted", style: "padding:24px 8px;text-align:center;background:#15161f;border-radius:6px" }, "尚未產圖")); },
      }),
      h("div", { class: "small" }, h("strong", {}, `${sc.id} · ${sc.title}`), " ", badge(`${(sc.script || []).length} 句`, "info"), " ", sc.rating === "r18" ? badge("R18", "warn") : ""),
      pKeys.length ? h("div", { class: "small" }, badge(`定位：${pKeys.join("/")}`, "ok")) : "",
      h("div", { class: "small muted", style: "max-height:40px;overflow:hidden" }, sc.summary || ""),
      h("div", { class: "row", style: "flex-wrap:wrap;gap:6px" },
        btn("畫這幕", async () => track(await api(`${base}/${meta.id}/images`, { body: { ids: [sc.id] } }), `${sc.id} 出圖完成`), ""),
        h("button", { class: "sm", onclick: () => openPromptEditor(sc) }, "改 Prompt"),
        h("button", { class: "sm primary", onclick: () => openAnchorEditor(sc) }, "定位檢視"),
        btn("進圖文差分精修", async () => {
          const res = await api(`${base}/${meta.id}/to-avg/${sc.id}`, { body: {} });
          toast("已送進圖文差分 AVG：" + res.avg_id);
          FE.go(`#/lab/avg/${res.avg_id}`);
        }, "")));
  }) : [];

  const s3 = plan ? foldCard(`③ 批次產圖與單幕精修（${plan.scenes.length} 幕）`, { tone: "gen", open: true },
    h("div", { class: "row", style: "flex-wrap:wrap;gap:8px" },
      btn("全部幕次產圖（ComfyUI）", async () => track(await api(`${base}/${meta.id}/images`, { body: {} }), "全部幕次產圖完成"), "gen"),
      btn("一鍵偵測全部幕次部位（臉／眼／口／胸／下陰）", async () => {
        say("正在偵測所有幕次部位…");
        const r = await api(`${base}/${meta.id}/detect-parts`, { body: {} });
        const cnt = Object.keys(r.updated || {}).length;
        toast(`已完成 ${cnt} 幕部位偵測，可點各幕「定位檢視」查看與微調`, "ok");
        FE.route();
      }, "primary")),
    h("div", { class: "row", style: "flex-wrap:wrap;gap:10px;align-items:stretch" }, sceneCards),
    anchorEditorHost) : "";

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
    s1, s2, sCutin, s3, s4, s5,
  );
};
