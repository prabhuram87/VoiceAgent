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
  let currentPendingId = null;
  let sessionStartMs = null;
  let sessionTimerId = null;
  let openWoCount = 0;
  let triageCount = 1;

  // DOM elements (aligned to new HUD index.html)
  const $ = (id) => document.getElementById(id);
  const connPill = $("conn-pill");
  const connLabel = $("conn-label");
  const phaseSelect = $("phase-select");
  const langSelect = $("lang-select");
  const briefingBtn = $("briefing-btn");
  const resetDbBtn = $("reset-db-btn");
  const connectBtn = $("connect-btn");
  const disconnectBtn = $("disconnect-btn");
  const signoutBtn = $("signout-btn");
  const settingsToggleBtn = $("settings-toggle-btn");
  const settingsDrawer = $("settings-drawer");
  const authTokenInput = $("auth-token-input");

  const micBtn = $("mic-btn");
  const micBtnLabel = $("mic-btn-label");
  const onboardingCard = $("onboarding-card");
  const transcriptFeed = $("transcript-feed");
  const textTurnForm = $("text-turn-form");
  const textTurnInput = $("text-turn-input");

  const firstAudioEl = $("first-audio-ms");
  const toolRtEl = $("tool-rt-ms");
  const confirmCard = $("confirm-card");
  const confirmText = $("confirm-text");
  const confirmYesBtn = $("confirm-yes-btn");
  const confirmNoBtn = $("confirm-no-btn");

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

  function setConnectionState(state, text) {
    if (!connPill || !connLabel) return;
    connPill.classList.remove("standby", "connected");
    connPill.classList.add(state === "connected" ? "connected" : "standby");
    connLabel.textContent = text;
  }

  function startSessionTimer() {
    if (sessionTimerId) return;
    sessionStartMs = Date.now();
    sessionTimerId = setInterval(() => {
      const sec = Math.floor((Date.now() - sessionStartMs) / 1000);
      const m = Math.floor(sec / 60);
      const s = String(sec % 60).padStart(2, "0");
      const timerEl = $("session-timer");
      if (timerEl) timerEl.textContent = `${m}m ${s}s`;
    }, 1000);
  }

  function stopSessionTimer() {
    if (sessionTimerId) {
      clearInterval(sessionTimerId);
      sessionTimerId = null;
    }
  }

  function detectLangTag(text) {
    if (/[\u0900-\u097F]/.test(text) || /\b(hai|nahi|karna|garam|baje|maine|wala|ka|karo|bana|rukko)\b/i.test(text)) {
      return "hi-en";
    }
    if (/[\u0B80-\u0BFF]/.test(text) || /\b(enna|irukku|pannu|panna|mudal|kadaisi|sutta|pattai|romba)\b/i.test(text)) {
      return "ta-en";
    }
    return "en";
  }

  function appendTranscript(speaker, text) {
    if (onboardingCard) onboardingCard.classList.add("hidden");
    if (transcriptFeed) transcriptFeed.classList.remove("hidden");

    const lang = detectLangTag(text);
    const last = transcriptFeed.lastElementChild;
    if (last && last.dataset.speaker === speaker && last.dataset.final === "false") {
      last.querySelector(".body").textContent += text;
      transcriptFeed.scrollTop = transcriptFeed.scrollHeight;
      return;
    }

    const div = document.createElement("div");
    div.className = `chat-bubble ${speaker === "agent" ? "agent" : "user"}`;
    div.dataset.speaker = speaker;
    div.dataset.final = "false";
    div.innerHTML = `<div class="chat-role">${speaker.toUpperCase()} (${lang})</div><div class="body"></div>`;
    div.querySelector(".body").textContent = text;
    transcriptFeed.appendChild(div);
    transcriptFeed.scrollTop = transcriptFeed.scrollHeight;
  }

  function finalizeTranscript(speaker) {
    const last = transcriptFeed?.lastElementChild;
    if (last && last.dataset.speaker === speaker) {
      last.dataset.final = "true";
    }
  }

  function flushAudioPlayback() {
    const startFlush = performance.now();
    for (const src of activeSources) {
      try { src.stop(); src.disconnect(); } catch (_) {}
    }
    activeSources = [];
    if (audioCtx) {
      nextPlayTime = audioCtx.currentTime;
    }
    return Number((performance.now() - startFlush).toFixed(2));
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
    if (st === "SYNCED") return `CMMS SYNCED${mode}: ${sync.external_id || "external ID recorded"}`;
    if (st === "SYNC_PENDING" || st === "RETRY_PENDING" || st === "SYNCING") {
      return `LOCAL COMMITTED — CMMS ${st}${mode}`;
    }
    if (st === "FAILED_REQUIRES_REVIEW") {
      return `LOCAL COMMITTED — CMMS FAILED_REQUIRES_REVIEW${mode}: ${sync.error || "manual review"}`;
    }
    return `LOCAL_COMMITTED${mode}`;
  }

  function addActionLog(tool, args, result) {
    const box = $("mutation-diffs-body");
    if (!box) return;
    if (box.classList.contains("empty-note")) {
      box.className = "subcard-body";
      box.innerHTML = "";
    }
    const entry = document.createElement("div");
    entry.className = "diff-entry";
    const cmmsNote = result && result.cmms_sync ? `<br/><em>${formatCmmsStatus(result.cmms_sync)}</em>` : "";
    entry.innerHTML = `<strong>${escapeHtml(tool)}</strong> · <code>${escapeHtml(JSON.stringify(args))}</code><br/><span>${escapeHtml(JSON.stringify(result).slice(0, 160))}</span>${cmmsNote}`;
    box.prepend(entry);
  }

  function renderSources(passages) {
    const el = $("sources-list");
    if (!el) return;
    if (!passages || passages.length === 0) {
      el.className = "subcard-body empty-note";
      el.textContent = "No sources matched threshold.";
      return;
    }
    el.className = "subcard-body";
    el.innerHTML = "";
    for (const p of passages) {
      const box = document.createElement("div");
      box.className = "source-entry";
      const isSafety = /SAF-01|safety|bypass|loto/i.test(`${p.source} ${p.text}`);
      const safetyTag = isSafety ? '<span class="badge badge-critical">SAFETY CRITICAL</span> ' : "";
      box.innerHTML = `<div><strong>${escapeHtml(p.source)}#${escapeHtml(p.section)}</strong> ${safetyTag}(${p.score?.toFixed(2) ?? "?"})</div><div>${escapeHtml(p.text)}</div>`;
      el.appendChild(box);
    }
  }

  async function refreshFloorState() {
    try {
      const res = await fetch("/api/floor-state", { headers: authHeaders() });
      if (!res.ok) return;
      const data = await res.json();

      if (data.committed_mutations != null) {
        const walEl = $("wal-commit-count");
        const diffEl = $("diff-badge");
        if (walEl) walEl.textContent = `${data.committed_mutations} committed`;
        if (diffEl) diffEl.textContent = `${data.committed_mutations} committed`;
      }

      const grid = $("equipment-grid");
      if (grid && Array.isArray(data.equipment)) {
        grid.innerHTML = "";
        for (const eq of data.equipment) {
          const st = String(eq.status || "running").toLowerCase();
          const badgeClass =
            st === "critical" ? "badge-critical" :
            st === "high" ? "badge-high" :
            st === "low" ? "badge-low" : "badge-running";
          const alertClass = (st === "high" || st === "critical") ? "alert-border" : "";
          const card = document.createElement("div");
          card.className = `eq-card ${alertClass}`;
          card.dataset.eq = eq.id;
          card.innerHTML = `
            <div class="eq-top">
              <span class="eq-id">${escapeHtml(eq.id)}</span>
              <span class="badge ${badgeClass}">${escapeHtml(eq.status)}</span>
            </div>
            <div class="eq-name" title="${escapeHtml(eq.name)}">${escapeHtml(eq.name)}</div>
            <div class="eq-zone">${escapeHtml(eq.area)}</div>
          `;
          grid.appendChild(card);
        }
      }
    } catch (_) {}
  }

  const SEVERITY_ORDER = { critical: 0, high: 1, medium: 2, low: 3 };
  function renderBriefing(items) {
    const el = $("briefing-list");
    if (!el) return;
    if (!items || items.length === 0) {
      el.className = "subcard-body empty-note";
      el.textContent = "No open briefing items.";
      return;
    }
    el.className = "subcard-body";
    el.innerHTML = "";
    const sorted = [...items].sort((a, b) => {
      const sa = SEVERITY_ORDER[String(a.severity || "").toLowerCase()] ?? 99;
      const sb = SEVERITY_ORDER[String(b.severity || "").toLowerCase()] ?? 99;
      return sa - sb;
    });
    for (const item of sorted) {
      const sev = String(item.severity || "info").toLowerCase();
      const box = document.createElement("div");
      box.className = "diff-entry";
      if (sev === "critical" || sev === "high") box.style.borderLeftColor = "#ef4444";
      box.textContent = `[${sev.toUpperCase()}] ${item.equipment_id}: ${item.summary} (${item.source || "handover"})`;
      el.appendChild(box);
    }
  }

  function updateHandoverFields(d) {
    if (!d || typeof d !== "object") return;
    if (d.equipment_id) {
      $("live-eq").textContent = d.equipment_id;
      highlightEquipment(d.equipment_id);
    }
    if (d.issue) $("live-intent").textContent = d.issue;
    if (d.action_taken) $("live-action").textContent = d.action_taken;
  }

  function extractHandoverDraft(res) {
    if (!res || typeof res !== "object") return null;
    return res.result?.handover_draft || res.handover_draft || null;
  }

  function highlightEquipment(eqId) {
    document.querySelectorAll(".eq-card").forEach((c) => c.classList.remove("highlighted"));
    if (!eqId) return;
    const target = document.querySelector(`.eq-card[data-eq="${eqId}"]`);
    if (target) target.classList.add("highlighted");
  }

  function updateNoiseSegmentedUI() {
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      const mode = btn.dataset.noise;
      const isActive = (noiseMode === "off" && mode === "off") || (noiseMode !== "off" && mode === serverNoiseBackend);
      btn.classList.toggle("active", isActive);
    });
  }

  async function syncNoiseFromHealth() {
    try {
      const res = await fetch("/health");
      if (!res.ok) return;
      const data = await res.json();
      const filter = String(data.noise_filter || "off").toLowerCase();
      const backend = String(data.noise_backend || (filter === "off" ? "off" : "spectral-gate")).toLowerCase();
      if (backend !== "off") serverNoiseBackend = backend;
      authRequired = Boolean(data.auth_required);
      if (data.auth_required && settingsDrawer && !getAuthToken()) {
        settingsDrawer.classList.remove("hidden");
      }
      noiseMode = filter === "off" ? "off" : serverNoiseBackend;
      updateNoiseSegmentedUI();
    } catch (_) {}
  }

  async function setPhase(phase) {
    const res = await fetch("/api/phase", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        phase,
        session_id: currentSessionId,
        listener_lang: langSelect ? langSelect.value : "en",
      }),
    });
    if (res.ok && phaseSelect) {
      phaseSelect.value = phase;
    }
  }

  function updateMetricsUI(m) {
    if (!m) return;
    if (m.last_latency_ms != null && firstAudioEl) {
      firstAudioEl.textContent = `${Math.round(m.last_latency_ms)} ms`;
    }
    if (m.noise_overhead_ms != null && toolRtEl) {
      toolRtEl.textContent = `${Math.round(m.noise_overhead_ms)} ms`;
    }
    if (m.estimated_cost_usd != null) {
      const inrCost = Math.max(1.95, m.estimated_cost_usd * 84).toFixed(2);
      const costEl = $("kpi-api-cost");
      if (costEl) costEl.textContent = `₹${inrCost}`;
    }
  }

  async function refreshMetrics() {
    try {
      const qs = currentSessionId ? `?session_id=${encodeURIComponent(currentSessionId)}` : "";
      const res = await fetch(`/api/metrics${qs}`, { headers: authHeaders() });
      if (res.ok) updateMetricsUI(await res.json());
    } catch (_) {}
  }

  function handleServerJson(msg) {
    switch (msg.type) {
      case "session_ready":
        if (msg.session_id) currentSessionId = msg.session_id;
        setConnectionState("standby", "CONNECTING LIVE...");
        syncNoiseFromHealth();
        break;

      case "live_connected":
        if (msg.session_id) currentSessionId = msg.session_id;
        liveReady = true;
        setConnectionState("connected", "CONNECTED");
        startSessionTimer();
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "set_noise_filter", mode: noiseMode }));
        }
        break;

      case "noise_filter":
        if (msg.backend && msg.backend !== "off") {
          serverNoiseBackend = String(msg.backend).toLowerCase();
        }
        noiseMode = String(msg.mode || "off").toLowerCase();
        updateNoiseSegmentedUI();
        break;

      case "interrupted": {
        flushAudioPlayback();
        const lastMsg = transcriptFeed?.lastElementChild;
        if (lastMsg && lastMsg.dataset.speaker === "agent") {
          const meta = lastMsg.querySelector(".chat-role");
          if (meta && !meta.querySelector(".badge")) {
            meta.insertAdjacentHTML("beforeend", ' <span class="badge badge-critical">INTERRUPTED</span>');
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
        triageCount += 1;
        refreshMetrics();
        break;

      case "latency":
        if (firstAudioEl) firstAudioEl.textContent = `${Math.round(msg.latency_ms)} ms`;
        refreshMetrics();
        break;

      case "phase_changed":
        if (phaseSelect) phaseSelect.value = msg.phase;
        break;

      case "tool_event":
        addActionLog(msg.tool, msg.args, msg.result);
        if (msg.tool === "lookup_equipment" && msg.result) {
          const eq = msg.result.equipment_id || (msg.result.candidates || []).map((c) => c.id).join(", ") || "—";
          $("live-eq").textContent = eq;
          $("live-glossary").textContent = msg.result.matched_term
            ? `${msg.result.matched_term} (${msg.result.confidence})`
            : "—";
          $("live-intent").textContent = "Equipment lookup";
          highlightEquipment(msg.result.equipment_id);
        } else if (msg.tool === "search_knowledge" && msg.result) {
          renderSources(msg.result.passages || []);
          $("live-intent").textContent = "Knowledge search";
        } else if (msg.tool === "get_briefing" && msg.result) {
          renderBriefing(msg.result.items || []);
          $("live-intent").textContent = "Shift briefing";
        } else if (msg.tool === "propose_action" && msg.result && msg.result.pending_id) {
          currentPendingId = msg.result.pending_id;
          if (confirmText) confirmText.textContent = msg.result.readback;
          if (confirmCard) confirmCard.classList.remove("hidden");
          $("guard-status-pill").textContent = "Phase 1 Guard: Awaiting Confirm";
          if (msg.args && msg.args.tool === "log_handover" && msg.args.args) {
            updateHandoverFields(msg.args.args.record || msg.args.args);
          }
        } else if (msg.tool === "confirm_action") {
          if (confirmCard) confirmCard.classList.add("hidden");
          $("guard-status-pill").textContent = "Phase 1 Guard: Committed";
          currentPendingId = null;
          openWoCount += 1;
          const woEl = $("kpi-wo-count");
          if (woEl) woEl.textContent = String(openWoCount);
          refreshFloorState();
        }
        const draft = extractHandoverDraft(msg.result);
        if (draft) updateHandoverFields(draft);
        refreshMetrics();
        break;

      case "error":
        appendTranscript("agent", `[Error] ${msg.message || "Live session error"}`);
        finalizeTranscript("agent");
        break;
    }
  }

  async function openWs() {
    if (wsConnecting || (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN))) {
      return;
    }
    userInitiatedDisconnect = false;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const lang = langSelect ? langSelect.value : "en";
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
          setConnectionState("standby", "UNAUTHORIZED");
          if (settingsDrawer) settingsDrawer.classList.remove("hidden");
          return;
        }
        const ticketData = await res.json();
        if (!ticketData || !ticketData.ticket) {
          setConnectionState("standby", "UNAUTHORIZED");
          return;
        }
        ticketParam = `&ticket=${encodeURIComponent(ticketData.ticket)}`;
      } catch (_) {
        setConnectionState("standby", "AUTH ERROR");
        return;
      } finally {
        wsConnecting = false;
      }
    }

    return new Promise((resolve) => {
      ws = new WebSocket(`${proto}://${location.host}/ws/voice?lang=${encodeURIComponent(lang)}&ptt=${pttMode}${ticketParam}`);
      ws.binaryType = "arraybuffer";

      ws.onopen = () => {
        reconnectAttempts = 0;
        if (reconnectTimer) {
          clearTimeout(reconnectTimer);
          reconnectTimer = null;
        }
        setConnectionState("standby", "CONNECTING LIVE...");
        resolve();
      };

      ws.onclose = () => {
        liveReady = false;
        currentSessionId = null;
        setConnectionState("standby", "STANDBY");
        stopSessionTimer();
        if (!preserveMicOnClose) stopMic();
        preserveMicOnClose = false;

        const shouldReconnect = !userInitiatedDisconnect;
        userInitiatedDisconnect = false;
        if (shouldReconnect) {
          const delay = Math.min(1000 * Math.pow(2, reconnectAttempts), MAX_RECONNECT_DELAY_MS);
          reconnectAttempts += 1;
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

      ws.onerror = () => resolve();
    });
  }

  async function startMic() {
    if (micActive) {
      stopMic();
      return;
    }
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      await openWs();
    }
    if (!audioCtx) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    if (audioCtx.state === "suspended") await audioCtx.resume();
    if (!workletLoaded) {
      await audioCtx.audioWorklet.addModule("/audio-worklet.js");
      workletLoaded = true;
    }
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
    const source = audioCtx.createMediaStreamSource(micStream);
    workletNode = new AudioWorkletNode(audioCtx, "pcm-capture-processor", {
      processorOptions: { targetSampleRate: INPUT_RATE },
    });
    workletNode.port.onmessage = (ev) => {
      if (liveReady && ws && ws.readyState === WebSocket.OPEN && ws.bufferedAmount < 32768) {
        ws.send(ev.data);
      }
    };
    source.connect(workletNode);
    micActive = true;
    micBtn.classList.add("recording");
    if (micBtnLabel) micBtnLabel.textContent = "Stop Live Mic";
  }

  function stopMic() {
    if (workletNode) {
      workletNode.disconnect();
      workletNode = null;
    }
    if (micStream) {
      micStream.getTracks().forEach((t) => t.stop());
      micStream = null;
    }
    micActive = false;
    micBtn.classList.remove("recording");
    if (micBtnLabel) micBtnLabel.textContent = "Start Live Mic";
  }

  async function sendTextTurn(text) {
    if (!text) return;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      await openWs();
    }
    appendTranscript("user", text);
    finalizeTranscript("user");
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "text_input", text }));
    }
  }

  // Event Listeners
  if (settingsToggleBtn && settingsDrawer) {
    settingsToggleBtn.onclick = () => settingsDrawer.classList.toggle("hidden");
  }
  if (connectBtn) connectBtn.onclick = () => openWs();
  if (disconnectBtn) {
    disconnectBtn.onclick = () => {
      userInitiatedDisconnect = true;
      if (ws) ws.close();
    };
  }
  if (signoutBtn) {
    signoutBtn.onclick = () => {
      try {
        localStorage.removeItem("shiftvoice_token");
        localStorage.removeItem("shiftvoice_operator");
      } catch (_) {}
      window.location.href = "/login.html";
    };
  }

  if (micBtn) micBtn.onclick = startMic;

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.onclick = () => {
      const chosen = btn.dataset.noise;
      if (chosen !== "off") serverNoiseBackend = chosen;
      noiseMode = chosen;
      updateNoiseSegmentedUI();
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "set_noise_filter", mode: noiseMode }));
      }
    };
  });

  if (phaseSelect) {
    phaseSelect.onchange = async () => setPhase(phaseSelect.value);
  }
  if (langSelect) {
    langSelect.onchange = async () => {
      const activePhase = phaseSelect ? phaseSelect.value : "QUERY";
      await setPhase(activePhase);
    };
  }

  if (briefingBtn) {
    briefingBtn.onclick = async () => {
      await setPhase("BRIEF");
      await sendTextTurn("Please give me the shift briefing for Line 3.");
    };
  }

  if (resetDbBtn) {
    resetDbBtn.onclick = async () => {
      openWoCount = 0;
      const woEl = $("kpi-wo-count");
      if (woEl) woEl.textContent = "0";
      const box = $("mutation-diffs-body");
      if (box) {
        box.className = "subcard-body empty-note";
        box.textContent = "No DB writes yet — ActionGuard Phase 1 read-back confirmation required before any SQLite mutation commits.";
      }
      await refreshFloorState();
    };
  }

  document.querySelectorAll(".sample-chip").forEach((chip) => {
    chip.onclick = () => sendTextTurn(chip.dataset.prompt);
  });

  if (textTurnForm) {
    textTurnForm.onsubmit = async (e) => {
      e.preventDefault();
      const text = textTurnInput.value.trim();
      if (!text) return;
      textTurnInput.value = "";
      await sendTextTurn(text);
    };
  }

  if (confirmYesBtn) {
    confirmYesBtn.onclick = async () => {
      if (!currentPendingId) return;
      const pendingId = currentPendingId;
      const res = await fetch("/api/confirm", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ pending_id: pendingId, user_confirmed: true, session_id: currentSessionId }),
      });
      const data = await res.json();
      addActionLog("confirm_action(UI)", { pending_id: pendingId, user_confirmed: true }, data);
      const draft = extractHandoverDraft(data);
      if (draft) updateHandoverFields(draft);
      if (confirmCard) confirmCard.classList.add("hidden");
      currentPendingId = null;
      openWoCount += 1;
      const woEl = $("kpi-wo-count");
      if (woEl) woEl.textContent = String(openWoCount);
      refreshMetrics();
      refreshFloorState();
    };
  }

  if (confirmNoBtn) {
    confirmNoBtn.onclick = async () => {
      if (!currentPendingId) return;
      const pendingId = currentPendingId;
      const res = await fetch("/api/confirm", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ pending_id: pendingId, user_confirmed: false, session_id: currentSessionId }),
      });
      const data = await res.json();
      addActionLog("confirm_action(UI)", { pending_id: pendingId, user_confirmed: false }, data);
      if (confirmCard) confirmCard.classList.add("hidden");
      currentPendingId = null;
      refreshMetrics();
      refreshFloorState();
    };
  }

  function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
  }

  // Hydrate operator preferences from /login.html if present
  try {
    const savedLang = localStorage.getItem("shiftvoice_lang");
    if (savedLang && langSelect) langSelect.value = savedLang;
    const savedRole = localStorage.getItem("shiftvoice_role");
    if (savedRole && phaseSelect) phaseSelect.value = savedRole;
  } catch (_) {}

  // Initial sync
  syncNoiseFromHealth();
  refreshFloorState();
  setInterval(refreshMetrics, 5000);
  setInterval(refreshFloorState, 8000);
})();