/* J.A.R.V.I.S. Mark XCIX — Real-Time WebSocket HUD & Brain UI Controller */
(function () {
  const $ = (id) => document.getElementById(id);
  const orb = new window.JarvisWebGLOrb($("gl-canvas"), $("hud-canvas"));
  const brain = new window.BrainGraph($("brain-canvas"), (node) => {
    $("mem-detail").innerHTML = `<b>[${esc(node.type)}]</b> ${esc(node.full)} <button class="btn danger" style="margin-left:8px;padding:2px 8px;" onclick="window._delFact(${node.factId})">删除</button>`;
  });
  document.addEventListener("visibilitychange", () => {
    const m = document.body && document.body.dataset ? document.body.dataset.mode : "tactical";
    orb.setPaused(document.hidden || m === "brain");
  });
  if (document.body && document.body.dataset && document.body.dataset.mode === "brain") {
    orb.setPaused(true);
  }

  const turnBubbles = new Map();
  let cachedPresets = [];
  let activePersonaLabel = "◈ 糖果 (Candy)";

  function esc(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function renderMd(md) {
    let html = esc(md || "");
    html = html.replace(/```(\w*)\n([\s\S]*?)```/g, (_, lang, code) => `<pre><code>${code}</code></pre>`);
    html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
    html = html.replace(/\*\*([^*]+)\*\*/g, "<strong style='color:#fde68a'>$1</strong>");
    html = html.replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, "<a href='$2' target='_blank'>$1</a>");
    html = html.replace(/^### (.*)$/gm, "<div style='color:var(--primary);font-weight:700;margin-top:6px;'>$1</div>");
    html = html.replace(/\n/g, "<br/>");
    return html;
  }

  function logThought(msg) {
    const ts = new Date().toTimeString().slice(0, 8);
    const line = `[${ts}] ${msg}`;
    for (const id of ["thought-log", "brain-timeline"]) {
      const el = $(id);
      if (!el) continue;
      const div = document.createElement("div");
      div.textContent = line;
      el.appendChild(div);
      while (el.children.length > 80) el.removeChild(el.firstChild);
      el.scrollTop = el.scrollHeight;
    }
  }

  function scrollChat() {
    const el = $("chat-scroll");
    el.scrollTop = el.scrollHeight;
  }

  function addMsg(cls, html, meta) {
    const d = document.createElement("div");
    d.className = `msg ${cls}`;
    let metaEl = null;
    if (meta) {
      metaEl = document.createElement("div");
      metaEl.className = "msg-meta";
      const labelEl = document.createElement("span");
      labelEl.textContent = meta;
      metaEl.appendChild(labelEl);
      d.appendChild(metaEl);
    }
    const bodyEl = document.createElement("div");
    bodyEl.className = "msg-body";
    bodyEl.innerHTML = html;
    d.appendChild(bodyEl);
    $("chat-scroll").appendChild(d);
    scrollChat();
    return { el: d, meta: metaEl, body: bodyEl, text: "" };
  }

  function addResearchCard(p) {
    const card = document.createElement("div");
    card.className = "src-card";
    const extra = p.credits > 0 ? ` · ${Number(p.credits).toFixed(1)} cr` : (p.public ? " · Public" : "");
    let html = `<div style="color:var(--primary);font-family:Consolas;font-size:11px;font-weight:700;">🌐 KEENABLE · ${esc((p.mode || "search").toUpperCase())} · ${Math.round(p.latency_ms || 0)} ms${extra}</div>`;
    (p.sources || []).slice(0, 6).forEach((s, i) => {
      html += `<div class="src-item"><span class="src-tag">${s.fetched ? "精读" : `[${i + 1}]`}</span><a class="src-link" href="${esc(s.url)}" target="_blank">${esc(s.title || s.url)}</a></div>`;
    });
    card.innerHTML = html;
    $("chat-scroll").appendChild(card);
    scrollChat();
  }

  function addConfirmCard(p) {
    const card = document.createElement("div");
    card.className = "src-card";
    card.style.borderColor = "#ff4d4f";
    card.innerHTML = `<div style="color:#ffb3b4;font-weight:700;">🛡️ 安全确认 [${esc(p.risk)}] ${esc(p.title)}</div><div style="font-family:Consolas;font-size:11px;margin:6px 0;color:#ffe4e6;">${esc(p.detail)}</div><div style="display:flex;gap:8px;justify-content:flex-end;"><button class="btn danger" id="deny-${p.id}">拒绝</button><button class="btn primary" id="ok-${p.id}">批准</button></div>`;
    $("chat-scroll").appendChild(card);
    scrollChat();
    const resolve = async (approved) => {
      await fetch("/api/action/resolve", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: p.id, approved }) });
      card.querySelectorAll("button").forEach((b) => (b.disabled = true));
    };
    card.querySelector(`#ok-${p.id}`).onclick = () => resolve(true);
    card.querySelector(`#deny-${p.id}`).onclick = () => resolve(false);
  }

  function setGauge(idArc, idVal, pct) {
    const v = Math.max(0, Math.min(100, pct || 0));
    $(idArc).style.strokeDashoffset = String(157 - (157 * v) / 100);
    $(idVal).textContent = `${Math.round(v)}%`;
  }

  function updateKeenable(s) {
    if (!s) return;
    const bal = s.balance_usd;
    $("keenable-pill").textContent = bal != null ? `KEENABLE: $${Number(bal).toFixed(2)}` : `KEENABLE: ${s.mode || "Public"}`;
    $("k-bal").textContent = bal != null ? `$${Number(bal).toFixed(2)} USD` : (s.mode || "Public Keyless");
    $("k-meta").textContent = `${s.org_name || s.mode || ""} · ${s.total_requests || 0} 次 · ${Math.round(s.last_latency_ms || 0)}ms`;
  }

  function applyTheme(th) {
    document.documentElement.setAttribute("data-theme", th);
    orb.setTheme(th);
  }

  function connectWS() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws`);
    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      const p = msg.payload || {};
      switch (msg.type) {
        case "SNAPSHOT":
          applyTheme(p.theme || "stark_gold");
          orb.setState(p.state || "IDLE");
          $("state-pill").textContent = p.state_label || "STANDBY";
          $("center-state").textContent = p.state_label || "STANDBY";
          $("route-pill").textContent = `ROUTE: ${p.llm_route || "auto"}`;
          $("asr-pill").textContent = `ASR: ${p.asr || "loading"}`;
          updateKeenable(p.keenable);
          setMicUI(!!p.listening);
          setTtsUI(!!p.tts_muted);
          if (p.voiceprint) setVoiceprintUI(p.voiceprint);
          const sel = $("persona-sel");
          sel.innerHTML = "";
          (p.personas || []).forEach((per) => {
            const o = document.createElement("option");
            o.value = per.id; o.textContent = `${per.name} · ${per.badge}`;
            if (per.id === p.persona) {
              o.selected = true;
              activePersonaLabel = `◈ ${per.name}`;
            }
            sel.appendChild(o);
          });
          brain.setFacts(p.facts || []);
          turnBubbles.clear();
          $("chat-scroll").innerHTML = "";
          addMsg("notice", renderMd("◈ **糖果 (Candy)** · 贾维斯式 **Mark XCIX v6.3.1** 全息驾驶舱已启动 — 已修复应用置顶失败回退与口语尾音路由，杜绝假装打开。"));
          (p.messages || []).slice(-10).forEach((m) => addMsg(m.role === "user" ? "user" : "assistant", renderMd(m.content), m.role === "user" ? "COMMANDER" : activePersonaLabel));
          break;

        case "STATE_CHANGED":
          orb.setState(p.state || "IDLE");
          $("state-pill").textContent = p.label || p.state;
          $("center-state").textContent = p.label || p.state;
          if (p.detail) $("subtitle").textContent = p.detail;
          break;

        case "AUDIO_LEVEL":
          orb.setAudio(p.level || 0, p.spectrum);
          $("mic-fill").style.width = `${Math.min(100, Math.round((p.level || 0) * 100))}%`;
          break;

        case "PARTIAL_TRANSCRIPT":
          if (p.text) { $("subtitle").textContent = p.text; logThought(p.text); }
          break;

        case "USER_MESSAGE":
          addMsg("user", esc(p.text), `COMMANDER · ${new Date().toTimeString().slice(0, 8)}`);
          $("subtitle").textContent = p.text;
          break;

        case "ASSISTANT_TOKEN": {
          const tid = msg.turn_id != null ? String(msg.turn_id) : "__default__";
          let entry = turnBubbles.get(tid);
          if (!entry) {
            entry = addMsg("assistant", "", `${activePersonaLabel} · ${new Date().toTimeString().slice(0, 8)}`);
            turnBubbles.set(tid, entry);
          }
          entry.text += p.delta || "";
          entry.body.textContent = entry.text;
          $("subtitle").textContent = entry.text.slice(-90);
          scrollChat();
          break;
        }

        case "ASSISTANT_DONE": {
          const tid = msg.turn_id != null ? String(msg.turn_id) : "__default__";
          const entry = turnBubbles.get(tid);
          if (entry) {
            if (entry.meta && (p.llm_first_ms != null || p.total_ms != null)) {
              const old = entry.meta.querySelector(".latency-badge");
              if (old) old.remove();
              const firstSec = p.llm_first_ms != null ? `${(Number(p.llm_first_ms) / 1000).toFixed(2)}s 首字` : "";
              const totalSec = p.total_ms != null ? `${(Number(p.total_ms) / 1000).toFixed(1)}s` : "";
              const badge = document.createElement("span");
              badge.className = "latency-badge";
              badge.textContent = firstSec || totalSec;
              badge.title = totalSec ? `总耗时 ${totalSec}` : "";
              entry.meta.appendChild(badge);
            }
            const txt = p.text || entry.text;
            entry.body.innerHTML = renderMd(p.cancelled ? `${txt} [已打断]` : txt);
            turnBubbles.delete(tid);
            scrollChat();
          }
          break;
        }

        case "RESEARCH_SOURCES":
          addResearchCard(p);
          logThought(`🌐 Keenable ${p.mode}: ${p.query} (${(p.sources || []).length} sources)`);
          break;

        case "TOOL_CALL_START": {
          const args = p.arguments && typeof p.arguments === "object"
            ? Object.entries(p.arguments).filter(([, v]) => v !== "" && v != null).map(([k, v]) => `${k}=${String(v).slice(0, 24)}`).join(", ")
            : "";
          logThought(args ? `⚙ 执行 ${p.name}: ${args}` : `⚙ 调用工具 ${p.name}`);
          break;
        }

        case "ACTION_CONFIRM_REQUEST":
          addConfirmCard(p);
          break;

        case "SCREEN_CAPTURED":
          if (p.path) {
            const fname = String(p.path).split(/[/\\]/).pop();
            addMsg("assistant", `<div>👁 已捕获屏幕：${esc((p.window || {}).title || "")}</div><img src="/api/captures/${encodeURIComponent(fname)}" />`, "VISION");
          }
          break;

        case "KEENABLE_USAGE":
          updateKeenable(p);
          break;

        case "LLM_ROUTE_CHANGED":
          $("route-pill").textContent = `ROUTE: ${p.route}`;
          logThought(`🧠 路由切换: ${p.route}`);
          break;

        case "THEME_CHANGED":
          applyTheme(p.theme);
          break;

        case "PERSONA_CHANGED":
          if (p.name) activePersonaLabel = `◈ ${p.name}`;
          break;

        case "TELEMETRY_TICK":
          $("hb-count").textContent = `♥ ${p.heartbeat}`;
          setGauge("g-cpu", "v-cpu", p.cpu);
          setGauge("g-ram", "v-ram", p.ram_percent);
          $("v-ram-sub").textContent = `RAM ${p.ram_used_gb}G`;
          if (p.gpu) {
            setGauge("g-gpu", "v-gpu", p.gpu.utilization_percent);
            $("v-gpu-sub").textContent = `GPU ${Math.round(p.gpu.temperature_c)}°`;
          }
          $("route-pill").textContent = `ROUTE: ${p.llm_route}`;
          $("asr-pill").textContent = `ASR: ${p.asr}`;
          setMicUI(!!p.listening);
          if (p.tts_muted !== undefined) setTtsUI(!!p.tts_muted);
          if (p.voiceprint) setVoiceprintUI(p.voiceprint);
          break;

        case "TTS_STATE_CHANGED":
          setTtsUI(!!p.muted);
          break;

        case "VOICEPRINT_STATUS":
          setVoiceprintUI(p);
          break;

        case "MEMORY_UPDATED":
          refreshMemory();
          logThought(`💾 记住: ${p.content}`);
          break;

        case "MEMORY_RECALLED":
          if (brain && typeof brain.pulseRecall === "function" && p && Array.isArray(p.fact_ids)) {
            brain.pulseRecall(p.fact_ids);
            logThought("🧠 唤起记忆 ×" + p.fact_ids.length);
          }
          break;

        case "SYSTEM_LOG":
          logThought(p.message || "");
          break;

        case "ERROR":
          addMsg("notice", `⚠️ ${esc(p.message)}`);
          break;
      }
    };
    ws.onclose = () => setTimeout(connectWS, 1500);
  }

  let lastListening = false;
  let spaceDown = false;
  let pttActive = false;
  let pttStarting = false;
  let pttStartPromise = null;
  let spaceTimer = null;

  function setMicUI(on) {
    lastListening = !!on;
    if (pttActive || pttStarting) return;
    const btn = $("mic-btn");
    btn.classList.toggle("voice-active", lastListening);
    btn.textContent = lastListening ? "🟢 聆听中" : "🎤 实时语音";
  }

  function setTtsUI(muted) {
    const btn = $("tts-btn");
    if (!btn) return;
    btn.classList.toggle("tts-muted", muted);
    btn.textContent = muted ? "🔇 已静音" : "🔊 播报";
    btn.title = muted ? "已关闭语音播报（点击开启）" : "语音播报开启中（点击静音）";
  }

  let lastVpState = { available: false, enrolled: false, enrolling: false, enabled: false };
  function setVoiceprintUI(vp) {
    const btn = $("vp-btn");
    if (!btn || !vp) return;
    lastVpState = vp;
    btn.classList.remove("voice-active", "tts-muted");
    if (vp.enrolling) {
      btn.classList.add("tts-muted");
      btn.textContent = `🎙️ 录入 ${vp.enroll_progress || 0}/${vp.enroll_target || 3}`;
      btn.title = "请自然说 3 句完整的话以录入本人声纹";
    } else if (vp.enrolled && vp.enabled) {
      btn.classList.add("voice-active");
      btn.textContent = "🔒 声纹锁";
      btn.title = "声纹锁定开启中：仅响应本人声音（点击关闭）";
    } else if (vp.enrolled) {
      btn.textContent = "🔓 声纹关";
      btn.title = "已录入声纹但未锁定（点击开启声纹锁定）";
    } else {
      btn.textContent = "🔓 声纹";
      btn.title = "点击录入本人声纹，防止环境杂音或他人语音误触发";
    }
  }

  async function sendChat(text) {
    const t = (text != null ? text : $("chat-input").value).trim();
    if (!t) return;
    if (text == null) $("chat-input").value = "";
    await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: t, speak: true }) });
  }

  async function refreshMemory() {
    const r = await fetch("/api/memory").then((x) => x.json());
    brain.setFacts(r.facts || []);
  }
  window._delFact = async (id) => {
    await fetch(`/api/memory/${id}`, { method: "DELETE" });
    refreshMemory();
    $("mem-detail").textContent = "已删除记忆。";
  };

  // Controls
  $("send-btn").onclick = () => sendChat();
  $("chat-input").addEventListener("keydown", (e) => { if (e.key === "Enter") sendChat(); });
  $("mic-btn").onclick = async () => {
    const r = await fetch("/api/voice/toggle", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then((x) => x.json());
    setMicUI(!!r.listening);
    if (!r.ok) logThought("⚠️ 麦克风启动失败或识别模型仍在加载中");
  };
  $("tts-btn").onclick = async () => {
    const r = await fetch("/api/tts/toggle", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then((x) => x.json());
    setTtsUI(!!r.muted);
  };
  $("vp-btn").onclick = async () => {
    if (!lastVpState.enrolled) {
      const r = await fetch("/api/voiceprint/enroll", { method: "POST" }).then((x) => x.json());
      setVoiceprintUI(r);
    } else {
      const r = await fetch("/api/voiceprint/toggle", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then((x) => x.json());
      setVoiceprintUI(r);
    }
  };
  $("stop-btn").onclick = () => fetch("/api/interrupt", { method: "POST" });
  $("vision-btn").onclick = () => fetch("/api/vision", { method: "POST", headers: { "Content-Type": "application/json" }, body: '{"mode":"fullscreen"}' });
  $("proto-vision").onclick = () => $("vision-btn").click();
  $("proto-dossier").onclick = () => { $("chat-input").value = "/dossier "; $("chat-input").focus(); };
  document.querySelectorAll("[data-proto]").forEach((b) => b.onclick = () => sendChat(b.dataset.proto));
  $("persona-sel").onchange = (e) => fetch("/api/persona", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ persona_id: e.target.value }) });
  $("mem-add-btn").onclick = async () => {
    const val = $("mem-new").value.trim();
    if (!val) return;
    await fetch("/api/memory", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content: val }) });
    $("mem-new").value = "";
    refreshMemory();
  };

  // Upload & drag-drop
  $("upload-btn").onclick = () => $("file-input").click();
  const uploadFile = async (file) => {
    const fd = new FormData();
    fd.append("file", file);
    const r = await fetch("/api/upload", { method: "POST", body: fd }).then((x) => x.json());
    addMsg("notice", r.ok ? `📎 已挂载文档: <strong>${esc(r.filename)}</strong>` : `⚠️ 上传失败: ${esc(r.error)}`);
  };
  $("file-input").onchange = (e) => { if (e.target.files[0]) uploadFile(e.target.files[0]); };
  window.addEventListener("dragover", (e) => { e.preventDefault(); $("drop-overlay").classList.add("show"); });
  window.addEventListener("dragleave", (e) => { if (!e.relatedTarget) $("drop-overlay").classList.remove("show"); });
  window.addEventListener("drop", (e) => {
    e.preventDefault(); $("drop-overlay").classList.remove("show");
    if (e.dataTransfer.files && e.dataTransfer.files[0]) uploadFile(e.dataTransfer.files[0]);
  });

  // Blur dock/topbar buttons after click so Spacebar never re-clicks a focused button
  document.addEventListener("click", (e) => {
    const btn = e.target && e.target.closest ? e.target.closest("button") : null;
    if (btn && typeof btn.blur === "function") btn.blur();
  });

  // Physical Spacebar dual-action (capture phase, IME-safe): short-tap (<180ms) interrupt, long-press (>=180ms) PTT
  function isTypingTarget(el) {
    if (!el) return false;
    const tag = (el.tagName || "").toUpperCase();
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || !!el.isContentEditable;
  }
  function isSpaceEvent(e) {
    return e.code === "Space" || e.key === " " || e.keyCode === 32;
  }
  const SPACE_HOLD_MS = 180;

  async function releasePtt(submit) {
    if (pttStartPromise) {
      try { await pttStartPromise; } catch {}
    }
    const wasActive = pttActive;
    pttActive = false;
    pttStarting = false;
    pttStartPromise = null;
    setMicUI(lastListening);
    if (!wasActive) return;
    $("subtitle").textContent = submit ? "⚡ 正在识别并发送..." : "待命聆听中...";
    await fetch("/api/ptt/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ submit: !!submit }),
    });
  }

  document.addEventListener("keydown", (e) => {
    if (!isSpaceEvent(e) || isTypingTarget(document.activeElement)) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.repeat || spaceDown) return;
    spaceDown = true;
    pttActive = false;
    spaceTimer = setTimeout(() => {
      spaceTimer = null;
      if (!spaceDown) return;
      pttStarting = true;
      const btn = $("mic-btn");
      btn.classList.add("voice-active");
      btn.textContent = "🎙️ 松开发送";
      $("subtitle").textContent = "🎙️ 按住空格说话中…（松开立即发送）";
      logThought("🎙️ 长按空格：开始说话（松开即发送）");
      pttStartPromise = fetch("/api/ptt/start", { method: "POST" })
        .then((x) => x.json())
        .then((r) => {
          if (r && r.ok) {
            pttActive = true;
            lastListening = !!r.listening;
          } else {
            logThought("⚠️ 按住说话启动失败：语音模型仍在加载或未检测到麦克风");
          }
        })
        .catch(() => {
          logThought("⚠️ 按住说话请求失败");
        })
        .finally(() => {
          pttStarting = false;
        });
    }, SPACE_HOLD_MS);
  }, true);

  document.addEventListener("keyup", (e) => {
    if (!isSpaceEvent(e) || !spaceDown) return;
    e.preventDefault();
    e.stopPropagation();
    if (spaceTimer) {
      clearTimeout(spaceTimer);
      spaceTimer = null;
    }
    spaceDown = false;
    if (pttActive || pttStarting) {
      releasePtt(true);
    } else {
      fetch("/api/interrupt", { method: "POST" });
      $("subtitle").textContent = "⏹ 空格瞬时打断";
      logThought("⏹ 短按空格：瞬时打断");
    }
  }, true);

  window.addEventListener("blur", () => {
    if (spaceTimer) {
      clearTimeout(spaceTimer);
      spaceTimer = null;
    }
    spaceDown = false;
    if (pttActive || pttStarting) releasePtt(true);
  });

  // View modes
  document.querySelectorAll(".topbar [data-mode]").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".topbar [data-mode]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const m = btn.dataset.mode;
      document.body.setAttribute("data-mode", m);
      orb.setMode(m);
      if (orb && typeof orb.setPaused === "function") orb.setPaused(m === "brain");
      if (m === "brain") refreshMemory();
    };
  });

  // Keenable Drawer & Collapse-to-Orb
  $("drawer-btn").onclick = () => $("drawer").classList.toggle("open");
  $("drawer-close").onclick = () => $("drawer").classList.remove("open");
  if ($("orb-mode-btn")) {
    $("orb-mode-btn").onclick = async () => {
      try {
        const r = await fetch("/api/ui/collapse-to-orb", { method: "POST" }).then((x) => x.json());
        if (!r.ok) logThought(r.error || "当前模式未启用悬浮球");
      } catch {
        logThought("切换悬浮球失败");
      }
    };
  }
  document.querySelectorAll("[data-dtab]").forEach((b) => {
    b.onclick = () => {
      document.querySelectorAll("[data-dtab]").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      ["search", "monitors", "tm"].forEach((t) => ($(`dtab-${t}`).style.display = t === b.dataset.dtab ? "flex" : "none"));
      if (b.dataset.dtab === "monitors") loadMonitors();
    };
  });

  $("k-search-go").onclick = async () => {
    const q = $("k-search-q").value.trim();
    if (!q) return;
    $("k-results").innerHTML = "<div class='d-item'>Keenable 检索中...</div>";
    const r = await fetch(`/api/keenable/search?q=${encodeURIComponent(q)}&mode=${$("k-search-mode").value}`).then((x) => x.json());
    $("k-results").innerHTML = "";
    if (!r.ok) { $("k-results").innerHTML = `<div class='d-item'>错误: ${esc(r.error)}</div>`; return; }
    (r.results || []).forEach((it) => {
      const div = document.createElement("div");
      div.className = "d-item";
      div.innerHTML = `<strong>${esc(it.title || it.url)}</strong><div class='k-meta'>${esc(it.url)}</div>`;
      div.onclick = async () => {
        $("k-reader").textContent = "正在精读原文...";
        const f = await fetch("/api/keenable/fetch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url: it.url }) }).then((x) => x.json());
        $("k-reader").textContent = f.ok ? f.content : `读取失败: ${f.error}`;
      };
      $("k-results").appendChild(div);
    });
  };

  async function loadMonitors() {
    const r = await fetch("/api/keenable/monitors").then((x) => x.json());
    const box = $("m-list"); box.innerHTML = "";
    if (!r.ok) { box.innerHTML = `<div class='d-item'>${esc(r.error)}</div>`; return; }
    if (!r.monitors.length) { box.innerHTML = "<div class='d-item'>暂无活跃监控任务。</div>"; return; }
    r.monitors.forEach((m) => {
      const div = document.createElement("div");
      div.className = "d-item";
      div.innerHTML = `<strong>${esc(m.name)}</strong><div class='k-meta'>关键词: ${esc((m.search || {}).query || "")} · ${esc(m.min_importance)}</div>`;
      box.appendChild(div);
    });
  }
  $("m-refresh").onclick = loadMonitors;
  $("m-add").onclick = async () => {
    const q = $("m-query").value.trim(); if (!q) return;
    await fetch("/api/keenable/monitors", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ query: q, interval: $("m-interval").value }) });
    $("m-query").value = "";
    loadMonitors();
  };
  $("tm-go").onclick = async () => {
    $("tm-view").textContent = "时光机检索中...";
    const r = await fetch("/api/keenable/timemachine", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ target: $("tm-target").value, date: $("tm-date").value }) }).then((x) => x.json());
    $("tm-view").textContent = r.ok ? r.text : `错误: ${r.error}`;
  };

  // Settings Modal
  $("settings-btn").onclick = async () => {
    const data = await fetch("/api/settings").then((x) => x.json());
    const c = data.config; cachedPresets = data.presets || [];
    const ps = $("s-preset"); ps.innerHTML = "<option value=''>-- 选择预设 --</option>";
    cachedPresets.forEach((pr) => { const o = document.createElement("option"); o.value = pr.id; o.textContent = `${pr.label} (${pr.note})`; ps.appendChild(o); });
    $("s-theme").value = c.ui.theme;
    $("s-provider").value = c.llm.provider;
    $("s-model").value = c.llm.model;
    $("s-base").value = c.llm.base_url || c.llm.ollama_base_url;
    $("s-llm-key").value = "";
    $("s-k-key").value = "";
    $("s-tts-engine").value = c.tts.engine || "auto";
    $("s-voice").value = c.tts.voice;
    const bargeVal = (c.audio && c.audio.barge_in_threshold != null) ? Number(c.audio.barge_in_threshold) : 0.028;
    $("s-barge").value = String(bargeVal);
    $("s-barge-val").textContent = bargeVal.toFixed(3);
    const silVal = (c.audio && c.audio.vad_silence_ms != null) ? Number(c.audio.vad_silence_ms) : 850;
    $("s-vad-sil").value = String(silVal);
    $("s-vad-sil-val").textContent = `${silVal}ms`;
    const vpThr = (c.audio && c.audio.voiceprint_threshold != null) ? Number(c.audio.voiceprint_threshold) : 0.52;
    $("s-vp-thr").value = String(vpThr);
    $("s-vp-thr-val").textContent = vpThr.toFixed(2);
    if ($("s-startup-mode") && c.gui_agent) $("s-startup-mode").value = c.gui_agent.startup_mode || "manual";
    if ($("s-browser-mode") && c.gui_agent) $("s-browser-mode").value = c.gui_agent.browser_mode || "daily";
    if ($("s-estop-hotkey") && c.gui_agent) $("s-estop-hotkey").value = c.gui_agent.emergency_stop_hotkey || "Ctrl+Alt+Q";
    $("settings-modal").classList.add("open");
  };
  $("s-barge").oninput = (e) => {
    $("s-barge-val").textContent = Number(e.target.value).toFixed(3);
  };
  $("s-vad-sil").oninput = (e) => {
    $("s-vad-sil-val").textContent = `${e.target.value}ms`;
  };
  $("s-vp-thr").oninput = (e) => {
    $("s-vp-thr-val").textContent = Number(e.target.value).toFixed(2);
  };
  $("s-vp-enroll").onclick = async () => {
    const r = await fetch("/api/voiceprint/enroll", { method: "POST" }).then((x) => x.json());
    setVoiceprintUI(r);
    $("settings-modal").classList.remove("open");
  };
  $("s-vp-clear").onclick = async () => {
    const r = await fetch("/api/voiceprint", { method: "DELETE" }).then((x) => x.json());
    setVoiceprintUI(r);
  };
  $("s-preset").onchange = (e) => {
    const pr = cachedPresets.find((x) => x.id === e.target.value);
    if (!pr) return;
    $("s-provider").value = pr.provider; $("s-model").value = pr.model; $("s-base").value = pr.base_url;
  };
  $("s-test-k").onclick = async () => {
    $("s-test-msg").textContent = "测试中...";
    const r = await fetch("/api/settings/test-keenable", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: $("s-k-key").value }) }).then((x) => x.json());
    $("s-test-msg").textContent = r.ok ? (r.balance_usd != null ? `✅ ${r.org} · $${r.balance_usd.toFixed(2)}` : `✅ ${r.mode}`) : `❌ ${r.error}`;
  };
  $("s-save").onclick = async () => {
    await fetch("/api/settings", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        theme: $("s-theme").value,
        llm: { provider: $("s-provider").value, model: $("s-model").value, base_url: $("s-base").value, api_key: $("s-llm-key").value },
        keenable: { api_key: $("s-k-key").value },
        tts: { engine: $("s-tts-engine").value, voice: $("s-voice").value },
        audio: {
          barge_in_threshold: Number($("s-barge").value),
          vad_silence_ms: Number($("s-vad-sil").value),
          voiceprint_threshold: Number($("s-vp-thr").value),
        },
        gui_agent: {
          startup_mode: $("s-startup-mode") ? $("s-startup-mode").value : "manual",
          browser_mode: $("s-browser-mode") ? $("s-browser-mode").value : "daily",
          emergency_stop_hotkey: $("s-estop-hotkey") ? $("s-estop-hotkey").value : "Ctrl+Alt+Q",
        },
      }),
    });
    applyTheme($("s-theme").value);
    $("settings-modal").classList.remove("open");
  };
  $("settings-close").onclick = () => $("settings-modal").classList.remove("open");

  connectWS();
})();
