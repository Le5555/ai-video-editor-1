(() => {
  const STORAGE_KEY = "ve.aiWizard";
  const STEPS = ["step1", "step2", "step3"];
  const MODULES = [
    { key: "copy", name: "文案生成/编辑", desc: "输入主题/关键词，生成并编辑口播文案。" },
    { key: "tts", name: "配音（TTS）", desc: "选择音色，把文案合成为音频（可入库做 BGM）。" },
    { key: "materials", name: "选择素材", desc: "选择视频素材，按需选择 BGM 音频素材。" },
    { key: "speed", name: "速度设置", desc: "设置剪辑播放速度（0.5~2.0）。" },
  ];

  const $ = (id) => document.getElementById(id);

  function loadState() {
    try {
      return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
    } catch {
      return {};
    }
  }

  function saveState(patch) {
    const prev = loadState();
    const merged = { ...prev, ...patch, updatedAt: Date.now() };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(merged));
    return merged;
  }

  function clearState() {
    localStorage.removeItem(STORAGE_KEY);
  }

  function ensureDefaults() {
    const s = loadState();
    const modules = s.modules || { copy: true, tts: true, materials: true, speed: true };
    const next = {
      modules,
      copy: s.copy || { theme: "", keywords: "", reference: "", out: "", count: 6, options: [], selectedIndex: 0 },
      tts: s.tts || { voice: "female", speed: 5, pitch: 5, volume: 6, lastPreviewUrl: "", lastMaterialId: null },
      edit: s.edit || { video_ids: [], bgm_id: null, speed: 1.0 },
    };
    saveState(next);
    return loadState();
  }

  function toast(msg, ms = 2500) {
    const el = $("toast");
    el.textContent = String(msg || "");
    el.style.display = "block";
    clearTimeout(el._t);
    el._t = setTimeout(() => {
      el.style.display = "none";
    }, ms);
  }

  async function apiGet(path) {
    const r = await fetch(path, { method: "GET" });
    return await r.json();
  }

  async function apiPost(path, data) {
    const r = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data || {}),
    });
    return await r.json();
  }

  function clampInt(v, min, max, fallback) {
    const n = Number.parseInt(String(v), 10);
    if (Number.isFinite(n)) return Math.max(min, Math.min(max, n));
    return fallback;
  }

  function clampFloat(v, min, max, fallback) {
    const n = Number.parseFloat(String(v));
    if (Number.isFinite(n)) return Math.max(min, Math.min(max, n));
    return fallback;
  }

  function toPreviewUrl(relPath) {
    const p = String(relPath || "").replace(/\\/g, "/");
    const idx = p.indexOf("uploads/");
    if (idx >= 0) return "/uploads/" + p.slice(idx + "uploads/".length);
    return "/uploads/" + p.replace(/^\/+/, "");
  }

  function currentStep() {
    const h = (location.hash || "").replace("#", "").trim();
    return STEPS.includes(h) ? h : "step1";
  }

  function setStep(step) {
    if (!STEPS.includes(step)) step = "step1";
    STEPS.forEach((s) => {
      $(s).classList.toggle("active", s === step);
      $(`nav${s[0].toUpperCase()}${s.slice(1)}`).classList.toggle("active", s === step);
    });

    const titles = {
      step1: ["选择功能", "先选模块，后续步骤只显示你选择的部分。"],
      step2: ["文案 / 配音 / 素材", "在这里生成文案、选择音色并配音、选择素材与速度。"],
      step3: ["总结并生成", "确认配置并创建剪辑任务（异步），生成成品视频。"],
    };
    $("pageTitle").textContent = titles[step][0];
    $("pageHint").textContent = titles[step][1];

    const idx = STEPS.indexOf(step);
    $("btnPrev").disabled = idx === 0;
    $("btnNext").disabled = idx === STEPS.length - 1;

    if (step === "step2") applyStateToUI();
    if (step === "step3") renderSummary();
  }

  // Step 1
  function renderModules() {
    const state = ensureDefaults();
    const modules = state.modules || {};
    $("moduleGrid").innerHTML = MODULES.map((m) => {
      const checked = modules[m.key] !== false;
      return `
        <label class="opt">
          <input type="checkbox" data-key="${m.key}" ${checked ? "checked" : ""} />
          <div>
            <div class="name">${m.name}</div>
            <div class="desc">${m.desc}</div>
          </div>
        </label>
      `;
    }).join("");

    document.querySelectorAll('input[type="checkbox"][data-key]').forEach((el) => {
      el.onchange = () => {
        const st = loadState();
        const next = { ...(st.modules || {}) };
        next[el.dataset.key] = el.checked;
        saveState({ modules: next });
      };
    });
  }

  // Step 2
  let _materials = [];

  function renderMaterials() {
    const state = loadState();
    const q = ($("matSearch").value || "").trim().toLowerCase();
    const mats = _materials.filter((m) => !q || String(m.name || "").toLowerCase().includes(q));
    const videos = mats.filter((m) => m.type === "video");
    const audios = mats.filter((m) => m.type === "audio");

    const selectedVideos = new Set((state.edit && state.edit.video_ids) || []);
    $("videoList").innerHTML =
      videos
        .map((m) => {
          const checked = selectedVideos.has(Number(m.id));
          return `
          <div class="item">
            <div class="left">
              <input type="checkbox" data-mid="${m.id}" ${checked ? "checked" : ""} />
              <div style="min-width:0;">
                <div class="name" title="${String(m.name || "")}">${String(m.name || `视频#${m.id}`)}</div>
                <div class="meta">ID: ${m.id} · ${String(m.path || "")}</div>
              </div>
            </div>
            <a class="btn" href="${toPreviewUrl(m.path)}" target="_blank" rel="noreferrer">预览</a>
          </div>
        `;
        })
        .join("") || `<div class="muted">暂无视频素材，请先在素材库上传视频。</div>`;

    const bgmId = (state.edit && state.edit.bgm_id) ?? null;
    $("audioList").innerHTML =
      audios
        .map((m) => {
          const checked = bgmId !== null && Number(bgmId) === Number(m.id);
          return `
          <div class="item">
            <div class="left">
              <input type="radio" name="bgm" data-mid="${m.id}" ${checked ? "checked" : ""} />
              <div style="min-width:0;">
                <div class="name" title="${String(m.name || "")}">${String(m.name || `音频#${m.id}`)}</div>
                <div class="meta">ID: ${m.id} · ${String(m.path || "")}</div>
              </div>
            </div>
            <a class="btn" href="${toPreviewUrl(m.path)}" target="_blank" rel="noreferrer">试听</a>
          </div>
        `;
        })
        .join("") || `<div class="muted">暂无音频素材（可选）。你也可以用上面的 TTS 生成并入库。</div>`;

    $("videoList").querySelectorAll('input[type="checkbox"][data-mid]').forEach((el) => {
      el.onchange = () => {
        const id = Number(el.dataset.mid);
        const cur = new Set(((loadState().edit || {}).video_ids) || []);
        if (el.checked) cur.add(id);
        else cur.delete(id);
        saveState({ edit: { ...(loadState().edit || {}), video_ids: Array.from(cur) } });
      };
    });

    $("audioList").querySelectorAll('input[type="radio"][data-mid]').forEach((el) => {
      el.onchange = () => {
        const id = Number(el.dataset.mid);
        saveState({ edit: { ...(loadState().edit || {}), bgm_id: id } });
      };
    });
  }

  async function refreshMaterials() {
    toast("加载素材中…");
    const res = await apiGet("/api/materials");
    if (!res || res.code !== 200) throw new Error((res && res.msg) || "获取素材失败");
    _materials = Array.isArray(res.data) ? res.data : [];
    renderMaterials();
    toast("素材已加载");
  }

  async function bootstrapVoices(selected) {
    $("voiceSelect").innerHTML = `<option value="female">标准女声</option><option value="male">标准男声</option>`;
    try {
      const res = await apiGet("/api/ai/tts/voices");
      if (!res || res.code !== 200) return;
      const voices = Array.isArray(res.data) ? res.data : [];
      if (voices.length === 0) return;
      $("voiceSelect").innerHTML = voices
        .map((v) => {
          const value = (v && (v.key ?? v.id)) ?? "";
          const name = v && v.name ? String(v.name) : String(value);
          return `<option value="${String(value)}">${name}</option>`;
        })
        .join("");
      if (selected) $("voiceSelect").value = selected;
    } catch {}
  }

  function getCopyTextForTts() {
    const out = ($("copyOut")?.value || "").trim();
    const theme = ($("copyTheme")?.value || "").trim();
    const raw = out || theme || "你好，欢迎来到 AI 视频剪辑。";
    const cleaned = raw
      .split("\n")
      .map((s) => String(s || "").trim())
      .filter(Boolean)
      .filter((s) => !/^(方案\d+|镜头建议|字幕\/分句|旁白示例|结尾引导|场景\/拍摄建议)[:：]?/.test(s))
      .join("\n");
    return cleaned.slice(0, 500);
  }

  function applyStateToUI() {
    const state = ensureDefaults();
    const modules = state.modules || {};

    $("cardCopy").style.display = modules.copy === false ? "none" : "block";
    $("cardTts").style.display = modules.tts === false ? "none" : "block";
    $("cardMaterials").style.display = modules.materials === false ? "none" : "block";
    $("speedBox").style.display = modules.materials !== false && modules.speed !== false ? "block" : "none";

    $("copyTheme").value = state.copy?.theme || "";
    $("copyKeywords").value = state.copy?.keywords || "";
    $("copyRef").value = state.copy?.reference || "";
    $("copyOut").value = state.copy?.out || "";
    $("copyCount").value = String(state.copy?.count ?? 6);

    $("ttsSpeed").value = String(state.tts?.speed ?? 5);
    $("ttsPitch").value = String(state.tts?.pitch ?? 5);
    $("ttsVolume").value = String(state.tts?.volume ?? 6);
    $("speed").value = String(state.edit?.speed ?? 1.0);

    const last = state.tts?.lastPreviewUrl;
    if (last) {
      $("ttsAudio").src = last;
      $("ttsAudio").style.display = "block";
    }

    const opts = Array.isArray(state.copy?.options) ? state.copy.options : [];
    if (opts.length > 1) {
      $("copyPickRow").style.display = "flex";
      $("copyPick").innerHTML = opts
        .map((o, i) => {
          const title = o && o.title ? String(o.title).trim() : `文案 ${i + 1}`;
          return `<option value="${i}">${title}</option>`;
        })
        .join("");
      $("copyPick").value = String(state.copy?.selectedIndex ?? 0);
    } else {
      $("copyPickRow").style.display = "none";
      $("copyPick").innerHTML = "";
    }
  }

  function bindStep2Events() {
    $("btnCopyClear").onclick = () => {
      $("copyTheme").value = "";
      $("copyKeywords").value = "";
      $("copyRef").value = "";
      $("copyOut").value = "";
      $("copyCount").value = "6";
      $("copyPickRow").style.display = "none";
      $("copyPick").innerHTML = "";
      saveState({ copy: { theme: "", keywords: "", reference: "", out: "", count: 6, options: [], selectedIndex: 0 } });
      toast("已清空");
    };

    $("btnCopyGen").onclick = async () => {
      const theme = $("copyTheme").value.trim();
      const keywords = $("copyKeywords").value.trim();
      const reference = $("copyRef").value.trim();
      const count = clampInt($("copyCount").value || 6, 1, 10, 6);
      if (!theme) return toast("请先填写主题");
      toast("正在生成文案…", 3000);
      const res = await apiPost("/api/ai/copy/generate", { theme, keywords, reference, count });
      if (!res || res.code !== 200) throw new Error((res && res.msg) || "生成失败");
      const copies = (res.data && res.data.copies) || [];
      if (!Array.isArray(copies) || copies.length === 0) throw new Error("AI 返回为空");

      const options = copies
        .map((c, i) => {
          const title = c && c.title ? String(c.title).trim() : `文案 ${i + 1}`;
          const lines = c && Array.isArray(c.lines) ? c.lines.map((x) => String(x).trim()).filter(Boolean) : [];
          const text = lines.join("\n").trim();
          return { title, text };
        })
        .filter((o) => o && o.text);
      if (options.length === 0) throw new Error("AI 返回的文案结构不正确");

      $("copyPick").innerHTML = options.map((o, i) => `<option value="${i}">${o.title}</option>`).join("");
      $("copyPick").value = "0";
      $("copyPickRow").style.display = options.length > 1 ? "flex" : "none";

      const out = options[0].text;
      $("copyOut").value = out;
      saveState({ copy: { theme, keywords, reference, out, count, options, selectedIndex: 0 } });
      toast("文案已生成");
    };

    ["copyTheme", "copyKeywords", "copyRef", "copyOut", "copyCount"].forEach((id) => {
      $(id).addEventListener("input", () => {
        const theme = $("copyTheme").value;
        const keywords = $("copyKeywords").value;
        const reference = $("copyRef").value;
        const out = $("copyOut").value;
        const count = clampInt($("copyCount").value || 6, 1, 10, 6);
        const prev = loadState().copy || {};
        saveState({ copy: { ...prev, theme, keywords, reference, out, count } });
      });
    });

    $("copyPick").addEventListener("change", () => {
      const idx = Number.parseInt(String($("copyPick").value || "0"), 10) || 0;
      const state = loadState();
      const options = Array.isArray(state.copy?.options) ? state.copy.options : [];
      const chosen = options[idx] && options[idx].text ? String(options[idx].text) : "";
      if (chosen) $("copyOut").value = chosen;
      saveState({ copy: { ...(state.copy || {}), out: chosen, selectedIndex: idx } });
    });

    ["ttsSpeed", "ttsPitch", "ttsVolume"].forEach((id) => {
      $(id).addEventListener("input", () => {
        const tts = loadState().tts || {};
        saveState({
          tts: {
            ...tts,
            speed: clampInt($("ttsSpeed").value, 0, 15, 5),
            pitch: clampInt($("ttsPitch").value, 0, 15, 5),
            volume: clampInt($("ttsVolume").value, 0, 15, 6),
          },
        });
      });
    });

    $("voiceSelect").addEventListener("change", () => {
      const tts = loadState().tts || {};
      saveState({ tts: { ...tts, voice: $("voiceSelect").value } });
    });

    $("speed").addEventListener("input", () => {
      const v = clampFloat($("speed").value, 0.5, 2.0, 1.0);
      saveState({ edit: { ...(loadState().edit || {}), speed: v } });
    });

    $("btnTtsPreview").onclick = async () => {
      const state = loadState();
      const voice = $("voiceSelect").value;
      const text = getCopyTextForTts();
      const speed = clampInt($("ttsSpeed").value, 0, 15, 5);
      const pitch = clampInt($("ttsPitch").value, 0, 15, 5);
      const volume = clampInt($("ttsVolume").value, 0, 15, 6);
      toast("正在合成语音…", 3000);
      const res = await apiPost("/api/ai/tts/synthesize", { text, voice, speed, pitch, volume, persist: false });
      if (!res || res.code !== 200) throw new Error((res && res.msg) || "TTS 失败");
      const url = res.data && res.data.preview_url;
      if (!url) throw new Error("缺少 preview_url");
      $("ttsAudio").src = url;
      $("ttsAudio").style.display = "block";
      try {
        await $("ttsAudio").play();
      } catch {}
      saveState({ tts: { ...(state.tts || {}), voice, speed, pitch, volume, lastPreviewUrl: url } });
      toast("试听已生成");
    };

    $("btnTtsPersist").onclick = async () => {
      const state = loadState();
      const voice = $("voiceSelect").value;
      const text = getCopyTextForTts();
      const speed = clampInt($("ttsSpeed").value, 0, 15, 5);
      const pitch = clampInt($("ttsPitch").value, 0, 15, 5);
      const volume = clampInt($("ttsVolume").value, 0, 15, 6);
      toast("正在生成并入库…", 3500);
      const res = await apiPost("/api/ai/tts/synthesize", { text, voice, speed, pitch, volume, persist: true });
      if (!res || res.code !== 200) throw new Error((res && res.msg) || "TTS 入库失败");
      const mid = res.data && res.data.material_id;
      if (!mid) throw new Error("未返回 material_id");
      saveState({
        tts: { ...(state.tts || {}), voice, speed, pitch, volume, lastPreviewUrl: res.data.preview_url || "", lastMaterialId: mid },
        edit: { ...(state.edit || {}), bgm_id: Number(mid) },
      });
      await refreshMaterials();
      toast("已生成并设为 BGM");
    };

    $("matSearch").addEventListener("input", () => renderMaterials());
    $("btnRefreshMats").onclick = () => refreshMaterials().catch((e) => toast(`加载失败：${e.message}`, 3500));
    $("btnClearBgm").onclick = () => {
      saveState({ edit: { ...(loadState().edit || {}), bgm_id: null } });
      renderMaterials();
      toast("已清空 BGM");
    };
  }

  // Step 3
  function renderSummary() {
    const s = loadState();
    const mods = s.modules || {};
    const vids = (s.edit && s.edit.video_ids) || [];
    const bgm = (s.edit && s.edit.bgm_id) ?? null;
    const speed = (s.edit && s.edit.speed) ?? 1.0;
    const voice = (s.tts && s.tts.voice) || "female";
    const lastTts = (s.tts && (s.tts.lastMaterialId ?? null)) ?? null;

    const enabled = Object.keys(mods).length
      ? Object.entries(mods)
          .filter(([, v]) => v !== false)
          .map(([k]) => k)
          .join(", ")
      : "默认（全开）";
    $("summary").innerHTML = `
      <div class="kvk">启用模块</div><div class="kvv">${enabled}</div>
      <div class="kvk">视频素材</div><div class="kvv">${Array.isArray(vids) ? vids.length : 0} 个（${(Array.isArray(vids) ? vids.slice(0, 8).join(", ") : "")}${Array.isArray(vids) && vids.length > 8 ? "…" : ""}）</div>
      <div class="kvk">BGM 素材</div><div class="kvv">${bgm ? `ID: ${bgm}${lastTts && Number(bgm) === Number(lastTts) ? "（来自 TTS 入库）" : ""}` : "未选择"}</div>
      <div class="kvk">播放速度</div><div class="kvv">${speed}</div>
      <div class="kvk">音色</div><div class="kvv">${voice}</div>
    `;
    const text = s.copy && s.copy.out ? String(s.copy.out).trim() : "";
    $("copyPreview").textContent = text ? text.slice(0, 1200) : "（未生成/未填写文案）";
  }

  function setProgress(pct) {
    const p = Math.max(0, Math.min(100, Number(pct) || 0));
    $("barFill").style.width = `${p}%`;
  }

  function sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
  }

  async function pollTask(taskId) {
    while (true) {
      const res = await apiGet(`/api/tasks/${taskId}`);
      if (!res || res.code !== 200) throw new Error((res && res.msg) || "获取任务失败");
      const t = res.data || {};
      const status = String(t.status || "");
      const prog = Number(t.progress || 0);
      setProgress(prog);
      $("taskStatus").textContent = `状态：${status} · 进度：${prog}%${t.error_message ? " · " + t.error_message : ""}`;
      if (status === "success") return t;
      if (status === "fail") throw new Error(String(t.error_message || "任务失败"));
      await sleep(1000);
    }
  }

  async function runGenerate() {
    const s = loadState();
    const video_ids = (s.edit && s.edit.video_ids) || [];
    const bgm_id = (s.edit && s.edit.bgm_id) ?? null;
    const speed = (s.edit && s.edit.speed) ?? 1.0;

    if (!Array.isArray(video_ids) || video_ids.length === 0) {
      toast("缺少视频素材：请回到第 2 步选择素材", 3500);
      location.hash = "#step2";
      return;
    }

    $("btnRun").disabled = true;
    $("taskMeta").textContent = "正在创建任务…";
    $("taskStatus").textContent = "";
    setProgress(2);

    const res = await apiPost("/api/editor/edit_async", { video_ids, bgm_id, speed });
    if (!res || res.code !== 200) throw new Error((res && res.msg) || "创建任务失败");
    const taskId = res.data && res.data.task_id;
    if (!taskId) throw new Error("未返回 task_id");

    $("taskMeta").textContent = `任务 ID：${taskId}`;
    $("taskStatus").textContent = "状态：pending";
    setProgress(5);

    const task = await pollTask(taskId);
    setProgress(100);
    const previewUrl = task.preview_url;
    const filename = task.output_filename;
    if (!previewUrl || !filename) throw new Error("任务完成但缺少 preview_url/output_filename");

    $("resultVideo").src = previewUrl;
    $("resultBox").style.display = "block";
    $("btnDownload").href = `/api/download/video/${encodeURIComponent(filename)}`;
    toast("生成完成");
  }

  function bindGlobalNav() {
    $("btnPrev").onclick = () => {
      const idx = STEPS.indexOf(currentStep());
      if (idx <= 0) return;
      location.hash = `#${STEPS[idx - 1]}`;
    };

    $("btnNext").onclick = () => {
      const idx = STEPS.indexOf(currentStep());
      if (idx >= STEPS.length - 1) return;
      const next = STEPS[idx + 1];
      if (next === "step3") {
        const vids = (loadState().edit && loadState().edit.video_ids) || [];
        if (!Array.isArray(vids) || vids.length === 0) return toast("请先在第 2 步选择至少 1 个视频素材");
      }
      location.hash = `#${next}`;
    };

    $("btnResetAll").onclick = () => {
      clearState();
      ensureDefaults();
      renderModules();
      applyStateToUI();
      toast("已重置");
      location.hash = "#step1";
    };

    $("btnRun").onclick = () => {
      runGenerate().catch((e) => {
        $("btnRun").disabled = false;
        $("taskMeta").textContent = "失败";
        $("taskStatus").textContent = `错误：${e.message}`;
        toast(`生成失败：${e.message}`, 4500);
      });
    };
  }

  async function init() {
    ensureDefaults();
    renderModules();
    bindGlobalNav();
    bindStep2Events();

    await bootstrapVoices(loadState().tts?.voice || "female");
    try {
      await refreshMaterials();
    } catch {}

    setStep(currentStep());
    window.addEventListener("hashchange", () => setStep(currentStep()));
    if (!location.hash) location.hash = "#step1";
  }

  init().catch((e) => toast(`初始化失败：${e.message}`, 3500));
})();

