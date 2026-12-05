(() => {
  const els = {
    modelPill: document.getElementById("model-pill"),
    healthStrip: document.getElementById("health-strip"),
    latencyBadge: document.getElementById("latency-badge"),
    auditCount: document.getElementById("audit-count"),
    openCountBadge: document.getElementById("open-count-badge"),
    alertQueue: document.getElementById("alert-queue"),
    echoCard: document.getElementById("echo-card"),
    echoAmount: document.getElementById("echo-amount"),
    echoConf: document.getElementById("echo-conf"),
    investigationStrip: document.getElementById("investigation-strip"),
    transcriptFeed: document.getElementById("transcript-feed"),
    fallbackBar: document.getElementById("fallback-bar"),
    fallbackSummary: document.getElementById("fallback-summary"),
    btnConfirm: document.getElementById("btn-confirm"),
    btnChangeToggle: document.getElementById("btn-change-toggle"),
    changeDrawer: document.getElementById("change-drawer"),
    changeVerdict: document.getElementById("change-verdict"),
    changeAssignee: document.getElementById("change-assignee"),
    changeReason: document.getElementById("change-reason"),
    btnChangeApply: document.getElementById("btn-change-apply"),
    btnMic: document.getElementById("btn-mic"),
    micLabel: document.getElementById("mic-label"),
    voiceStatus: document.getElementById("voice-status"),
    textForm: document.getElementById("text-form"),
    textInput: document.getElementById("text-input"),
    timelineSubtitle: document.getElementById("timeline-subtitle"),
    timelineList: document.getElementById("timeline-list"),
    btnUndo: document.getElementById("btn-undo"),
    quickVerdicts: document.getElementById("quick-verdicts"),
    sophiaCount: document.getElementById("sophia-count"),
    sophiaList: document.getElementById("sophia-list"),
    manualCount: document.getElementById("manual-count"),
    manualList: document.getElementById("manual-list"),
    btnAudit: document.getElementById("btn-audit"),
    btnAuditClose: document.getElementById("btn-audit-close"),
    auditModal: document.getElementById("audit-modal"),
    auditList: document.getElementById("audit-list"),
    btnReset: document.getElementById("btn-reset"),
    langChips: document.getElementById("lang-chips"),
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

  function esc(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
  }

  function appendMessage(role, author, text) {
    const div = document.createElement("div");
    div.className = `msg ${role}`;
    div.innerHTML = `<div class="msg-author">${esc(author)}</div><div class="msg-body">${esc(text)}</div>`;
    els.transcriptFeed.appendChild(div);
    els.transcriptFeed.scrollTop = els.transcriptFeed.scrollHeight;
    return div;
  }

  function updateStreamingMessage(existingEl, role, author, text, finished) {
    if (!existingEl) {
      existingEl = appendMessage(role, author, text);
    } else {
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
    els.openCountBadge.textContent = `${next.open_count} open`;
    els.auditCount.textContent = String((next.audit_log || []).length);

    // Latency p50 / p95
    const lat = next.latency || {};
    const p50 = lat.p50_ms != null ? `${lat.p50_ms} ms` : "--";
    const p95 = lat.p95_ms != null ? `${lat.p95_ms} ms` : "--";
    els.latencyBadge.innerHTML = `p50: <strong>${esc(p50)}</strong> · p95: <strong>${esc(p95)}</strong>`;

    // Simulated system health toggles
    const health = next.system_health || {};
    els.healthStrip.innerHTML = Object.entries(health)
      .map(([name, isUp]) => {
        const label = name.replace("_", " ");
        return `<button class="sys-pill ${isUp ? "" : "down"}" data-sys="${esc(name)}" data-down="${isUp ? "true" : "false"}" type="button">
          <span class="dot"></span>${esc(label)}: ${isUp ? "UP" : "DOWN"}
        </button>`;
      })
      .join("");
    els.healthStrip.querySelectorAll(".sys-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        apiPost(`/api/systems/${btn.dataset.sys}/toggle`, { down: btn.dataset.down === "true" });
      });
    });

    // Alert queue
    const activeId = next.investigated?.alert?.alert_id || next.latest_plan?.alert_id;
    els.alertQueue.innerHTML = (next.alerts || [])
      .map((a) => {
        const isActive = a.alert_id === activeId;
        const isClosed = a.status !== "open";
        const rules = (a.rules_fired || []).map((r) => `<span class="rule-tag">${esc(r)}</span>`).join("");
        return `<button class="alert-card ${isActive ? "active" : ""} ${isClosed ? "closed-card" : ""}" data-alert="${esc(a.alert_id)}" type="button">
          <div class="alert-top">
            <span>${esc(a.alert_id)} · ${esc(a.card_id)}</span>
            <span class="alert-amt">INR ${Number(a.amount).toLocaleString("en-IN")}</span>
          </div>
          <div class="alert-meta">${esc(a.merchant_category)} · ${esc(a.country)} · status: <strong>${esc(a.status)}</strong></div>
          <div class="rule-tags">${rules}<span class="reply-tag">reply: ${esc(a.customer_reply)}</span></div>
        </button>`;
      })
      .join("");
    els.alertQueue.querySelectorAll(".alert-card").forEach((card) => {
      card.addEventListener("click", () => apiPost(`/api/investigate/${card.dataset.alert}`));
    });

    // Echo banner (noisy-floor safety)
    els.echoCard.textContent = next.echo_card_id || "Select or ask about an alert";
    els.echoAmount.textContent = next.echo_amount || "—";
    els.echoConf.textContent = next.latest_plan?.confirmation_id || "—";

    // Investigation strip & fallback verdict buttons
    const inv = next.investigated;
    if (inv && inv.alert) {
      els.investigationStrip.classList.remove("hidden");
      els.investigationStrip.innerHTML = `<strong>${esc(inv.alert.alert_id)}</strong> (${esc(inv.card_status)} card) · 24h: ${inv.history_24h_count} tx across ${esc((inv.history_24h_countries || []).join(", "))} · ${inv.other_open_alerts_count} other open alert(s) · Reply (evidence): <strong>${esc(inv.customer_reply)}</strong> · Suggested: <strong>${esc(inv.suggested_verdict)}</strong>`;
      els.quickVerdicts.classList.remove("hidden");
    } else {
      els.investigationStrip.classList.add("hidden");
      els.quickVerdicts.classList.add("hidden");
    }

    // Active plan / Workflow timeline
    const plan = next.latest_plan;
    if (plan) {
      els.timelineSubtitle.textContent = `${plan.confirmation_id} · ${plan.verdict} · ${plan.status}`;
      els.timelineList.innerHTML = (plan.steps || [])
        .map(
          (s) => `<div class="step-item">
            <div class="step-left">
              <strong>${esc(s.label)}</strong>
              <span class="step-sys">${esc(s.system)}${s.detail ? " · " + esc(s.detail) : ""}</span>
            </div>
            <div class="step-right">
              <span>${s.duration_ms ? `${s.duration_ms}ms` : ""}</span>
              <span class="status-pill status-${esc(s.status)}">${esc(s.status)}</span>
            </div>
          </div>`
        )
        .join("");
      const canConfirm = !plan.executed && (plan.status === "proposed" || plan.status === "updated");
      els.fallbackBar.classList.toggle("hidden", !canConfirm);
      if (canConfirm) {
        els.fallbackSummary.textContent = plan.read_back_text;
        els.changeVerdict.value = plan.verdict;
        els.changeAssignee.value = plan.assignee || "Sophia";
      } else {
        els.changeDrawer.classList.add("hidden");
      }
      els.btnUndo.disabled = !(plan.executed && !plan.undone);
    } else {
      els.timelineSubtitle.textContent = "No active plan yet";
      els.timelineList.innerHTML = `<div class="empty-state">Propose a verdict to inspect planned steps across the 5 simulated systems.</div>`;
      els.fallbackBar.classList.add("hidden");
      els.changeDrawer.classList.add("hidden");
      els.btnUndo.disabled = true;
    }

    // Sophia's Approvals
    const pending = next.pending_approvals || [];
    els.sophiaCount.textContent = `${pending.length} pending`;
    els.sophiaList.innerHTML = pending.length
      ? pending
          .map(
            (p) => `<div class="card-box">
              <div><strong>${esc(p.case_id)}</strong> · ${esc(p.card_id)} · INR ${Number(p.amount).toLocaleString("en-IN")}</div>
              <div class="alert-meta">${esc((p.reasons || []).join("; "))}</div>
              <div style="margin:4px 0;color:#cbd5e1;">${esc(p.summary)}</div>
              <div class="card-box-actions">
                <button class="btn btn-sm btn-confirm sophia-act" data-case="${esc(p.case_id)}" data-dec="approve" type="button">Sophia Approve</button>
                <button class="btn btn-sm btn-danger sophia-act" data-case="${esc(p.case_id)}" data-dec="reject" type="button">Reject</button>
              </div>
            </div>`
          )
          .join("")
      : `<div class="empty-state">No out-of-policy escalations pending Sophia.</div>`;

    els.sophiaList.querySelectorAll(".sophia-act").forEach((btn) => {
      btn.addEventListener("click", () => {
        apiPost(`/api/sophia/${btn.dataset.case}/decide`, { decision: btn.dataset.dec });
      });
    });

    // Manual Queue
    const manual = next.manual_queue || [];
    els.manualCount.textContent = `${manual.length} queued`;
    els.manualList.innerHTML = manual.length
      ? manual
          .map(
            (m) => `<div class="card-box">
              <div><strong>${esc(m.manual_id)}</strong> · ${esc(m.card_id)} · failed: <strong>${esc(m.failed_system)}</strong></div>
              <div class="alert-meta">Remaining: ${esc((m.remaining_steps || []).join(", "))}</div>
            </div>`
          )
          .join("")
      : `<div class="empty-state">All systems nominal; no steps queued manually.</div>`;

    // Audit Log Modal
    const entries = next.audit_log || [];
    els.auditList.innerHTML = entries.length
      ? entries
          .map(
            (e) => `<div class="audit-row">
              <div class="audit-meta">
                <span>${esc(e.entry_id)} · ${esc(e.when)} · ${esc(e.system)}.${esc(e.action)}</span>
                <span>who: ${esc(e.who)} | approver: ${esc(e.approver)} | ${esc(e.confirmation_id || "-")}</span>
              </div>
              <div><strong>${esc(e.card_id)}</strong> (${esc(e.alert_id)}) · why: ${esc(e.why)}</div>
              ${e.transcript_snippet ? `<div class="alert-meta">transcript: "${esc(e.transcript_snippet)}"</div>` : ""}
            </div>`
          )
          .join("")
      : `<div class="empty-state">No state changes logged yet.</div>`;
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
      els.voiceStatus.textContent = "Connecting...";

      ws.onopen = () => {
        els.voiceStatus.textContent = micActive ? "Listening" : "Connected";
        resolve(ws);
      };
      ws.onerror = (err) => {
        els.voiceStatus.textContent = "Socket error";
        reject(err);
      };
      ws.onclose = () => {
        els.voiceStatus.textContent = "Disconnected";
        if (micActive) stopMic();
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "state" && msg.state) {
          renderState(msg.state);
        } else if (msg.type === "audio" && msg.data) {
          els.voiceStatus.textContent = "Cipher speaking";
          playPcm24k(msg.data, msg.mime_type);
        } else if (msg.type === "input_transcript") {
          activeUserMsgEl = updateStreamingMessage(activeUserMsgEl, "user", "John (Voice)", msg.text, msg.finished);
        } else if (msg.type === "output_transcript") {
          activeAgentMsgEl = updateStreamingMessage(activeAgentMsgEl, "agent", "Cipher", msg.text, msg.finished);
        } else if (msg.type === "tool_event") {
          const detail = msg.detail ? ` (${msg.detail})` : "";
          appendMessage("tool", "Tool", `${msg.kind}: ${msg.name}${detail}`);
        } else if (msg.type === "interrupted") {
          clearPlaybackQueue();
          activeAgentMsgEl = null;
          els.voiceStatus.textContent = micActive ? "Listening (barge-in)" : "Interrupted";
        } else if (msg.type === "turn_complete") {
          activeAgentMsgEl = null;
          activeUserMsgEl = null;
          els.voiceStatus.textContent = micActive ? "Listening" : "Connected";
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
      // Echo gate: avoid feeding laptop speaker playback back into Gemini Live
      if (performance.now() < playbackEndPerf) return;
      const pcm = floatTo16BitPCM(e.inputBuffer.getChannelData(0), captureCtx.sampleRate, 16000);
      ws.send(JSON.stringify({ type: "audio", data: int16ToBase64(pcm), mime_type: "audio/pcm;rate=16000" }));
    };
    source.connect(processorNode);
    processorNode.connect(silentGain);
    silentGain.connect(captureCtx.destination);
    micActive = true;
    els.btnMic.classList.add("recording");
    els.micLabel.textContent = "Mute Mic";
    els.voiceStatus.textContent = "Listening";
  }

  function stopMic() {
    micActive = false;
    if (processorNode) { processorNode.disconnect(); processorNode = null; }
    if (captureCtx) { try { captureCtx.close(); } catch (_) {} captureCtx = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "audio_end" }));
    }
    els.btnMic.classList.remove("recording");
    els.micLabel.textContent = "Start Voice";
    els.voiceStatus.textContent = ws && ws.readyState === WebSocket.OPEN ? "Connected" : "Ready";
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
    appendMessage("user", `John (${selectedLang})`, text);
    try {
      await ensureSocket();
      ws.send(JSON.stringify({ type: "text", text }));
    } catch (err) {
      appendMessage("system", "Socket Error", err.message || String(err));
    }
  });

  els.langChips.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      els.langChips.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      selectedLang = chip.dataset.lang;
    });
  });

  els.quickVerdicts.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => {
      const alertId = state?.investigated?.alert?.alert_id;
      if (alertId) apiPost("/api/propose", { alert_id: alertId, verdict: btn.dataset.verdict, assignee: "Sophia" });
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
    const cid = state?.latest_plan?.confirmation_id;
    apiPost("/api/undo", { confirmation_id: cid, transcript_snippet: "Undo via console button" });
  });

  els.btnAudit.addEventListener("click", () => els.auditModal.classList.remove("hidden"));
  els.btnAuditClose.addEventListener("click", () => els.auditModal.classList.add("hidden"));
  els.btnReset.addEventListener("click", async () => {
    await apiPost("/api/reset");
    appendMessage("system", "Reset", "All 5 simulated systems, alerts, and latency telemetry were reset.");
  });

  refreshState();
  ensureSocket().catch(() => {});
})();

