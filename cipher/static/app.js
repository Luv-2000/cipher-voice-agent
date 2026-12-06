(() => {
  const els = {
    modelPill: document.getElementById("model-pill"),
    openCountPill: document.getElementById("open-count-pill"),
    latencyBadge: document.getElementById("latency-badge"),
    btnInspector: document.getElementById("btn-inspector"),
    inspectorBadge: document.getElementById("inspector-badge"),
    alertQueueList: document.getElementById("alert-queue-list"),
    originWarning: document.getElementById("origin-warning"),
    orbWrap: document.getElementById("orb-wrap"),
    btnMic: document.getElementById("btn-mic"),
    orbIcon: document.getElementById("orb-icon"),
    agentStateLabel: document.getElementById("agent-state-label"),
    readbackCard: document.getElementById("readback-card"),
    rbCardId: document.getElementById("rb-card-id"),
    rbAmount: document.getElementById("rb-amount"),
    rbVerdict: document.getElementById("rb-verdict"),
    rbAssignee: document.getElementById("rb-assignee"),
    rbSteps: document.getElementById("rb-steps"),
    rbSophiaWarn: document.getElementById("rb-sophia-warn"),
    stepStrip: document.getElementById("step-strip"),
    btnConfirm: document.getElementById("btn-confirm"),
    btnTimelineUndo: document.getElementById("btn-timeline-undo"),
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
    paneApprovals: document.getElementById("pane-approvals"),
    paneAudit: document.getElementById("pane-audit"),
    paneSystems: document.getElementById("pane-systems"),
  };

  let state = null;
  let ws = null;
  let wsPromise = null;
  let pingTimer = null;
  let reconnectTimer = null;
  let reconnectAttempts = 0;
  const MAX_RECONNECT_ATTEMPTS = 3;
  let micActive = false;
  let micStream = null;
  let captureCtx = null;
  let processorNode = null;
  let playbackCtx = null;
  let nextPlayTime = 0;
  let playbackEndPerf = 0;
  let activeAgentMsgEl = null;
  let activeUserMsgEl = null;
  let selectedAlertId = null;
  let prevOpenIds = [];
  let lastBackendActiveId = null;
  let lastUndoneCid = null;
  let lastTranscriptContextKey = null;
  const isDebugMode = new URLSearchParams(window.location.search).get("debug") === "1";

  const MIC_SVG = `<svg viewBox="0 0 24 24" width="38" height="38" fill="currentColor"><path d="M12 14a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v5a3 3 0 0 0 3 3zm5-3a1 1 0 1 1 2 0 7 7 0 0 1-6 6.93V20h3a1 1 0 1 1 0 2H8a1 1 0 1 1 0-2h3v-2.07A7 7 0 0 1 5 11a1 1 0 1 1 2 0 5 5 0 0 0 10 0z"/></svg>`;
  const MUTE_SVG = `<svg viewBox="0 0 24 24" width="36" height="36" fill="currentColor"><path d="M7 6h3v12H7V6zm7 0h3v12h-3V6z"/></svg>`;

  const esc = (s) => String(s ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  const fmtInr = (amt) => `₹${Number(amt || 0).toLocaleString("en-IN")}`;

  function setOrb(orbState, label) {
    els.orbWrap.dataset.state = orbState;
    els.agentStateLabel.textContent = label;
    els.orbIcon.innerHTML = micActive ? MUTE_SVG : MIC_SVG;
  }

  function checkMediaSupport() {
    const supported = Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
    if (!supported) {
      const port = location.port ? `:${location.port}` : ":8000";
      els.originWarning.innerHTML = `Microphone requires a secure context (<code>localhost</code> or HTTPS). Open <a href="http://localhost${esc(port)}" style="color:#991b1b;font-weight:700;">http://localhost${esc(port)}</a> instead of <code>${esc(location.origin)}</code>, or use text input below.`;
      els.originWarning.classList.remove("hidden");
    } else {
      els.originWarning.classList.add("hidden");
    }
    return supported;
  }

  function appendMessage(role, author, text) {
    const div = document.createElement("div");
    div.className = `msg ${role}`;
    div.innerHTML = (role === "system")
      ? esc(text)
      : `<span class="msg-speaker">${esc(author)}:</span><span class="msg-body">${esc(text)}</span>`;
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

  function severityInfo(alert) {
    const rules = (alert.rules_fired || []).length;
    const amt = Number(alert.amount || 0);
    if (rules >= 3 || amt >= 100000) return { label: "High", cls: "high" };
    if (rules === 2 || amt >= 25000) return { label: "Medium", cls: "medium" };
    return { label: "Low", cls: "low" };
  }

  function replyInfo(reply) {
    const r = String(reply || "").toLowerCase();
    if (r === "no_reply" || r === "no reply") return { text: "Customer: No reply", cls: "noreply" };
    if (r === "denied") return { text: "Customer: Denied", cls: "denied" };
    if (r === "confirmed") return { text: "Customer: Confirmed", cls: "confirmed" };
    return { text: `Customer: ${reply || "Pending"}`, cls: "neutral" };
  }

  function formatVerdict(verdict) {
    const map = {
      stolen_card: "Stolen card",
      risky_but_genuine: "Risky but genuine",
      false_alarm: "False alarm",
    };
    const key = String(verdict || "").toLowerCase();
    if (map[key]) return map[key];
    return String(verdict || "—").replaceAll("_", " ").replace(/^\w/, (c) => c.toUpperCase());
  }

  function formatPlanStatus(status, undone) {
    if (undone) return "Undone (alert reopened)";
    const map = {
      proposed: "Proposed, awaiting confirmation",
      updated: "Updated, awaiting confirmation",
      confirmed: "Confirmed",
      done: "Completed",
      pending_approval: "Waiting for Sophia's approval",
      partial_manual_queue: "Queued for manual follow-up",
      rejected: "Rejected by Sophia",
      undone: "Undone (alert reopened)",
    };
    const key = String(status || "").toLowerCase();
    if (map[key]) return map[key];
    return String(status || "—").replaceAll("_", " ");
  }

  function formatCategory(cat) {
    return String(cat || "—").replaceAll("_", " ").toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
  }

  function ruleChipLabel(rule) {
    const map = {
      HIGH_AMOUNT: "High amount",
      COUNTRY_CHANGE: "Country change",
      HIGH_RISK_MERCHANT: "High-risk merchant",
      VELOCITY: "Velocity",
    };
    return map[rule] || String(rule || "").replaceAll("_", " ");
  }

  function usualCountryFor(alert) {
    const reason = alert?.rule_reasons?.COUNTRY_CHANGE || "";
    const match = /\bfrom\s+([A-Z]{2,3})\s+to\b/i.exec(reason);
    return match ? match[1].toUpperCase() : "IN";
  }

  function formatTxTime(ts) {
    if (!ts) return "—";
    const d = new Date(ts);
    if (Number.isNaN(d.getTime())) return String(ts);
    return d.toLocaleString("en-IN", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: true,
      timeZone: "UTC",
    }) + " UTC";
  }

  function confirmationStatusText(reply) {
    const r = String(reply || "").toLowerCase();
    if (r === "confirmed") return "Customer confirmed";
    if (r === "denied") return "Customer denied";
    if (r === "no_reply" || r === "no reply") return "No customer reply";
    if (r === "pending") return "Pending confirmation";
    return reply || "Pending";
  }

  function renderAlertQueue(openAlerts, scrollIntoView = false) {
    els.alertQueueList.innerHTML = openAlerts.map((a) => {
      const sev = severityInfo(a);
      const rep = replyInfo(a.customer_reply);
      const isAct = a.alert_id === selectedAlertId;
      const rules = a.rules_fired || [];
      const reasons = a.rule_reasons || {};
      const usual = usualCountryFor(a);

      const expandedHtml = isAct ? `<div class="alert-details">
        <div class="alert-rules">
          ${rules.map((r) => {
            const reason = reasons[r] || `${ruleChipLabel(r)} rule triggered`;
            return `<div class="rule-row">
              <span class="rule-chip">${esc(ruleChipLabel(r))}</span>
              <span class="rule-reason" title="${esc(reason)}">${esc(reason)}</span>
            </div>`;
          }).join("")}
        </div>
        <div class="alert-meta-grid">
          <div class="alert-meta-row"><span>Merchant category</span><strong>${esc(formatCategory(a.merchant_category))}</strong></div>
          <div class="alert-meta-row"><span>Country vs usual</span><strong>${esc(a.country)} (usual: ${esc(usual)})</strong></div>
          <div class="alert-meta-row"><span>Transaction time</span><strong>${esc(formatTxTime(a.timestamp))}</strong></div>
          <div class="alert-meta-row"><span>Confirmation</span><strong>${esc(confirmationStatusText(a.customer_reply))}</strong></div>
        </div>
      </div>` : "";

      return `<div class="alert-card${isAct ? " active" : ""}" data-alert-id="${esc(a.alert_id)}" role="button" tabindex="0">
        <div class="alert-top">
          <span class="alert-card-id">${esc(a.card_id)}</span>
          <span class="sev-pill ${sev.cls}">${sev.label}</span>
        </div>
        <div class="alert-amt">${fmtInr(a.amount)}</div>
        <div class="alert-sub">${esc(a.merchant_category)}, ${esc(a.country)}, ${rules.length} rules fired</div>
        <span class="reply-pill ${rep.cls}">${esc(rep.text)}</span>
        ${expandedHtml}
      </div>`;
    }).join("");

    els.alertQueueList.querySelectorAll(".alert-card").forEach((card) => {
      const selectCard = () => {
        const id = card.dataset.alertId;
        if (!id || id === selectedAlertId) return;
        selectedAlertId = id;
        renderAlertQueue(openAlerts, true);
      };
      card.addEventListener("click", selectCard);
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectCard();
        }
      });
    });

    if (scrollIntoView && selectedAlertId) {
      const activeEl = els.alertQueueList.querySelector(".alert-card.active");
      if (activeEl) activeEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }

  function stepLabel(stepName, assignee) {
    const map = {
      card_block: "Card blocked", block_card: "Card blocked",
      dispute_file: "Dispute filed", file_dispute: "Dispute filed",
      temp_refund: "Temporary refund", provisional_refund: "Temporary refund",
      replacement_order: "Replacement ordered", order_replacement: "Replacement ordered",
      customer_sms: "Customer SMS", send_sms: "Customer SMS",
      case_open: "Case opened", open_case: "Case opened",
      assign_analyst: `Assign to ${assignee || "Sophia"}`,
      assign_case: `Assign to ${assignee || "Sophia"}`,
    };
    return map[stepName] || String(stepName || "").replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
  }

  function renderTimeline(plan, canUndo) {
    els.btnTimelineUndo.classList.toggle("hidden", !canUndo);
    if (!plan || !(plan.steps || []).length) {
      els.stepStrip.innerHTML = `<div class="timeline-empty">Select an alert or speak with Cipher to see execution steps.</div>`;
      return;
    }
    const steps = plan.steps || [];
    els.stepStrip.innerHTML = steps.map((s) => {
      const st = String(s.status || "pending");
      const cls = st === "unreachable" ? "retrying" : st;
      const dotText = st === "done" ? "✓" : "";
      const subRight = st === "done"
        ? `<span>${s.duration_ms != null ? `${(s.duration_ms / 1000).toFixed(1)}s` : "Done"} ✓</span>`
        : "";
      const subStatus = st === "unreachable" ? "retrying" : st;
      return `<div class="tl-item ${esc(cls)}">
        <div class="tl-dot">${dotText}</div>
        <div class="tl-card">
          <div>
            <div class="tl-title">${esc(stepLabel(s.step, plan.assignee))}</div>
            <div class="tl-sub">${esc(s.system)} · ${esc(subStatus)}</div>
          </div>
          <div class="tl-right">${subRight}</div>
        </div>
      </div>`;
    }).join("");
  }

  function renderState(next) {
    state = next;
    els.modelPill.textContent = next.model || "gemini-3.8-live";

    const openAlerts = (next.alerts || []).filter((a) => a.status === "open");
    const openIds = openAlerts.map((a) => a.alert_id);
    els.openCountPill.textContent = `${openAlerts.length} open`;

    const lat = next.latency || {};
    const p50Sec = lat.p50_ms != null ? `${(lat.p50_ms / 1000).toFixed(1)}s` : "--";
    els.latencyBadge.textContent = `Voice response ${p50Sec}`;
    els.latencyBadge.title = `p50: ${lat.p50_ms ?? "--"} ms · p95: ${lat.p95_ms ?? "--"} ms`;

    const pending = next.pending_approvals || [];
    const manual = next.manual_queue || [];
    const entries = next.audit_log || [];
    const pendBadgeCount = pending.length + manual.length;
    els.inspectorBadge.textContent = String(entries.length);
    els.inspectorBadge.classList.toggle("hidden", entries.length === 0);
    els.tabPendCount.textContent = String(pendBadgeCount);
    els.tabAuditCount.textContent = String(entries.length);

    const inv = next.investigated;
    const plan = next.latest_plan;
    const backendActiveId = inv?.alert?.alert_id || plan?.alert_id || null;
    const prevSelectedId = selectedAlertId;

    if (plan && plan.undone && plan.confirmation_id && plan.confirmation_id !== lastUndoneCid) {
      lastUndoneCid = plan.confirmation_id;
      if (openIds.includes(plan.alert_id)) {
        selectedAlertId = plan.alert_id;
      }
    } else if (!inv && !plan && lastBackendActiveId) {
      lastBackendActiveId = null;
      lastUndoneCid = null;
      lastTranscriptContextKey = null;
      selectedAlertId = openIds[0] || null;
    } else if (backendActiveId && backendActiveId !== lastBackendActiveId) {
      lastBackendActiveId = backendActiveId;
      if (openIds.includes(backendActiveId)) {
        selectedAlertId = backendActiveId;
      }
    }

    if (selectedAlertId && !openIds.includes(selectedAlertId)) {
      const prevIdx = prevOpenIds.indexOf(selectedAlertId);
      const nextAfter = prevIdx >= 0
        ? prevOpenIds.slice(prevIdx + 1).find((id) => openIds.includes(id))
        : null;
      selectedAlertId = nextAfter || openIds[Math.min(Math.max(prevIdx, 0), openIds.length - 1)] || null;
    }
    if (!selectedAlertId && openIds.length > 0) {
      selectedAlertId = openIds[0];
    }

    const selectionChanged = selectedAlertId !== prevSelectedId;
    prevOpenIds = openIds;

    const hasContext = Boolean((inv && inv.alert) || plan);
    const isPlanPending = Boolean(
      plan && !plan.executed && !plan.undone && (plan.status === "proposed" || plan.status === "updated")
    );

    els.readbackCard.classList.toggle("hidden", !isPlanPending);
    els.btnConfirm.classList.toggle("hidden", !isPlanPending);

    const canUndo = Boolean(plan && plan.executed && !plan.undone);
    if (isPlanPending) {
      els.rbCardId.textContent = plan.card_id || next.echo_card_id || "—";
      els.rbAmount.textContent = plan.amount != null
        ? `${fmtInr(plan.amount)} (INR)`
        : (plan.echo_amount || next.echo_amount || "—");
      els.rbVerdict.textContent = formatVerdict(plan.verdict);
      els.rbAssignee.textContent = plan.assignee || "Sophia";
      const rbSteps = plan.steps || [];
      els.rbSteps.innerHTML = rbSteps
        .map((s) => `<li>${esc(s.label || stepLabel(s.step, plan.assignee))}</li>`)
        .join("");

      const needsSophia = Boolean(plan.requires_sophia_approval);
      const reasons = (plan.policy && plan.policy.reasons) || plan.policy_reasons || [];
      els.rbSophiaWarn.classList.toggle("hidden", !needsSophia);
      if (needsSophia) {
        const reasonText = reasons.length ? ` — ${reasons.join("; ")}` : "";
        els.rbSophiaWarn.innerHTML = `<strong>Needs Sophia's approval</strong>${esc(reasonText)}`;
      } else {
        els.rbSophiaWarn.innerHTML = "";
      }
      setOrb("confirm", 'Awaiting "confirm" (or say a change)');
    } else if (hasContext) {
      if (micActive) {
        setOrb("listening", "Listening — speak naturally");
      } else if (els.orbWrap.dataset.state === "confirm") {
        setOrb("idle", "Tap the mic to talk with Cipher");
      }
    } else if (!micActive && els.orbWrap.dataset.state === "confirm") {
      setOrb("idle", "Tap the mic to talk with Cipher");
    }

    if (plan) {
      const ctxKey = `plan:${plan.confirmation_id}:${plan.verdict}:${plan.status}:${plan.undone ? 1 : 0}`;
      if (ctxKey !== lastTranscriptContextKey) {
        lastTranscriptContextKey = ctxKey;
        const cardLabel = plan.card_id || next.echo_card_id || "card";
        appendMessage(
          "system",
          "Status",
          `${plan.alert_id} (${cardLabel}): verdict is ${formatVerdict(plan.verdict)} — ${formatPlanStatus(plan.status, plan.undone)}.`
        );
      }
    } else if (inv?.alert) {
      const ctxKey = `inv:${inv.alert.alert_id}:${inv.suggested_verdict}:${inv.customer_reply}`;
      if (ctxKey !== lastTranscriptContextKey) {
        lastTranscriptContextKey = ctxKey;
        appendMessage(
          "system",
          "Status",
          `Investigating ${inv.alert.alert_id} (${inv.card_id}): suggested verdict is ${formatVerdict(inv.suggested_verdict)} — ${confirmationStatusText(inv.customer_reply)}.`
        );
      }
    }

    renderTimeline(plan, canUndo);

    const activePending = (plan?.status === "pending_approval" && pending.find((p) => p.confirmation_id === plan.confirmation_id))
      || pending[0] || null;
    els.sophiaInline.classList.toggle("hidden", !activePending);
    if (activePending) {
      els.sophiaInline.innerHTML = `<span>Waiting for <strong>Sophia</strong> (${esc(activePending.case_id)}): ${esc((activePending.reasons || []).join("; "))}</span>
        <span>
          <button class="btn-ok-sm sophia-act" data-case="${esc(activePending.case_id)}" data-dec="approve" type="button">Sophia Approve</button>
          <button class="btn-danger-sm sophia-act" data-case="${esc(activePending.case_id)}" data-dec="reject" type="button">Reject</button>
        </span>`;
    }

    renderAlertQueue(openAlerts, selectionChanged);

    // Modal Tabs

    const pendHtml = pending.map((p) => `<div class="drawer-card">
      <div class="drawer-row"><span>${esc(p.case_id)} · ${esc(p.card_id)}</span><span>${fmtInr(p.amount)}</span></div>
      <div class="drawer-meta">${esc(p.summary)}</div>
      <div style="display:flex;gap:6px;margin-top:8px;">
        <button class="btn-ok-sm sophia-act" data-case="${esc(p.case_id)}" data-dec="approve" type="button">Approve</button>
        <button class="btn-danger-sm sophia-act" data-case="${esc(p.case_id)}" data-dec="reject" type="button">Reject</button>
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
        <button class="btn-outline-dark sys-toggle" data-sys="${esc(name)}" data-down="${isUp ? "true" : "false"}" type="button">${isUp ? "Simulate Outage" : "Restore"}</button>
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


  function clearPingTimer() {
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
    }
  }

  function clearReconnectTimer() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
  }

  function ensureSocket() {
    if (ws && ws.readyState === WebSocket.OPEN) {
      return Promise.resolve(ws);
    }
    if (wsPromise) {
      return wsPromise;
    }
    clearReconnectTimer();
    wsPromise = new Promise((resolve, reject) => {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      const socket = new WebSocket(`${proto}//${location.host}/ws/voice`);
      ws = socket;
      let settled = false;
      setOrb("idle", micActive && reconnectAttempts > 0 ? "Reconnecting..." : "Connecting to Cipher...");

      socket.onopen = () => {
        wsPromise = null;
        settled = true;
        reconnectAttempts = 0;
        clearReconnectTimer();
        clearPingTimer();
        pingTimer = setInterval(() => {
          if (ws === socket && socket.readyState === WebSocket.OPEN) {
            socket.send(JSON.stringify({ type: "ping" }));
          }
        }, 15000);
        setOrb(
          micActive ? "listening" : "idle",
          micActive ? "Listening — speak naturally" : "Tap the mic to talk with Cipher"
        );
        resolve(socket);
      };
      socket.onerror = () => {
        wsPromise = null;
        if (!micActive) {
          setOrb("idle", "Connection error — tap mic or Send to retry");
        }
        if (!settled) {
          settled = true;
          reject(new Error("WebSocket connection failed"));
        }
      };
      socket.onclose = () => {
        wsPromise = null;
        if (ws === socket) {
          ws = null;
          clearPingTimer();
        }
        if (micActive) {
          if (reconnectAttempts < MAX_RECONNECT_ATTEMPTS) {
            reconnectAttempts += 1;
            setOrb("idle", "Reconnecting...");
            clearReconnectTimer();
            reconnectTimer = setTimeout(() => {
              reconnectTimer = null;
              if (!micActive) return;
              ensureSocket().catch(() => {});
            }, 1000);
          } else {
            stopMic();
            reconnectAttempts = 0;
            setOrb("idle", "Disconnected - tap mic to reconnect");
          }
        } else {
          setOrb("idle", "Disconnected - tap mic to reconnect");
        }
        if (!settled) {
          settled = true;
          reject(new Error("WebSocket closed before opening"));
        }
      };
      socket.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "state" && msg.state) {
          renderState(msg.state);
        } else if (msg.type === "audio" && msg.data) {
          setOrb("speaking", "Cipher is speaking...");
          playPcm24k(msg.data, msg.mime_type);
        } else if (msg.type === "input_transcript") {
          activeUserMsgEl = updateStreamingMessage(activeUserMsgEl, "user", "Analyst", msg.text, msg.finished);
        } else if (msg.type === "output_transcript") {
          activeAgentMsgEl = updateStreamingMessage(activeAgentMsgEl, "agent", "Cipher", msg.text, msg.finished);
        } else if (msg.type === "tool_event") {
          const detail = msg.detail ? ` (${msg.detail})` : "";
          console.log(`[Cipher tool:${msg.kind || "event"}] ${msg.name}${detail}`, msg);
        } else if (msg.type === "interrupted") {
          clearPlaybackQueue();
          activeAgentMsgEl = null;
          setOrb(micActive ? "listening" : "idle", micActive ? "Listening (barge-in)" : "Interrupted");
        } else if (msg.type === "turn_complete") {
          activeAgentMsgEl = null;
          activeUserMsgEl = null;
          const awaiting = state?.latest_plan && !state.latest_plan.executed && ["proposed", "updated"].includes(state.latest_plan.status);
          if (awaiting) setOrb("confirm", 'Awaiting "confirm" (or say a change)');
          else setOrb(micActive ? "listening" : "idle", micActive ? "Listening — speak naturally" : "Tap the mic to talk with Cipher");
        } else if (msg.type === "error") {
          appendMessage("system", "Live Voice", msg.message);
        }
      };
    });
    return wsPromise;
  }

  async function startMic() {
    if (!checkMediaSupport()) {
      throw new Error("Microphone unavailable on this origin. Open http://localhost:8000 instead.");
    }
    const socket = await ensureSocket();
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      throw new Error("Voice WebSocket is not open.");
    }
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
      const pcm = floatTo16BitPCM(e.inputBuffer.getChannelData(0), captureCtx.sampleRate, 16000);
      ws.send(JSON.stringify({ type: "audio", data: int16ToBase64(pcm), mime_type: "audio/pcm;rate=16000" }));
    };
    source.connect(processorNode);
    processorNode.connect(silentGain);
    silentGain.connect(captureCtx.destination);
    micActive = true;
    setOrb("listening", "Listening — speak naturally");
  }

  function stopMic() {
    micActive = false;
    clearReconnectTimer();
    reconnectAttempts = 0;
    if (processorNode) { processorNode.disconnect(); processorNode = null; }
    if (captureCtx) { try { captureCtx.close(); } catch (_) {} captureCtx = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "audio_end" }));
    setOrb("idle", "Mic muted — tap mic to resume");
  }

  async function sendTextTurn(text) {
    const clean = (text || "").trim();
    if (!clean) return;
    appendMessage("user", "Analyst", clean);
    try {
      const socket = await ensureSocket();
      if (!socket || socket.readyState !== WebSocket.OPEN) {
        throw new Error("Voice WebSocket is not open yet.");
      }
      socket.send(JSON.stringify({ type: "text", text: clean }));
    } catch (err) {
      appendMessage("system", "Socket Error", err.message || String(err));
    }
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
    await sendTextTurn(text);
  });

  els.btnConfirm.addEventListener("click", () => {
    const cid = state?.latest_plan?.confirmation_id;
    if (cid) apiPost("/api/confirm", { confirmation_id: cid, transcript_snippet: "Confirmed via console button" });
  });

  const handleUndo = () => {
    apiPost("/api/undo", { confirmation_id: state?.latest_plan?.confirmation_id, transcript_snippet: "Undo via console button" });
  };
  els.btnTimelineUndo.addEventListener("click", handleUndo);

  els.btnInspector.addEventListener("click", () => els.inspectorBackdrop.classList.remove("hidden"));
  els.btnInspectorClose.addEventListener("click", () => els.inspectorBackdrop.classList.add("hidden"));
  els.inspectorBackdrop.addEventListener("click", (e) => {
    if (e.target === els.inspectorBackdrop) els.inspectorBackdrop.classList.add("hidden");
  });
  els.drawerTabs.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      els.drawerTabs.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      ["audit", "approvals", "systems"].forEach((name) => {
        document.getElementById(`pane-${name}`).classList.toggle("hidden", name !== tab.dataset.tab);
      });
    });
  });

  els.btnReset.addEventListener("click", async () => {
    await apiPost("/api/reset");
    appendMessage("system", "Reset", "Simulated systems, alerts, and latency telemetry reset.");
  });

  els.textForm.classList.toggle("hidden", !isDebugMode);
  checkMediaSupport();
  refreshState();
  ensureSocket().catch(() => {});
})();

