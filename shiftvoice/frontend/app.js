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
  const noiseModes = ["off", "rnnoise", "deepfilter"];

  // Audio playback queue & instant flush tracking
  let nextPlayTime = 0;
  let activeSources = [];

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
  let currentPendingId = null;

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
    const flushMs = (performance.now() - startFlush).toFixed(2);
    console.debug(`Audio playback flushed in ${flushMs} ms`);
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

  function addActionLog(tool, args, result) {
    const logEl = $("action-log");
    const box = document.createElement("div");
    box.className = "item-box";
    box.innerHTML = `<strong>${tool}</strong><br/><code>${JSON.stringify(args)}</code><br/><span>${JSON.stringify(result).slice(0, 180)}</span>`;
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
      box.innerHTML = `<button class="citation-link" type="button">${p.source}#${p.section}</button> (score: ${p.score?.toFixed(2) ?? "?"})<div>${p.text}</div>`;
      el.appendChild(box);
    }
  }

  function renderBriefing(items) {
    const el = $("briefing-list");
    el.innerHTML = "";
    if (!items || items.length === 0) {
      el.innerHTML = '<div class="item-box">No open briefing items.</div>';
      return;
    }
    for (const item of items) {
      const box = document.createElement("div");
      box.className = `item-box ${item.severity === "critical" || item.severity === "high" ? "critical" : ""}`;
      box.textContent = `[${(item.severity || "info").toUpperCase()}] ${item.equipment_id}: ${item.summary} (${item.source || "handover"})`;
      el.appendChild(box);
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
      const res = await fetch("/api/metrics");
      if (res.ok) {
        updateMetricsUI(await res.json());
      }
    } catch (_) {}
  }

  function handleServerJson(msg) {
    switch (msg.type) {
      case "session_ready":
      case "live_connected":
        connStatus.textContent = "Connected";
        connStatus.className = "pill connected";
        micBtn.disabled = false;
        if (msg.type === "live_connected" && ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "set_noise_filter", mode: noiseMode }));
        }
        break;
      case "interrupted":
        flushAudioPlayback();
        finalizeTranscript("agent");
        refreshMetrics();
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
        $("m-last").textContent = `${msg.latency_ms} ms`;
        refreshMetrics();
        break;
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
        } else if (msg.tool === "confirm_action") {
          confirmCard.style.display = "none";
          currentPendingId = null;
        }
        if (msg.result && msg.result.handover_draft) {
          const d = msg.result.handover_draft;
          $("h-equipment").textContent = d.equipment_id || "—";
          $("h-issue").textContent = d.issue || "—";
          $("h-action").textContent = d.action_taken || "—";
          $("h-risk").textContent = d.open_risk || "—";
          $("h-due").textContent = d.follow_up_due || "—";
          $("h-owner").textContent = d.owner || "—";
        }
        refreshMetrics();
        break;
      case "error":
        appendTranscript("agent", `[Error] ${msg.message}`);
        break;
    }
  }

  function connectWs() {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.close();
      return;
    }
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const lang = langSelect.value;
    ws = new WebSocket(`${proto}://${location.host}/ws/voice?lang=${encodeURIComponent(lang)}&ptt=${pttMode}`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      connectBtn.textContent = "Disconnect";
      connStatus.textContent = "Connecting Live...";
    };
    ws.onclose = () => {
      connectBtn.textContent = "Connect";
      connStatus.textContent = "Disconnected";
      connStatus.className = "pill disconnected";
      micBtn.disabled = true;
      stopMic();
    };
    ws.onmessage = (ev) => {
      if (typeof ev.data === "string") {
        handleServerJson(JSON.parse(ev.data));
      } else {
        playPcm24k(ev.data);
      }
    };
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
    await audioCtx.audioWorklet.addModule("/audio-worklet.js");
    micStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    const source = audioCtx.createMediaStreamSource(micStream);
    workletNode = new AudioWorkletNode(audioCtx, "pcm-capture-processor", {
      processorOptions: { targetSampleRate: INPUT_RATE },
    });
    workletNode.port.onmessage = (ev) => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        if (!pttMode || pttBtn.classList.contains("ptt-active")) {
          ws.send(ev.data);
        }
      }
    };
    source.connect(workletNode);
    micActive = true;
    micBtn.textContent = "Stop Mic";
    micBtn.className = "danger";
  }

  function stopMic() {
    if (workletNode) { workletNode.disconnect(); workletNode = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    micActive = false;
    micBtn.textContent = "Start Mic";
    micBtn.className = "primary";
  }

  connectBtn.onclick = connectWs;
  micBtn.onclick = startMic;

  micModeBtn.onclick = () => {
    pttMode = !pttMode;
    micModeBtn.textContent = pttMode ? "Mic: Push-to-Talk" : "Mic: Open";
    pttBtn.style.display = pttMode ? "inline-block" : "none";
    if (ws && ws.readyState === WebSocket.OPEN) {
      // Reconnect so Live session updates automatic_activity_detection.disabled
      ws.close();
      setTimeout(connectWs, 150);
    }
  };

  pttBtn.onpointerdown = () => {
    pttBtn.classList.add("ptt-active");
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ptt_start" }));
  };
  pttBtn.onpointerup = () => {
    pttBtn.classList.remove("ptt-active");
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ptt_end" }));
  };

  noiseBtn.onclick = () => {
    const idx = (noiseModes.indexOf(noiseMode) + 1) % noiseModes.length;
    noiseMode = noiseModes[idx];
    noiseBtn.textContent = `Noise Filter: ${noiseMode.toUpperCase()}`;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "set_noise_filter", mode: noiseMode }));
    }
  };

  phaseSelect.onchange = async () => {
    const phase = phaseSelect.value;
    await fetch("/api/phase", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phase }),
    });
    phasePill.textContent = phase;
  };

  briefingBtn.onclick = () => {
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
    const res = await fetch("/api/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pending_id: currentPendingId, user_confirmed: true }),
    });
    const data = await res.json();
    addActionLog("confirm_action(UI)", { pending_id: currentPendingId, user_confirmed: true }, data);
    confirmCard.style.display = "none";
    currentPendingId = null;
    refreshMetrics();
  };

  confirmNoBtn.onclick = async () => {
    if (!currentPendingId) return;
    const res = await fetch("/api/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pending_id: currentPendingId, user_confirmed: false }),
    });
    const data = await res.json();
    addActionLog("confirm_action(UI)", { pending_id: currentPendingId, user_confirmed: false }, data);
    confirmCard.style.display = "none";
    currentPendingId = null;
    refreshMetrics();
  };

  setInterval(refreshMetrics, 5000);
})();
