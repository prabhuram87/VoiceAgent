(() => {
  const INPUT_RATE = 16000;
  const OUTPUT_RATE = 24000;

  let ws = null;
  let audioCtx = null;
  let micStream = null;
  let workletNode = null;
  let analyserNode = null;
  let waveAnimId = null;
  let micActive = false;
  let noiseMode = "off";
  let serverNoiseBackend = "spectral-gate";
  let currentSessionId = null;
  let userInitiatedDisconnect = false;
  let authRequired = false;
  let wsConnecting = false;
  let liveReady = false;
  let workletLoaded = false;

  let nextPlayTime = 0;
  let activeSources = [];
  let currentPendingId = null;
  let sessionStartMs = null;
  let sessionTimerId = null;
  let openWoCount = 0;

  const $ = (id) => document.getElementById(id);
  const connPill = $("conn-pill");
  const connLabel = $("conn-label");
  const phaseSelect = $("phase-select");
  const langSelect = $("lang-select");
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
  const authTokenInput = $("auth-token-input");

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
      const timerEl = $("session-timer");
      if (timerEl) timerEl.textContent = `${Math.floor(sec / 60)}m ${String(sec % 60).padStart(2, "0")}s`;
    }, 1000);
  }

  function stopSessionTimer() {
    if (sessionTimerId) {
      clearInterval(sessionTimerId);
      sessionTimerId = null;
    }
  }

  // Cyan Equalizer Bars Waveform (matches YantraVani active state)
  function drawIdleDots() {
    const canvas = $("waveform-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#334155";
    const cy = canvas.height / 2;
    for (let x = 10; x < canvas.width - 8; x += 7) {
      ctx.fillRect(x, cy - 1, 3, 2);
    }
  }

  function startWaveformLoop() {
    const canvas = $("waveform-canvas");
    if (!canvas || !analyserNode) return;
    const ctx = canvas.getContext("2d");
    const data = new Uint8Array(analyserNode.frequencyBinCount);

    const render = () => {
      if (!micActive) {
        drawIdleDots();
        return;
      }
      analyserNode.getByteFrequencyData(data);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      const cy = canvas.height / 2;
      const barCount = 28;
      const step = Math.max(1, Math.floor(data.length / barCount));

      for (let i = 0; i < barCount; i++) {
        const amp = data[i * step] / 255;
        const barH = Math.max(2, amp * (canvas.height - 6));
        ctx.fillStyle = amp > 0.12 ? "#22d3ee" : "#334155";
        const x = 8 + i * 7;
        ctx.fillRect(x, cy - barH / 2, 3, barH);
      }
      waveAnimId = requestAnimationFrame(render);
    };
    waveAnimId = requestAnimationFrame(render);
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
    if (last && last.dataset.speaker === speaker) last.dataset.final = "true";
  }

  function flushAudioPlayback() {
    for (const src of activeSources) {
      try { src.stop(); src.disconnect(); } catch (_) {}
    }
    activeSources = [];
    if (audioCtx) nextPlayTime = audioCtx.currentTime;
  }

  function playPcm24k(arrayBuffer) {
    if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume();
    const int16 = new Int16Array(arrayBuffer);
    const float32 = new Float32Array(int16.length);
    for (let i = 0; i < int16.length; i++) float32[i] = int16[i] / 32768.0;
    const audioBuffer = audioCtx.createBuffer(1, float32.length, OUTPUT_RATE);
    audioBuffer.copyToChannel(float32, 0);
    const src = audioCtx.createBufferSource();
    src.buffer = audioBuffer;
    src.connect(audioCtx.destination);
    const now = audioCtx.currentTime;
    if (nextPlayTime < now) nextPlayTime = now + 0.02;
    src.start(nextPlayTime);
    nextPlayTime += audioBuffer.duration;
    activeSources.push(src);
    src.onended = () => { activeSources = activeSources.filter((s) => s !== src); };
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
    entry.innerHTML = `<strong>${escapeHtml(tool)}</strong> · <code>${escapeHtml(JSON.stringify(args))}</code><br/><span>${escapeHtml(JSON.stringify(result).slice(0, 150))}</span>`;
    box.prepend(entry);
  }

  function appendWorkOrderRow(woId, eqId, priority, cmmsId, latencyMs = 12) {
    const list = $("work-orders-list");
    if (!list) return;
    const row = document.createElement("div");
    row.className = "wo-row";
    row.innerHTML = `
      <div>
        <span class="mono bold">${escapeHtml(woId)}</span>
        <span class="wo-meta">${escapeHtml(eqId)} · ${escapeHtml(priority || "HIGH")}</span>
      </div>
      <div class="wo-right">
        <span class="cmms-id">${escapeHtml(cmmsId || "CMMS-WO-NEW")}</span>
        <span class="badge badge-synced">SYNCED · ${latencyMs}ms</span>
      </div>
    `;
    list.prepend(row);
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
    el.innerHTML = passages
      .map(
        (p) =>
          `<div class="source-entry"><strong>${escapeHtml(p.source)}#${escapeHtml(p.section)}</strong> (${p.score?.toFixed(2) ?? "?"}): ${escapeHtml(p.text)}</div>`
      )
      .join("");
  }

  function renderBriefing(items) {
    const el = $("briefing-list");
    if (!el || !items || !items.length) return;
    el.className = "subcard-body";
    el.innerHTML = items
      .map(
        (i) =>
          `<div class="diff-entry" style="border-left-color:#f59e0b"><strong>[${escapeHtml(String(i.severity || "INFO").toUpperCase())}] ${escapeHtml(i.equipment_id)}</strong>: ${escapeHtml(i.summary)}</div>`
      )
      .join("");
  }

  async function refreshFloorState() {
    try {
      const res = await fetch("/api/floor-state", { headers: authHeaders() });
      if (!res.ok) return;
      const data = await res.json();

      if (data.committed_mutations != null) {
        $("wal-commit-count").textContent = `${data.committed_mutations} committed`;
        $("diff-badge").textContent = `${data.committed_mutations} committed`;
      }

      const grid = $("equipment-grid");
      if (grid && Array.isArray(data.equipment) && data.equipment.length > 0) {
        grid.innerHTML = data.equipment
          .slice(0, 4)
          .map((eq) => {
            const st = String(eq.status || "running").toLowerCase();
            const isAlert = st === "high" || st === "critical";
            const badgeClass =
              st === "critical" ? "badge-critical" : st === "high" ? "badge-high" : st === "low" ? "badge-low" : "badge-running";
            const rate = eq.downtime_cost_inr ? `₹${Number(eq.downtime_cost_inr).toLocaleString("en-IN")}/hr` : isAlert ? "₹18,000/hr" : "₹12,000/hr";
            return `
              <div class="eq-card ${isAlert ? "alert-border" : ""}" data-eq="${escapeHtml(eq.id)}">
                <div class="eq-top">
                  <span class="eq-id">${escapeHtml(eq.id)}</span>
                  <span class="badge ${badgeClass}">${escapeHtml(eq.status)}</span>
                </div>
                <div class="eq-name" title="${escapeHtml(eq.name)}">${escapeHtml(eq.name)}</div>
                <div class="eq-bottom">
                  <span class="eq-zone">${escapeHtml(eq.area)}</span>
                  <span class="eq-rate ${isAlert ? "danger" : ""}">${rate}</span>
                </div>
              </div>
            `;
          })
          .join("");
      }

      const stockEl = $("stock-list");
      if (stockEl && Array.isArray(data.stock) && data.stock.length > 0) {
        $("stock-count-tag").textContent = `${data.stock.length} SKUs`;
        stockEl.innerHTML = data.stock
          .slice(0, 4)
          .map((item) => {
            const qty = Number(item.qty ?? 0);
            const price = item.unit_cost_inr ? `₹${Number(item.unit_cost_inr).toLocaleString("en-IN")}` : "";
            return `
              <div class="stock-row">
                <span><span class="mono bold">${escapeHtml(item.part_id)}</span> <span class="muted-tag">Bin ${escapeHtml(item.bin)}</span></span>
                <span class="stock-qty ${qty <= 0 ? "zero" : "ok"}">Avail: ${qty} <span class="muted-tag">${price}</span></span>
              </div>
            `;
          })
          .join("");
      }
    } catch (_) {}
  }

  async function refreshMetrics() {
    try {
      const qs = currentSessionId ? `?session_id=${encodeURIComponent(currentSessionId)}` : "";
      const res = await fetch(`/api/metrics${qs}`, { headers: authHeaders() });
      if (!res.ok) return;
      const m = await res.json();
      if (m.last_latency_ms != null && firstAudioEl) firstAudioEl.textContent = `${Math.round(m.last_latency_ms)} ms`;
      if (m.noise_overhead_ms != null && toolRtEl) toolRtEl.textContent = `${Math.round(m.noise_overhead_ms)} ms`;
    } catch (_) {}
  }

  function handleServerJson(msg) {
    switch (msg.type) {
      case "session_ready":
        if (msg.session_id) currentSessionId = msg.session_id;
        setConnectionState("standby", "CONNECTING LIVE...");
        break;

      case "live_connected":
        if (msg.session_id) currentSessionId = msg.session_id;
        liveReady = true;
        setConnectionState("connected", "LIVE AUDIO");
        startSessionTimer();
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "set_noise_filter", mode: noiseMode }));
        }
        break;

      case "interrupted":
        flushAudioPlayback();
        finalizeTranscript("agent");
        break;

      case "transcript":
        appendTranscript(msg.speaker, msg.text);
        if (msg.finished) finalizeTranscript(msg.speaker);
        break;

      case "turn_complete":
        finalizeTranscript("user");
        finalizeTranscript("agent");
        refreshMetrics();
        break;

      case "latency":
        if (firstAudioEl) firstAudioEl.textContent = `${Math.round(msg.latency_ms)} ms`;
        break;

      case "phase_changed":
        if (phaseSelect) phaseSelect.value = msg.phase;
        break;

      case "tool_event":
        addActionLog(msg.tool, msg.args, msg.result);
        if (msg.tool === "lookup_equipment" && msg.result?.equipment_id) {
          $("live-eq-pill").textContent = `Active: ${msg.result.equipment_id}`;
          document.querySelectorAll(".eq-card").forEach((c) => c.classList.remove("highlighted"));
          document.querySelector(`.eq-card[data-eq="${msg.result.equipment_id}"]`)?.classList.add("highlighted");
        } else if (msg.tool === "search_knowledge" && msg.result) {
          renderSources(msg.result.passages || []);
        } else if (msg.tool === "get_briefing" && msg.result) {
          renderBriefing(msg.result.items || []);
        } else if (msg.tool === "propose_action" && msg.result?.pending_id) {
          currentPendingId = msg.result.pending_id;
          confirmText.textContent = msg.result.readback;
          confirmCard.classList.remove("hidden");
        } else if (msg.tool === "confirm_action") {
          confirmCard.classList.add("hidden");
          currentPendingId = null;
          openWoCount += 1;
          $("kpi-wo-count").textContent = String(openWoCount);
          const r = msg.result?.result || msg.result || {};
          if (r.work_order_id || r.cmms_sync) {
            appendWorkOrderRow(
              r.work_order_id || `WO-${1041 + openWoCount}`,
              r.equipment_id || "MTR-L3-014",
              r.priority || "HIGH",
              r.cmms_sync?.external_id || `CMMS-WO-${1000 + openWoCount}`
            );
          }
          refreshFloorState();
        }
        refreshMetrics();
        break;

      case "error":
        appendTranscript("agent", `[Live Session Notice] ${msg.message || "Check GOOGLE_API_KEY / Vertex AI credentials in .env"}`);
        finalizeTranscript("agent");
        break;
    }
  }

  // Promise-based openWs that waits for WebSocket open before starting mic capture
  async function openWs() {
    if (ws && ws.readyState === WebSocket.OPEN) return true;
    if (wsConnecting) return false;

    userInitiatedDisconnect = false;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const lang = langSelect ? langSelect.value : "en";
    const tok = getAuthToken();
    let ticketParam = "";

    if (authRequired || tok) {
      wsConnecting = true;
      try {
        const res = await fetch("/api/ws-ticket", { method: "POST", headers: authHeaders() });
        if (!res.ok) {
          setConnectionState("standby", "UNAUTHORIZED");
          $("settings-drawer")?.classList.remove("hidden");
          return false;
        }
        const ticketData = await res.json();
        ticketParam = `&ticket=${encodeURIComponent(ticketData.ticket)}`;
      } catch (_) {
        setConnectionState("standby", "AUTH ERROR");
        return false;
      } finally {
        wsConnecting = false;
      }
    }

    return new Promise((resolve) => {
      ws = new WebSocket(`${proto}://${location.host}/ws/voice?lang=${encodeURIComponent(lang)}&ptt=false${ticketParam}`);
      ws.binaryType = "arraybuffer";

      ws.onopen = () => {
        setConnectionState("connected", "LIVE AUDIO");
        resolve(true);
      };

      ws.onclose = () => {
        liveReady = false;
        currentSessionId = null;
        setConnectionState("standby", "STANDBY");
        stopSessionTimer();
        // Keep mic waveform alive if user clicked mic, only stop if user clicked Disconnect
        if (userInitiatedDisconnect) stopMic();
        resolve(false);
      };

      ws.onerror = () => resolve(false);

      ws.onmessage = (ev) => {
        if (typeof ev.data === "string") {
          handleServerJson(JSON.parse(ev.data));
        } else {
          playPcm24k(ev.data);
        }
      };
    });
  }

  async function startMic() {
    if (micActive) {
      stopMic();
      return;
    }

    try {
      // 1. Capture microphone + start live cyan waveform immediately
      if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      if (audioCtx.state === "suspended") await audioCtx.resume();

      micStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
      });

      const source = audioCtx.createMediaStreamSource(micStream);
      analyserNode = audioCtx.createAnalyser();
      analyserNode.fftSize = 128;
      source.connect(analyserNode);

      micActive = true;
      micBtn.classList.add("recording");
      micBtnLabel.textContent = "Stop Mic";
      startWaveformLoop();

      // 2. Connect WebSocket + attach audio worklet for 16kHz PCM streaming
      await openWs();
      if (!workletLoaded) {
        await audioCtx.audioWorklet.addModule("/audio-worklet.js");
        workletLoaded = true;
      }
      workletNode = new AudioWorkletNode(audioCtx, "pcm-capture-processor", {
        processorOptions: { targetSampleRate: INPUT_RATE },
      });
      workletNode.port.onmessage = (ev) => {
        if (ws && ws.readyState === WebSocket.OPEN && ws.bufferedAmount < 32768) {
          ws.send(ev.data);
        }
      };
      source.connect(workletNode);
    } catch (err) {
      stopMic();
      appendTranscript("agent", `[Mic Error] ${err.message || "Allow microphone access in Chrome"}`);
      finalizeTranscript("agent");
    }
  }

  function stopMic() {
    micActive = false;
    if (waveAnimId) cancelAnimationFrame(waveAnimId);
    if (workletNode) { workletNode.disconnect(); workletNode = null; }
    if (analyserNode) { analyserNode.disconnect(); analyserNode = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    micBtn.classList.remove("recording");
    micBtnLabel.textContent = "Start Live Mic";
    drawIdleDots();
  }

  async function sendTextTurn(text) {
    if (!text) return;
    await openWs();
    appendTranscript("user", text);
    finalizeTranscript("user");
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "text_input", text }));
    }
  }

  // UI Bindings
  $("settings-toggle-btn").onclick = () => $("settings-drawer").classList.toggle("hidden");
  $("connect-btn").onclick = () => openWs();
  $("disconnect-btn").onclick = () => {
    userInitiatedDisconnect = true;
    if (ws) ws.close();
  };
  $("signout-btn").onclick = () => {
    try { localStorage.removeItem("shiftvoice_token"); } catch (_) {}
    window.location.href = "/login.html";
  };

  micBtn.onclick = startMic;

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      noiseMode = btn.dataset.noise === "off" ? "off" : serverNoiseBackend;
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "set_noise_filter", mode: noiseMode, target_db: Number(btn.dataset.db) }));
      }
    };
  });

  phaseSelect.onchange = async () => {
    await fetch("/api/phase", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ phase: phaseSelect.value, session_id: currentSessionId, listener_lang: langSelect.value }),
    });
  };

  $("briefing-btn").onclick = async () => {
    phaseSelect.value = "BRIEF";
    await sendTextTurn("Please give me the shift briefing for Line 3.");
  };

  $("reset-db-btn").onclick = async () => {
    openWoCount = 0;
    $("kpi-wo-count").textContent = "0";
    const box = $("mutation-diffs-body");
    box.className = "subcard-body empty-note";
    box.textContent = "No DB writes yet — Phase 1 read-back confirmation required before any SQLite mutation commits.";
    await refreshFloorState();
  };

  document.querySelectorAll(".sample-chip").forEach((chip) => {
    chip.onclick = () => sendTextTurn(chip.dataset.prompt);
  });

  textTurnForm.onsubmit = async (e) => {
    e.preventDefault();
    const text = textTurnInput.value.trim();
    if (!text) return;
    textTurnInput.value = "";
    await sendTextTurn(text);
  };

  $("confirm-yes-btn").onclick = async () => {
    if (!currentPendingId) return;
    const pendingId = currentPendingId;
    const res = await fetch("/api/confirm", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ pending_id: pendingId, user_confirmed: true, session_id: currentSessionId }),
    });
    const data = await res.json();
    addActionLog("confirm_action(UI)", { pending_id: pendingId, user_confirmed: true }, data);
    confirmCard.classList.add("hidden");
    currentPendingId = null;
    openWoCount += 1;
    $("kpi-wo-count").textContent = String(openWoCount);
    await refreshFloorState();
  };

  $("confirm-no-btn").onclick = async () => {
    if (!currentPendingId) return;
    const pendingId = currentPendingId;
    await fetch("/api/confirm", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ pending_id: pendingId, user_confirmed: false, session_id: currentSessionId }),
    });
    confirmCard.classList.add("hidden");
    currentPendingId = null;
  };

  function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
  }

  drawIdleDots();
  refreshFloorState();
  setInterval(refreshMetrics, 5000);
  setInterval(refreshFloorState, 8000);
})();