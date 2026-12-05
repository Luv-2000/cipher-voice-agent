(() => {
  const els = {
    modelPill: document.getElementById("model-pill"),
    openCountPill: document.getElementById("open-count-pill"),
    latencyBadge: document.getElementById("latency-badge"),
    btnInspector: document.getElementById("btn-inspector"),
    inspectorBadge: document.getElementById("inspector-badge"),
    orbWrap: document.getElementById("orb-wrap"),
    btnMic: document.getElementById("btn-mic"),
    orbIcon: document.getElementById("orb-icon"),
    agentStateLabel: document.getElementById("agent-state-label"),
    langChips: document.getElementById("lang-chips"),
    contextCard: document.getElementById("context-card"),
    echoCard: document.getElementById("echo-card"),
    echoAmount: document.getElementById("echo-amount"),
    echoConf: document.getElementById("echo-conf"),
    contextMeta: document.getElementById("context-meta"),
    stepStrip: document.getElementById("step-strip"),
    btnConfirm: document.getElementById("btn-confirm"),
    btnChangeToggle: document.getElementById("btn-change-toggle"),
    btnUndo: document.getElementById("btn-undo"),
    changeDrawer: document.getElementById("change-drawer"),
    changeVerdict: document.getElementById("change-verdict"),
    changeAssignee: document.getElementById("change-assignee"),
    changeReason: document.getElementById("change-reason"),
    btnChangeApply: document.getElementById("btn-change-apply"),
    sophiaInline: document.getElementById("sophia-inline"),
    transcriptFeed: document.getElementById("transcript-feed"),
    textForm: document.getElementById("text-form"),
    textInput: document.getElementById("text-input"),
    inspectorBackdrop: document.getElementById("inspector-backdrop"),
    btnInspectorClose: document.getElementById("btn-inspector-close"),
    btnReset: document.getElementById("btn-reset"),
    drawerTabs: document.getElementById("drawer-tabs"),
    tabPendCount: document.getElementById("tab-pend-count"),
    tabAuditCount: document.getElementById("tab-audit-count"),
    paneQueue: document.getElementById("pane-queue"),
    paneApprovals: document.getElementById("pane-approvals"),
    paneAudit: document.getElementById("pane-audit"),
    paneSystems: document.getElementById("pane-systems"),
  };

  let state = null;
  let ws = null;
  let micActive = false;
  let micStream = null;
  let captureCtx = null;
  let processorNode = null;
  let playbackCtx = null;
  let nextPlayTime = 0;
  let playbackEndPerf = 0;
  let activeAgentMsgEl = null;
  let activeUserMsgEl = null;
  let selectedLang = "Hinglish";
  let greetedOnce = false;

  const esc = (s) => String(s ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");

  function setOrb(orbState, label) {
    els.orbWrap.dataset.state = orbState;
    els.agentStateLabel.textContent = label;
    els.orbIcon.textContent = micActive ? "⏸" : "🎙";
  }

  function appendMessage(role, author, text) {
    const div = document.createElement("div");
    div.className = `msg ${role}`;
    div.innerHTML = role === "tool"
      ? esc(text)
      : `<div class="msg-author">${esc(author)}</div><div class="msg-body">${esc(text)}</div>`;
    els.transcriptFeed.appendChild(div);
    els.transcriptFeed.scrollTop = els.transcriptFeed.scrollHeight;
    return div;
  }

  function updateStreamingMessage(existingEl, role, author, text, finished) {
    if (!existingEl) existingEl = appendMessage(role, author, text);
    else {
      const body = existingEl.querySelector(".msg-body");
      body.textContent = (body.textContent || "") + text;
      els.transcriptFeed.scrollTop = els.transcriptFeed.scrollHeight;
    }
    return finished ? null : existingEl;
  }

  async function apiPost(url, body = {}) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) {
      appendMessage("system", "Error", data.detail || res.statusText);
      return null;
    }
    if (data.state) renderState(data.state);
    return data;
  }

  async function refreshState() {
    const res = await fetch("/api/state");
    if (res.ok) renderState(await res.json());
  }

  function renderState(next) {
    state = next;
    els.modelPill.textContent = next.model || "gemini-3.8-live";
    els.openCountPill.textContent = `${next.open_count} open`;

    const lat = next.latency || {};
    const p50 = lat.p50_ms != null ? `${lat.p50_ms} ms` : "--";
    const p95 = lat.p95_ms != null ? `${lat.p95_ms} ms` : "--";
    els.latencyBadge.innerHTML = `p50: <strong>${esc(p50)}</strong> · p95: <strong>${esc(p95)}</strong>`;

    const pending = next.pending_approvals || [];
    const manual = next.manual_queue || [];
    const entries = next.audit_log || [];
    const alertBadgeCount = pending.length + manual.length;
    els.inspectorBadge.textContent = String(alertBadgeCount);
    els.inspectorBadge.classList.toggle("hidden", alertBadgeCount === 0);
    els.tabPendCount.textContent = String(alertBadgeCount);
    els.tabAuditCount.textContent = String(entries.length);

    // Ephemeral Active Context Card
    const inv = next.investigated;
    const plan = next.latest_plan;
    const hasContext = Boolean((inv && inv.alert) || plan);
    els.contextCard.classList.toggle("hidden", !hasContext);

    if (hasContext) {
      els.echoCard.textContent = next.echo_card_id || "—";
      els.echoAmount.textContent = next.echo_amount || "—";
      els.echoConf.textContent = plan?.confirmation_id || "";
      els.echoConf.classList.toggle("hidden", !plan?.confirmation_id);

      if (plan) {
        els.contextMeta.innerHTML = `<strong>${esc(plan.alert_id)}</strong> · verdict: <strong>${esc(plan.verdict)}</strong> · status: <strong>${esc(plan.status)}</strong>`;
        els.stepStrip.classList.remove("hidden");
        els.stepStrip.innerHTML = (plan.steps || [])
          .map((s) => `<span class="step-pill ${esc(s.status)}" title="${esc(s.system)}">${esc(s.step)}: ${esc(s.status)}</span>`)
          .join("");
      } else if (inv?.alert) {
        els.contextMeta.innerHTML = `<strong>${esc(inv.alert.alert_id)}</strong> (${esc(inv.card_status)} card) · ${inv.history_24h_count} tx in 24h · Reply: <strong>${esc(inv.customer_reply)}</strong> · Suggested: <strong>${esc(inv.suggested_verdict)}</strong>`;
        els.stepStrip.classList.add("hidden");
      }

      const canConfirm = Boolean(plan && !plan.executed && (plan.status === "proposed" || plan.status === "updated"));
      els.btnConfirm.classList.toggle("hidden", !canConfirm);
      els.btnChangeToggle.classList.toggle("hidden", !canConfirm);
      if (canConfirm) {
        els.changeVerdict.value = plan.verdict;
        els.changeAssignee.value = plan.assignee || "Sophia";
        setOrb("confirm", 'Awaiting "confirm" (or say a change)');
      } else {
        els.changeDrawer.classList.add("hidden");
        if (micActive) setOrb("listening", "Listening — speak naturally");
      }
      els.btnUndo.classList.toggle("hidden", !(plan && plan.executed && !plan.undone));

      const activePending = plan?.status === "pending_approval"
        ? pending.find((p) => p.confirmation_id === plan.confirmation_id)
        : null;
      els.sophiaInline.classList.toggle("hidden", !activePending);
      if (activePending) {
        els.sophiaInline.innerHTML = `<span>Waiting for <strong>Sophia</strong> (${esc(activePending.case_id)}): ${esc((activePending.reasons || []).join("; "))}</span>
          <span>
            <button class="btn-confirm sophia-act" data-case="${esc(activePending.case_id)}" data-dec="approve" type="button">Sophia Approve</button>
            <button class="btn-danger sophia-act" data-case="${esc(activePending.case_id)}" data-dec="reject" type="button">Reject</button>
          </span>`;
      }
    }

    // Inspector Drawer Tabs
    const activeId = inv?.alert?.alert_id || plan?.alert_id;
    els.paneQueue.innerHTML = (next.alerts || [])
      .map((a) => `<button class="drawer-card clickable" data-alert="${esc(a.alert_id)}" type="button" style="${a.alert_id === activeId ? "border-color:var(--accent);" : ""}">
        <div class="drawer-row">
          <span>${esc(a.alert_id)} · ${esc(a.card_id)}</span>
          <span>INR ${Number(a.amount).toLocaleString("en-IN")}</span>
        </div>
        <div class="drawer-meta">${esc(a.merchant_category)} · ${esc(a.country)} · ${(a.rules_fired || []).join(", ")} · reply: ${esc(a.customer_reply)} · <strong>${esc(a.status)}</strong></div>
      </button>`)
      .join("");
    els.paneQueue.querySelectorAll("[data-alert]").forEach((el) => {
      el.addEventListener("click", async () => {
        await apiPost(`/api/investigate/${el.dataset.alert}`);
        els.inspectorBackdrop.classList.add("hidden");
      });
    });

    const pendHtml = pending.map((p) => `<div class="drawer-card">
      <div class="drawer-row"><span>${esc(p.case_id)} · ${esc(p.card_id)}</span><span>INR ${Number(p.amount).toLocaleString("en-IN")}</span></div>
      <div class="drawer-meta">${esc(p.summary)}</div>
      <div style="display:flex;gap:6px;margin-top:8px;">
        <button class="btn-confirm sophia-act" data-case="${esc(p.case_id)}" data-dec="approve" type="button">Approve</button>
        <button class="btn-danger sophia-act" data-case="${esc(p.case_id)}" data-dec="reject" type="button">Reject</button>
      </div>
    </div>`).join("");
    const manHtml = manual.map((m) => `<div class="drawer-card">
      <div class="drawer-row"><span>${esc(m.manual_id)} · ${esc(m.card_id)}</span><span>Failed: ${esc(m.failed_system)}</span></div>
      <div class="drawer-meta">Remaining: ${esc((m.remaining_steps || []).join(", "))}</div>
    </div>`).join("");
    els.paneApprovals.innerHTML = (pendHtml + manHtml) || `<div class="drawer-meta">No pending approvals or manual queue items.</div>`;

    document.querySelectorAll(".sophia-act").forEach((btn) => {
      btn.addEventListener("click", () => apiPost(`/api/sophia/${btn.dataset.case}/decide`, { decision: btn.dataset.dec }));
    });

    els.paneAudit.innerHTML = entries.length
      ? entries.map((e) => `<div class="drawer-card">
          <div class="drawer-row"><span class="mono">${esc(e.entry_id)} · ${esc(e.system)}.${esc(e.action)}</span><span>${esc(e.who)} / ${esc(e.approver)}</span></div>
          <div class="drawer-meta">${esc(e.card_id)} (${esc(e.alert_id)}) · ${esc(e.why)}${e.transcript_snippet ? ` · "${esc(e.transcript_snippet)}"` : ""}</div>
        </div>`).join("")
      : `<div class="drawer-meta">No audit entries yet.</div>`;

    els.paneSystems.innerHTML = Object.entries(next.system_health || {})
      .map(([name, isUp]) => `<div class="drawer-card sys-toggle-row">
        <span><strong>${esc(name)}</strong> · ${isUp ? "UP" : "DOWN"}</span>
        <button class="btn-outline sys-toggle" data-sys="${esc(name)}" data-down="${isUp ? "true" : "false"}" type="button">${isUp ? "Simulate Outage" : "Restore"}</button>
      </div>`).join("");
    els.paneSystems.querySelectorAll(".sys-toggle").forEach((btn) => {
      btn.addEventListener("click", () => apiPost(`/api/systems/${btn.dataset.sys}/toggle`, { down: btn.dataset.down === "true" }));
    });
  }

  // --- Audio Helpers (16kHz PCM capture, 24kHz PCM playback with barge-in) ---
  function int16ToBase64(int16) {
    const bytes = new Uint8Array(int16.buffer);
    let bin = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    return btoa(bin);
  }

  function floatTo16BitPCM(float32, inputRate, targetRate = 16000) {
    const ratio = inputRate / targetRate;
    const outLen = Math.floor(float32.length / ratio);
    const out = new Int16Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const sample = Math.max(-1, Math.min(1, float32[Math.floor(i * ratio)] || 0));
      out[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
    }
    return out;
  }

  function clearPlaybackQueue() {
    if (playbackCtx) {
      try { playbackCtx.close(); } catch (_) {}
      playbackCtx = null;
    }
    nextPlayTime = 0;
    playbackEndPerf = 0;
  }

  function playPcm24k(base64Str, mimeType) {
    const match = /rate=(\d+)/.exec(mimeType || "");
    const sampleRate = match ? parseInt(match[1], 10) : 24000;
    if (!playbackCtx) {
      playbackCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate });
      nextPlayTime = playbackCtx.currentTime;
    }
    const raw = atob(base64Str);
    const buf = new ArrayBuffer(raw.length);
    const view = new Uint8Array(buf);
    for (let i = 0; i < raw.length; i++) view[i] = raw.charCodeAt(i);
    const int16 = new Int16Array(buf);
    const audioBuf = playbackCtx.createBuffer(1, int16.length, sampleRate);
    const ch = audioBuf.getChannelData(0);
    for (let i = 0; i < int16.length; i++) ch[i] = int16[i] / 32768;

    const src = playbackCtx.createBufferSource();
    src.buffer = audioBuf;
    src.connect(playbackCtx.destination);
    const startAt = Math.max(playbackCtx.currentTime, nextPlayTime);
    src.start(startAt);
    nextPlayTime = startAt + audioBuf.duration;
    const remainingSec = nextPlayTime - playbackCtx.currentTime;
    playbackEndPerf = performance.now() + remainingSec * 1000 + 250;
  }


  function ensureSocket() {
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      return Promise.resolve(ws);
    }
    return new Promise((resolve, reject) => {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      ws = new WebSocket(`${proto}//${location.host}/ws/voice`);
      setOrb("idle", "Connecting to Cipher...");

      ws.onopen = () => {
        setOrb(micActive ? "listening" : "idle", micActive ? "Listening — speak naturally" : "Tap the orb to talk with Cipher");
        resolve(ws);
      };
      ws.onerror = (err) => {
        setOrb("idle", "Connection error");
        reject(err);
      };
      ws.onclose = () => {
        if (micActive) stopMic();
        setOrb("idle", "Disconnected — tap orb to reconnect");
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "state" && msg.state) {
          renderState(msg.state);
        } else if (msg.type === "audio" && msg.data) {
          setOrb("speaking", "Cipher is speaking...");
          playPcm24k(msg.data, msg.mime_type);
        } else if (msg.type === "input_transcript") {
          activeUserMsgEl = updateStreamingMessage(activeUserMsgEl, "user", "John (Voice)", msg.text, msg.finished);
        } else if (msg.type === "output_transcript") {
          activeAgentMsgEl = updateStreamingMessage(activeAgentMsgEl, "agent", "Cipher", msg.text, msg.finished);
        } else if (msg.type === "tool_event") {
          const detail = msg.detail ? ` (${msg.detail})` : "";
          if (msg.kind === "response") appendMessage("tool", "Tool", `${msg.name}${detail}`);
        } else if (msg.type === "interrupted") {
          clearPlaybackQueue();
          activeAgentMsgEl = null;
          setOrb(micActive ? "listening" : "idle", micActive ? "Listening (barge-in)" : "Interrupted");
        } else if (msg.type === "turn_complete") {
          activeAgentMsgEl = null;
          activeUserMsgEl = null;
          const awaiting = state?.latest_plan && !state.latest_plan.executed && ["proposed", "updated"].includes(state.latest_plan.status);
          if (awaiting) setOrb("confirm", 'Awaiting "confirm" (or say a change)');
          else setOrb(micActive ? "listening" : "idle", micActive ? "Listening — speak naturally" : "Tap the orb to talk with Cipher");
        } else if (msg.type === "error") {
          appendMessage("system", "Live Voice", msg.message);
        }
      };
    });
  }

  async function startMic() {
    await ensureSocket();
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    captureCtx = new (window.AudioContext || window.webkitAudioContext)();
    const source = captureCtx.createMediaStreamSource(micStream);
    processorNode = captureCtx.createScriptProcessor(4096, 1, 1);
    const silentGain = captureCtx.createGain();
    silentGain.gain.value = 0;
    processorNode.onaudioprocess = (e) => {
      if (!micActive || !ws || ws.readyState !== WebSocket.OPEN) return;
      if (performance.now() < playbackEndPerf) return;
      const pcm = floatTo16BitPCM(e.inputBuffer.getChannelData(0), captureCtx.sampleRate, 16000);
      ws.send(JSON.stringify({ type: "audio", data: int16ToBase64(pcm), mime_type: "audio/pcm;rate=16000" }));
    };
    source.connect(processorNode);
    processorNode.connect(silentGain);
    silentGain.connect(captureCtx.destination);
    micActive = true;
    setOrb("listening", "Listening — speak naturally");

    if (!greetedOnce && !state?.investigated && !state?.latest_plan && ws?.readyState === WebSocket.OPEN) {
      greetedOnce = true;
      ws.send(JSON.stringify({
        type: "text",
        text: `Briefly greet John in ${selectedLang} and investigate the top open alert.`,
      }));
    }
  }

  function stopMic() {
    micActive = false;
    if (processorNode) { processorNode.disconnect(); processorNode = null; }
    if (captureCtx) { try { captureCtx.close(); } catch (_) {} captureCtx = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "audio_end" }));
    setOrb("idle", "Mic muted — tap orb to resume");
  }


  // --- Wire UI Controls ---
  els.btnMic.addEventListener("click", async () => {
    if (micActive) stopMic();
    else {
      try { await startMic(); } catch (err) { appendMessage("system", "Mic Error", err.message || String(err)); }
    }
  });

  els.textForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = els.textInput.value.trim();
    if (!text) return;
    els.textInput.value = "";
    greetedOnce = true;
    appendMessage("user", `John (${selectedLang})`, text);
    try {
      await ensureSocket();
      ws.send(JSON.stringify({ type: "text", text }));
    } catch (err) {
      appendMessage("system", "Socket Error", err.message || String(err));
    }
  });

  els.langChips.querySelectorAll(".lang-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      els.langChips.querySelectorAll(".lang-chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      selectedLang = chip.dataset.lang;
    });
  });

  els.btnConfirm.addEventListener("click", () => {
    const cid = state?.latest_plan?.confirmation_id;
    if (cid) apiPost("/api/confirm", { confirmation_id: cid, transcript_snippet: "Confirmed via console button" });
  });

  els.btnChangeToggle.addEventListener("click", () => els.changeDrawer.classList.toggle("hidden"));
  els.btnChangeApply.addEventListener("click", () => {
    const cid = state?.latest_plan?.confirmation_id;
    if (!cid) return;
    apiPost("/api/change", {
      confirmation_id: cid,
      verdict: els.changeVerdict.value,
      assignee: els.changeAssignee.value.trim() || "Sophia",
      reason: els.changeReason.value.trim(),
    });
    els.changeDrawer.classList.add("hidden");
  });

  els.btnUndo.addEventListener("click", () => {
    apiPost("/api/undo", { confirmation_id: state?.latest_plan?.confirmation_id, transcript_snippet: "Undo via console button" });
  });

  els.btnInspector.addEventListener("click", () => els.inspectorBackdrop.classList.remove("hidden"));
  els.btnInspectorClose.addEventListener("click", () => els.inspectorBackdrop.classList.add("hidden"));
  els.drawerTabs.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      els.drawerTabs.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      ["queue", "approvals", "audit", "systems"].forEach((name) => {
        document.getElementById(`pane-${name}`).classList.toggle("hidden", name !== tab.dataset.tab);
      });
    });
  });

  els.btnReset.addEventListener("click", async () => {
    greetedOnce = false;
    await apiPost("/api/reset");
    appendMessage("system", "Reset", "Simulated systems, alerts, and latency telemetry reset.");
  });

  refreshState();
  ensureSocket().catch(() => {});
})();

