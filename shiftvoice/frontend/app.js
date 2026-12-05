(() => {
  const INPUT_RATE = 16000;
  const OUTPUT_RATE = 24000;

  let ws = null;
  let audioCtx = null;
  let micStream = null;
  let workletNode = null;
  let micActive = false;
  let pttMode = false;
  let noiseMode = "off";
  let serverNoiseBackend = "spectral-gate";
  let currentSessionId = null;
  let userInitiatedDisconnect = false;
  let preserveMicOnClose = false;
  let authRequired = false;
  let wsConnecting = false;
  let liveReady = false;
  let workletLoaded = false;
  let reconnectAttempts = 0;
  let reconnectTimer = null;
  const MAX_RECONNECT_DELAY_MS = 16000;

  // Audio playback queue & instant flush tracking
  let nextPlayTime = 0;
  let activeSources = [];
  let lastFlushLatencyMs = null;

  // DOM elements
  const $ = (id) => document.getElementById(id);
  const phasePill = $("phase-pill");
  const langBadge = $("lang-badge");
  const connStatus = $("conn-status");
  const phaseSelect = $("phase-select");
  const langSelect = $("lang-select");
  const micModeBtn = $("mic-mode-btn");
  const noiseBtn = $("noise-btn");
  const briefingBtn = $("briefing-btn");
  const connectBtn = $("connect-btn");
  const micBtn = $("mic-btn");
  const pttBtn = $("ptt-btn");
  const transcriptList = $("transcript-list");
  const textInput = $("text-input");
  const sendTextBtn = $("send-text-btn");
  const confirmCard = $("confirm-card");
  const confirmText = $("confirm-text");
  const confirmYesBtn = $("confirm-yes-btn");
  const confirmNoBtn = $("confirm-no-btn");
  const authTokenInput = $("auth-token-input");
  let currentPendingId = null;

  function getAuthToken() {
    const val = authTokenInput ? authTokenInput.value.trim() : "";
    if (val) {
      try { localStorage.setItem("shiftvoice_token", val); } catch (_) {}
      return val;
    }
    try { return localStorage.getItem("shiftvoice_token") || ""; } catch (_) { return ""; }
  }

  function authHeaders(extra = {}) {
    const tok = getAuthToken();
    return tok ? { ...extra, Authorization: `Bearer ${tok}` } : extra;
  }

  function detectLangTag(text) {
    if (/[\u0900-\u097F]/.test(text) || /\b(hai|nahi|karna|garam|baje|maine|wala|ka)\b/i.test(text)) {
      return "hi-en";
    }
    if (/[\u0B80-\u0BFF]/.test(text) || /\b(enna|irukku|pannu|panna|mudal|kadaisi|sutta|pattai)\b/i.test(text)) {
      return "ta-en";
    }
    return "en";
  }

  function appendTranscript(speaker, text) {
    const lang = detectLangTag(text);
    langBadge.textContent = `Lang: ${lang}`;
    const last = transcriptList.lastElementChild;
    if (last && last.dataset.speaker === speaker && last.dataset.final === "false") {
      last.querySelector(".body").textContent += text;
      transcriptList.scrollTop = transcriptList.scrollHeight;
      return;
    }
    const div = document.createElement("div");
    div.className = `msg ${speaker}`;
    div.dataset.speaker = speaker;
    div.dataset.final = "false";
    div.innerHTML = `<div class="meta">${speaker.toUpperCase()} (${lang})</div><div class="body"></div>`;
    div.querySelector(".body").textContent = text;
    transcriptList.appendChild(div);
    transcriptList.scrollTop = transcriptList.scrollHeight;
  }

  function finalizeTranscript(speaker) {
    const last = transcriptList.lastElementChild;
    if (last && last.dataset.speaker === speaker) {
      last.dataset.final = "true";
    }
  }

  function flushAudioPlayback() {
    const startFlush = performance.now();
    for (const src of activeSources) {
      try {
        src.stop();
        src.disconnect();
      } catch (_) {}
    }
    activeSources = [];
    if (audioCtx) {
      nextPlayTime = audioCtx.currentTime;
    }
    const flushMs = Number((performance.now() - startFlush).toFixed(2));
    lastFlushLatencyMs = flushMs;
    console.debug(`Audio playback flushed in ${flushMs} ms`);
    return flushMs;
  }

  function playPcm24k(arrayBuffer) {
    if (!audioCtx) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume();
    }
    const int16 = new Int16Array(arrayBuffer);
    const float32 = new Float32Array(int16.length);
    for (let i = 0; i < int16.length; i++) {
      float32[i] = int16[i] / 32768.0;
    }
    const audioBuffer = audioCtx.createBuffer(1, float32.length, OUTPUT_RATE);
    audioBuffer.copyToChannel(float32, 0);

    const src = audioCtx.createBufferSource();
    src.buffer = audioBuffer;
    src.connect(audioCtx.destination);

    const now = audioCtx.currentTime;
    if (nextPlayTime < now) {
      nextPlayTime = now + 0.02;
    }
    src.start(nextPlayTime);
    nextPlayTime += audioBuffer.duration;
    activeSources.push(src);
    src.onended = () => {
      activeSources = activeSources.filter((s) => s !== src);
    };
  }

  function formatCmmsStatus(sync) {
    if (!sync || !sync.status) return "";
    const st = String(sync.status).toUpperCase();
    const mode = sync.provider_mode ? ` (${sync.provider_mode})` : "";
    if (st === "SYNCED") {
      return `CMMS SYNCED${mode}: ${sync.external_id || "external ID recorded"}`;
    }
    if (st === "SYNC_PENDING" || st === "RETRY_PENDING" || st === "SYNCING") {
      return `LOCAL COMMITTED — CMMS ${st}${mode} (external work order not yet confirmed)`;
    }
    if (st === "FAILED_REQUIRES_REVIEW") {
      return `LOCAL COMMITTED — CMMS FAILED_REQUIRES_REVIEW${mode}: ${sync.error || "manual review required"}`;
    }
    return `LOCAL_COMMITTED${mode} (external CMMS sync not performed)`;
  }

  function addActionLog(tool, args, result) {
    const logEl = $("action-log");
    const box = document.createElement("div");
    box.className = "item-box";
    const cmmsNote = result && result.cmms_sync ? `<br/><em>${formatCmmsStatus(result.cmms_sync)}</em>` : "";
    box.innerHTML = `<strong>${tool}</strong><br/><code>${JSON.stringify(args)}</code><br/><span>${JSON.stringify(result).slice(0, 180)}</span>${cmmsNote}`;
    logEl.prepend(box);
  }

  function renderSources(passages) {
    const el = $("sources-list");
    el.innerHTML = "";
    if (!passages || passages.length === 0) {
      el.innerHTML = '<div class="item-box">No sources matched threshold.</div>';
      return;
    }
    for (const p of passages) {
      const box = document.createElement("div");
      box.className = "item-box";
      const isSafety = /SAF-01|safety|bypass|loto/i.test(`${p.source} ${p.text}`);
      const safetyTag = isSafety ? '<span class="badge safety">SAFETY CRITICAL</span>' : "";
      box.innerHTML = `<div class="citation-head"><button class="citation-link" type="button">${p.source}#${p.section}</button><span>${safetyTag} (${p.score?.toFixed(2) ?? "?"})</span></div><div>${p.text}</div>`;
      el.appendChild(box);
    }
  }

  async function refreshFloorState() {
    try {
      const res = await fetch("/api/floor-state", { headers: authHeaders() });
      if (!res.ok) return;
      const data = await res.json();
      const countEl = $("committed-count");
      if (countEl && data.committed_mutations != null) {
        countEl.textContent = String(data.committed_mutations);
      }
      const grid = $("floor-equipment-grid");
      if (grid && Array.isArray(data.equipment)) {
        grid.innerHTML = "";
        for (const eq of data.equipment) {
          const st = String(eq.status || "running").toLowerCase();
          const card = document.createElement("div");
          card.className = `equip-card ${st}`;
          card.innerHTML = `<div class="equip-top"><span class="mono">${eq.id}</span><span class="badge ${st}">${eq.status}</span></div><div class="equip-name" title="${eq.name}">${eq.name}</div><div class="equip-area">${eq.area}</div>`;
          grid.appendChild(card);
        }
      }
      const stockEl = $("stock-list");
      if (stockEl && Array.isArray(data.stock)) {
        stockEl.innerHTML = "";
        for (const item of data.stock) {
          const row = document.createElement("div");
          row.className = "stock-row";
          const qtyClass = Number(item.qty) <= 0 ? "zero" : "ok";
          row.innerHTML = `<span><span class="mono">${item.part_id}</span> · Bin ${item.bin}</span><span class="stock-qty ${qtyClass}">Avail: ${item.qty}</span>`;
          stockEl.appendChild(row);
        }
      }
    } catch (_) {}
  }

  const SEVERITY_ORDER = { critical: 0, high: 1, medium: 2, low: 3 };

  function renderBriefing(items) {
    const el = $("briefing-list");
    el.innerHTML = "";
    if (!items || items.length === 0) {
      el.innerHTML = '<div class="item-box">No open briefing items.</div>';
      return;
    }
    const sorted = [...items].sort((a, b) => {
      const sa = SEVERITY_ORDER[String(a.severity || "").toLowerCase()] ?? 99;
      const sb = SEVERITY_ORDER[String(b.severity || "").toLowerCase()] ?? 99;
      return sa - sb;
    });
    for (const item of sorted) {
      const sev = String(item.severity || "info").toLowerCase();
      const box = document.createElement("div");
      box.className = `item-box ${sev === "critical" || sev === "high" ? "critical" : ""}`;
      box.textContent = `[${sev.toUpperCase()}] ${item.equipment_id}: ${item.summary} (${item.source || "handover"})`;
      el.appendChild(box);
    }
  }

  function updateHandoverFields(d) {
    if (!d || typeof d !== "object") return;
    $("h-equipment").textContent = d.equipment_id || "—";
    $("h-issue").textContent = d.issue || "—";
    $("h-action").textContent = d.action_taken || "—";
    $("h-risk").textContent = d.open_risk || "—";
    $("h-due").textContent = d.follow_up_due || "—";
    $("h-owner").textContent = d.owner || "—";
  }

  function extractHandoverDraft(res) {
    if (!res || typeof res !== "object") return null;
    return res.result?.handover_draft || res.handover_draft || null;
  }

  function updateNoiseButtonUI() {
    if (noiseMode === "off") {
      noiseBtn.textContent = "Noise Filter: OFF";
    } else {
      noiseBtn.textContent = `Noise Filter: ON (${serverNoiseBackend || "spectral-gate"})`;
    }
  }

  async function syncNoiseFromHealth() {
    try {
      const res = await fetch("/health");
      if (!res.ok) return;
      const data = await res.json();
      const filter = String(data.noise_filter || "off").toLowerCase();
      const backend = String(
        data.noise_backend || (filter === "off" ? "off" : "spectral-gate")
      ).toLowerCase();
      if (backend !== "off") {
        serverNoiseBackend = backend;
      }
      authRequired = Boolean(data.auth_required);
      if (data.auth_required && authTokenInput) {
        authTokenInput.style.display = "inline-block";
        if (!authTokenInput.value) authTokenInput.value = getAuthToken();
        const logoutBtn = $("logout-btn");
        const loginLink = $("login-link");
        if (getAuthToken()) {
          if (logoutBtn) logoutBtn.style.display = "inline-block";
          if (loginLink) loginLink.style.display = "none";
        }
      }
      noiseMode = filter === "off" ? "off" : serverNoiseBackend;
      updateNoiseButtonUI();
    } catch (_) {}
  }

  async function setPhase(phase) {
    const res = await fetch("/api/phase", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        phase,
        session_id: currentSessionId,
        listener_lang: langSelect.value,
      }),
    });
    if (res.ok) {
      phasePill.textContent = phase;
      phaseSelect.value = phase;
    }
  }

  function updateMetricsUI(m) {
    if (!m) return;
    if (m.last_latency_ms != null) $("m-last").textContent = `${m.last_latency_ms} ms`;
    if (m.p50_latency_ms != null) $("m-p50").textContent = `${m.p50_latency_ms} ms`;
    if (m.p95_latency_ms != null) $("m-p95").textContent = `${m.p95_latency_ms} ms`;
    if (m.noise_overhead_ms != null) $("m-noise").textContent = `${m.noise_overhead_ms} ms`;
    if (m.interruptions != null) $("m-interrupts").textContent = m.interruptions;
    if (m.tokens_in != null) $("m-tokens").textContent = `${m.tokens_in} / ${m.tokens_out}`;
    if (m.estimated_cost_usd != null) $("m-cost").textContent = `$${m.estimated_cost_usd.toFixed(4)}`;
  }

  async function refreshMetrics() {
    try {
      const qs = currentSessionId ? `?session_id=${encodeURIComponent(currentSessionId)}` : "";
      const res = await fetch(`/api/metrics${qs}`, { headers: authHeaders() });
      if (res.ok) {
        updateMetricsUI(await res.json());
      }
    } catch (_) {}
  }

  function handleServerJson(msg) {
    switch (msg.type) {
      case "session_ready":
        if (msg.session_id) currentSessionId = msg.session_id;
        connStatus.textContent = "Connecting Live...";
        connStatus.className = "pill";
        syncNoiseFromHealth();
        break;
      case "live_connected":
        if (msg.session_id) currentSessionId = msg.session_id;
        liveReady = true;
        connStatus.textContent = "Connected";
        connStatus.className = "pill connected";
        micBtn.disabled = false;
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "set_noise_filter", mode: noiseMode }));
        }
        break;
      case "error":
        appendTranscript("agent", `[Error] ${msg.message || "Live session error"}`);
        finalizeTranscript("agent");
        break;
      case "noise_filter":
        if (msg.backend && msg.backend !== "off") {
          serverNoiseBackend = String(msg.backend).toLowerCase();
        }
        noiseMode = String(msg.mode || "off").toLowerCase();
        updateNoiseButtonUI();
        break;
      case "interrupted": {
        const flushMs = flushAudioPlayback();
        const flushEl = $("m-flush");
        if (flushEl) flushEl.textContent = `${flushMs} ms`;
        const lastMsg = transcriptList.lastElementChild;
        if (lastMsg && lastMsg.dataset.speaker === "agent") {
          lastMsg.classList.add("interrupted");
          const meta = lastMsg.querySelector(".meta");
          if (meta && !meta.querySelector(".badge")) {
            meta.insertAdjacentHTML("beforeend", ' <span class="badge critical">INTERRUPTED</span>');
          }
        }
        finalizeTranscript("agent");
        refreshMetrics();
        break;
      }
      case "transcript":
        appendTranscript(msg.speaker, msg.text);
        if (msg.finished) finalizeTranscript(msg.speaker);
        break;
      case "turn_complete":
        finalizeTranscript("user");
        finalizeTranscript("agent");
        refreshMetrics();
        break;
      case "latency": {
        $("m-last").textContent = `${msg.latency_ms} ms`;
        const hudLat = $("hud-first-audio");
        if (hudLat) hudLat.textContent = `${Math.round(msg.latency_ms)} ms`;
        refreshMetrics();
        break;
      }
      case "phase_changed":
        phasePill.textContent = msg.phase;
        phaseSelect.value = msg.phase;
        break;
      case "tool_event":
        addActionLog(msg.tool, msg.args, msg.result);
        if (msg.tool === "lookup_equipment" && msg.result) {
          $("u-equipment").textContent = msg.result.equipment_id || (msg.result.candidates || []).map(c => c.id).join(", ") || "—";
          $("u-glossary").textContent = msg.result.matched_term ? `${msg.result.matched_term} (${msg.result.confidence})` : "—";
          $("u-intent").textContent = "Equipment lookup";
        } else if (msg.tool === "search_knowledge" && msg.result) {
          renderSources(msg.result.passages || []);
          $("u-intent").textContent = "Knowledge search";
        } else if (msg.tool === "get_briefing" && msg.result) {
          renderBriefing(msg.result.items || []);
          $("u-intent").textContent = "Shift briefing";
        } else if (msg.tool === "propose_action" && msg.result && msg.result.pending_id) {
          currentPendingId = msg.result.pending_id;
          confirmText.textContent = msg.result.readback;
          confirmCard.style.display = "flex";
          if (msg.args && msg.args.tool === "log_handover" && msg.args.args) {
            updateHandoverFields(msg.args.args.record || msg.args.args);
          }
        } else if (msg.tool === "confirm_action") {
          confirmCard.style.display = "none";
          currentPendingId = null;
        }
        const draft = extractHandoverDraft(msg.result);
        if (draft) {
          updateHandoverFields(draft);
        }
        refreshMetrics();
        break;
      case "error":
        appendTranscript("agent", `[Error] ${msg.message}`);
        break;
    }
  }

  async function openWs() {
    if (wsConnecting || (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN))) {
      return;
    }
    userInitiatedDisconnect = false;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const lang = langSelect.value;
    const tok = getAuthToken();
    let ticketParam = "";
    if (authRequired || tok) {
      wsConnecting = true;
      try {
        const res = await fetch("/api/ws-ticket", {
          method: "POST",
          headers: authHeaders(),
        });
        if (!res.ok) {
          connStatus.textContent = "Unauthorized";
          connStatus.className = "pill disconnected";
          connectBtn.textContent = "Connect";
          return;
        }
        const ticketData = await res.json();
        if (!ticketData || !ticketData.ticket) {
          connStatus.textContent = "Unauthorized";
          connStatus.className = "pill disconnected";
          connectBtn.textContent = "Connect";
          return;
        }
        ticketParam = `&ticket=${encodeURIComponent(ticketData.ticket)}`;
      } catch (_) {
        connStatus.textContent = "Auth Error";
        connStatus.className = "pill disconnected";
        connectBtn.textContent = "Connect";
        return;
      } finally {
        wsConnecting = false;
      }
    }
    ws = new WebSocket(`${proto}://${location.host}/ws/voice?lang=${encodeURIComponent(lang)}&ptt=${pttMode}${ticketParam}`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      reconnectAttempts = 0;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      connectBtn.textContent = "Disconnect";
      connStatus.textContent = "Connecting Live...";
    };
    ws.onclose = () => {
      liveReady = false;
      currentSessionId = null;
      connectBtn.textContent = "Connect";
      connStatus.textContent = "Disconnected";
      connStatus.className = "pill disconnected";
      micBtn.disabled = true;
      if (!preserveMicOnClose) {
        stopMic();
      }
      preserveMicOnClose = false;

      const shouldReconnect = !userInitiatedDisconnect;
      userInitiatedDisconnect = false;
      if (shouldReconnect) {
        const delay = Math.min(1000 * Math.pow(2, reconnectAttempts), MAX_RECONNECT_DELAY_MS);
        reconnectAttempts += 1;
        connStatus.textContent = `Reconnecting in ${Math.round(delay / 1000)}s...`;
        reconnectTimer = setTimeout(() => {
          reconnectTimer = null;
          openWs();
        }, delay);
      }
    };
    ws.onmessage = (ev) => {
      if (typeof ev.data === "string") {
        handleServerJson(JSON.parse(ev.data));
      } else {
        playPcm24k(ev.data);
      }
    };
  }

  function connectWs() {
    if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) {
      userInitiatedDisconnect = true;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      ws.close();
      return;
    }
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    reconnectAttempts = 0;
    openWs();
  }

  async function startMic() {
    if (micActive) {
      stopMic();
      return;
    }
    if (!audioCtx) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    if (audioCtx.state === "suspended") await audioCtx.resume();
    if (!workletLoaded) {
      await audioCtx.audioWorklet.addModule("/audio-worklet.js");
      workletLoaded = true;
    }
    micStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    const source = audioCtx.createMediaStreamSource(micStream);
    workletNode = new AudioWorkletNode(audioCtx, "pcm-capture-processor", {
      processorOptions: { targetSampleRate: INPUT_RATE },
    });
    workletNode.port.onmessage = (ev) => {
      if (liveReady && ws && ws.readyState === WebSocket.OPEN && ws.bufferedAmount < 32768) {
        if (!pttMode || pttBtn.classList.contains("ptt-active")) {
          ws.send(ev.data);
        }
      }
    };
    source.connect(workletNode);
    micActive = true;
    micBtn.textContent = "Stop Live Mic";
    micBtn.className = "danger";
    const wave = $("wave-line");
    if (wave) wave.classList.add("active");
  }

  function stopMic() {
    if (workletNode) { workletNode.disconnect(); workletNode = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    micActive = false;
    micBtn.textContent = "Start Live Mic";
    micBtn.className = "mic-hero";
    const wave = $("wave-line");
    if (wave) wave.classList.remove("active");
  }

  connectBtn.onclick = connectWs;
  micBtn.onclick = startMic;

  micModeBtn.onclick = () => {
    pttMode = !pttMode;
    micModeBtn.textContent = pttMode ? "Mic: Push-to-Talk" : "Mic: Open";
    pttBtn.style.display = pttMode ? "inline-block" : "none";
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      // Reconnect so Live session updates automatic_activity_detection.disabled without killing mic
      preserveMicOnClose = true;
      userInitiatedDisconnect = true;
      ws.close();
      setTimeout(openWs, 150);
    }
  };

  function startPtt() {
    if (pttBtn.classList.contains("ptt-active")) return;
    pttBtn.classList.add("ptt-active");
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ptt_start" }));
  }

  function endPtt() {
    if (!pttBtn.classList.contains("ptt-active")) return;
    pttBtn.classList.remove("ptt-active");
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ptt_end" }));
  }

  pttBtn.onpointerdown = (e) => {
    if (e && e.preventDefault) e.preventDefault();
    startPtt();
  };
  pttBtn.onpointerup = endPtt;
  pttBtn.onpointercancel = endPtt;
  pttBtn.onpointerleave = endPtt;

  noiseBtn.onclick = () => {
    noiseMode = noiseMode === "off" ? (serverNoiseBackend || "spectral-gate") : "off";
    updateNoiseButtonUI();
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "set_noise_filter", mode: noiseMode }));
    }
  };

  phaseSelect.onchange = async () => {
    await setPhase(phaseSelect.value);
  };

  langSelect.onchange = async () => {
    const activePhase = phaseSelect.value || phasePill.textContent || "IDLE";
    await setPhase(activePhase);
  };

  briefingBtn.onclick = async () => {
    await setPhase("BRIEF");
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "text_input", text: "Please give me the shift briefing for Line 3." }));
    }
  };

  sendTextBtn.onclick = () => {
    const text = textInput.value.trim();
    if (!text) return;
    appendTranscript("user", text);
    finalizeTranscript("user");
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "text_input", text }));
    }
    textInput.value = "";
  };
  textInput.onkeydown = (e) => { if (e.key === "Enter") sendTextBtn.click(); };

  confirmYesBtn.onclick = async () => {
    if (!currentPendingId) return;
    const pendingId = currentPendingId;
    const res = await fetch("/api/confirm", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        pending_id: pendingId,
        user_confirmed: true,
        session_id: currentSessionId,
      }),
    });
    const data = await res.json();
    addActionLog("confirm_action(UI)", { pending_id: pendingId, user_confirmed: true }, data);
    const draft = extractHandoverDraft(data);
    if (draft) {
      updateHandoverFields(draft);
    }
    confirmCard.style.display = "none";
    currentPendingId = null;
    refreshMetrics();
    refreshFloorState();
  };

  confirmNoBtn.onclick = async () => {
    if (!currentPendingId) return;
    const pendingId = currentPendingId;
    const res = await fetch("/api/confirm", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        pending_id: pendingId,
        user_confirmed: false,
        session_id: currentSessionId,
      }),
    });
    const data = await res.json();
    addActionLog("confirm_action(UI)", { pending_id: pendingId, user_confirmed: false }, data);
    confirmCard.style.display = "none";
    currentPendingId = null;
    refreshMetrics();
    refreshFloorState();
  };

  // Hydrate operator preferences from /login.html if present
  try {
    const savedLang = localStorage.getItem("shiftvoice_lang");
    if (savedLang && langSelect) langSelect.value = savedLang;
    const savedRole = localStorage.getItem("shiftvoice_role");
    if (savedRole && phaseSelect) {
      phaseSelect.value = savedRole;
      phasePill.textContent = savedRole;
    }
    const opName = localStorage.getItem("shiftvoice_operator");
    const loginLink = $("login-link");
    if (opName && loginLink) loginLink.textContent = opName;
  } catch (_) {}

  const logoutBtn = $("logout-btn");
  if (logoutBtn) {
    logoutBtn.onclick = () => {
      try {
        localStorage.removeItem("shiftvoice_token");
        localStorage.removeItem("shiftvoice_operator");
      } catch (_) {}
      window.location.href = "/login.html";
    };
  }

  syncNoiseFromHealth();
  refreshFloorState();
  setInterval(refreshMetrics, 5000);
  setInterval(refreshFloorState, 8000);
})();
