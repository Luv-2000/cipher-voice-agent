(() => {
  const els = {
    modelPill: document.getElementById("model-pill"),
    headerDate: document.getElementById("header-date"),
    openCountPill: document.getElementById("open-count-pill"),
    latencyBadge: document.getElementById("latency-badge"),
    btnInspector: document.getElementById("btn-inspector"),
    inspectorBadge: document.getElementById("inspector-badge"),
    alertQueueList: document.getElementById("alert-queue-list"),
    originWarning: document.getElementById("origin-warning"),
    heroStatusPill: document.getElementById("hero-status-pill"),
    heroStatusText: document.getElementById("hero-status-text"),
    heroActiveAlert: document.getElementById("hero-active-alert"),
    orbWrap: document.getElementById("orb-wrap"),
    btnMic: document.getElementById("btn-mic"),
    orbIcon: document.getElementById("orb-icon"),
    agentStateLabel: document.getElementById("agent-state-label"),
    contextCard: document.getElementById("context-card"),
    echoCard: document.getElementById("echo-card"),
    echoAmount: document.getElementById("echo-amount"),
    echoConf: document.getElementById("echo-conf"),
    contextMeta: document.getElementById("context-meta"),
    confirmModalBackdrop: document.getElementById("confirm-modal-backdrop"),
    readbackCard: document.getElementById("readback-card"),
    rbAlertId: document.getElementById("rb-alert-id"),
    rbCardId: document.getElementById("rb-card-id"),
    rbAmount: document.getElementById("rb-amount"),
    rbVerdict: document.getElementById("rb-verdict"),
    rbAssigneeSep: document.getElementById("rb-assignee-sep"),
    rbAssigneeWrap: document.getElementById("rb-assignee-wrap"),
    rbAssignee: document.getElementById("rb-assignee"),
    rbSteps: document.getElementById("rb-steps"),
    rbSophiaWarn: document.getElementById("rb-sophia-warn"),
    timelineSubtitle: document.getElementById("timeline-subtitle"),
    stepStrip: document.getElementById("step-strip"),
    btnConfirm: document.getElementById("btn-confirm"),
    btnChangeToggle: document.getElementById("btn-change-toggle"),
    btnCancel: document.getElementById("btn-cancel"),
    btnUndo: document.getElementById("btn-undo"),
    changeDrawer: document.getElementById("change-drawer"),
    changeVerdict: document.getElementById("change-verdict"),
    changeAssignee: document.getElementById("change-assignee"),
    changeReason: document.getElementById("change-reason"),
    btnChangeApply: document.getElementById("btn-change-apply"),
    sophiaInline: document.getElementById("sophia-inline"),
    transcriptFeed: document.getElementById("transcript-feed"),
    convEmpty: document.getElementById("conv-empty"),
    starterChips: document.getElementById("starter-chips"),
    langChips: document.getElementById("lang-chips"),
    textForm: document.getElementById("text-form"),
    textInput: document.getElementById("text-input"),
    inspectorBackdrop: document.getElementById("inspector-backdrop"),
    btnInspectorClose: document.getElementById("btn-inspector-close"),
    drawerTabs: document.getElementById("drawer-tabs"),
    tabPendCount: document.getElementById("tab-pend-count"),
    tabAuditCount: document.getElementById("tab-audit-count"),
    paneApprovals: document.getElementById("pane-approvals"),
    paneAudit: document.getElementById("pane-audit"),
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
  let selectedLang = "Hinglish";
  let prevOpenIds = [];
  let lastBackendActiveId = null;
  let lastInvestigatedAlertId = null;
  let lastProposedPlanCid = null;
  let lastUndoneCid = null;
  let lastTranscriptContextKey = null;
  let currentChatAlertId = null;
  let pendingUserTurnEl = null;
  let lastSyncedAlertId = null;
  const chatByAlert = new Map();
  let lastModalPlanKey = null;
  let dismissedModalPlanKey = null;
  let pendingAction = null;
  let bootReady = false;
  let bootPromise = null;

  const MIC_SVG = `<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M12 14a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v5a3 3 0 0 0 3 3zm5-3a1 1 0 1 1 2 0 7 7 0 0 1-6 6.93V20h3a1 1 0 1 1 0 2H8a1 1 0 1 1 0-2h3v-2.07A7 7 0 0 1 5 11a1 1 0 1 1 2 0 5 5 0 0 0 10 0z"/></svg>`;
  const MUTE_SVG = `<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M7 6h3v12H7V6zm7 0h3v12h-3V6z"/></svg>`;

  const STATUS_TEXT = {
    idle: "Idle",
    listening: "Listening",
    speaking: "Speaking",
    confirm: "Awaiting confirm",
  };

  const esc = (s) => String(s ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  const fmtInr = (amt) => `₹${Number(amt || 0).toLocaleString("en-IN")}`;
  function formatStepText(text) {
    return String(text || "").replace(/\bINR\s+([\d,]+(?:\.\d+)?)/gi, (_, numStr) => {
      const n = Number(numStr.replaceAll(",", ""));
      if (Number.isNaN(n)) return `INR ${numStr}`;
      const hasFraction = Math.abs(n - Math.round(n)) > 1e-6;
      return `₹${n.toLocaleString("en-IN", hasFraction ? { minimumFractionDigits: 2, maximumFractionDigits: 2 } : { maximumFractionDigits: 0 })}`;
    });
  }
  function closeConfirmModal(resetPending = false) {
    if (els.confirmModalBackdrop) els.confirmModalBackdrop.classList.add("hidden");
    if (els.readbackCard) els.readbackCard.classList.add("hidden");
    if (els.changeDrawer) els.changeDrawer.classList.add("hidden");
    if (els.btnConfirm) els.btnConfirm.disabled = false;
    if (els.btnCancel) els.btnCancel.disabled = false;
    if (resetPending) {
      pendingAction = null;
      lastModalPlanKey = null;
      dismissedModalPlanKey = null;
      if (state && state.latest_plan && !state.latest_plan.executed) {
        state.latest_plan = null;
      }
    }
  }

  function handleCancelled(msg = {}) {
    const hadPending = Boolean(
      pendingAction ||
      (els.confirmModalBackdrop && !els.confirmModalBackdrop.classList.contains("hidden"))
    );
    closeConfirmModal(true);
    if (els.btnConfirm) els.btnConfirm.classList.add("hidden");
    if (els.btnChangeToggle) els.btnChangeToggle.classList.add("hidden");
    if (els.btnCancel) els.btnCancel.classList.add("hidden");
    setOrb(
      micActive ? "listening" : "idle",
      micActive ? "Listening — speak naturally" : "Tap the mic to talk with Cipher"
    );
    if (!state?.latest_plan) {
      renderTimeline(null, false);
    }
    if (hadPending) {
      appendMessage("system", "Cancelled", msg.message || "Pending action cancelled.");
    }
  }

  async function cancelPendingActionFromConsole(reason = "Cancelled via console") {
    const cid = pendingAction?.confirmation_id || state?.latest_plan?.confirmation_id || null;
    closeConfirmModal(true);
    if (els.btnConfirm) els.btnConfirm.classList.add("hidden");
    if (els.btnChangeToggle) els.btnChangeToggle.classList.add("hidden");
    if (els.btnCancel) els.btnCancel.classList.add("hidden");
    setOrb(
      micActive ? "listening" : "idle",
      micActive ? "Listening — speak naturally" : "Tap the mic to talk with Cipher"
    );
    renderTimeline(null, false);
    if (cid) {
      appendMessage("system", "Cancelled", "Pending action cancelled.");
    }
    await apiPost("/api/cancel", { confirmation_id: cid, reason });
    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(JSON.stringify({ type: "client_cancel", confirmation_id: cid, reason }));
      } catch (_) {}
    }
  }

  function setOrb(orbState, label) {
    els.orbWrap.dataset.state = orbState;
    els.agentStateLabel.textContent = label;
    els.orbIcon.innerHTML = micActive ? MUTE_SVG : MIC_SVG;
    if (els.heroStatusPill) els.heroStatusPill.dataset.state = orbState;
    if (els.heroStatusText) els.heroStatusText.textContent = STATUS_TEXT[orbState] || "Idle";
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

  const SPOKEN_DIGITS = {
    zero: "0", one: "1", two: "2", three: "3", four: "4",
    five: "5", six: "6", seven: "7", eight: "8", nine: "9",
  };
  const SPOKEN_SCALES = {
    crore: 10000000, crores: 10000000,
    lakh: 100000, lakhs: 100000,
    thousand: 1000, thousands: 1000,
    hundred: 100, hundreds: 100,
  };
  const ENG_NUMBER_VALUES = {
    zero: 0, one: 1, two: 2, three: 3, four: 4,
    five: 5, six: 6, seven: 7, eight: 8, nine: 9,
    ten: 10, eleven: 11, twelve: 12, thirteen: 13, fourteen: 14,
    fifteen: 15, sixteen: 16, seventeen: 17, eighteen: 18, nineteen: 19,
    twenty: 20, thirty: 30, forty: 40, fifty: 50,
    sixty: 60, seventy: 70, eighty: 80, ninety: 90,
  };
  const HINGLISH_NUMBERS = {
    ek: 1, do: 2, teen: 3, char: 4, paanch: 5, chhe: 6,
    saat: 7, aath: 8, nau: 9, das: 10, pandrah: 15, bees: 20, chaubees: 24,
  };
  const ENG_UNIT_1_9 = "(?:one|two|three|four|five|six|seven|eight|nine)";
  const ENG_TEEN = "(?:ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)";
  const ENG_TEN = "(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)";
  const ENG_SUB_100 = `(?:${ENG_TEN}(?:(?:\\s+|-)${ENG_UNIT_1_9})?|${ENG_TEEN}|${ENG_UNIT_1_9})`;
  const ENG_SUB_1000 = `${ENG_SUB_100}(?:\\s+hundreds?(?:\\s+(?:and\\s+)?${ENG_SUB_100})?)?`;
  const ENG_SCALED_MULTI = `(?:` +
    `${ENG_SUB_100}\\s+crores?(?:(?:\\s+and\\s+|\\s+)${ENG_SUB_100}\\s+lakhs?)?(?:(?:\\s+and\\s+|\\s+)${ENG_SUB_1000}\\s+thousands?)?(?:(?:\\s+and\\s+|\\s+)${ENG_SUB_1000})?` +
    `|${ENG_SUB_100}\\s+lakhs?(?:(?:\\s+and\\s+|\\s+)${ENG_SUB_1000}\\s+thousands?)?(?:(?:\\s+and\\s+|\\s+)${ENG_SUB_1000})?` +
    `|${ENG_SUB_1000}\\s+thousands?(?:(?:\\s+and\\s+|\\s+)${ENG_SUB_1000})?` +
    `|${ENG_SUB_100}\\s+hundreds?(?:\\s+(?:and\\s+)?${ENG_SUB_100})?` +
    `|${ENG_TEN}(?:\\s+|-)${ENG_UNIT_1_9}` +
    `)`;
  const ENG_SINGLE = `(?:zero|${ENG_UNIT_1_9}|${ENG_TEEN}|${ENG_TEN})`;
  const HINGLISH_NUM_ALT = "(?:ek|do|teen|char|paanch|chhe|saat|aath|nau|das|pandrah|bees|chaubees)";
  const UNIT_NOUN_ALT = "(?:ghante|ghanta|hours?|hrs?|minutes?|mins?|seconds|days?|din|weeks?|months?|years?|payments?|transactions?|alerts?|open|countries|country|rules?|cases?|steps?|cards?)";
  const UNIT_FOLLOW_RE = new RegExp(`^\\s+(?:(?:other|more)\\s+)?${UNIT_NOUN_ALT}(?![-\\w])`, "i");
  const ONE_BAD_PREV_RE = /\b(?:this|that|no|any|some|every|which|another|each)\s+$/i;
  const ONE_BAD_NEXT_RE = /^\s+of(?![-\w])/i;
  const DO_BAD_PREV_RE = /\b(?:to|can|could|will|would|shall|should|may|might|must|let's|lets|i|we|you|they|please|just|also|not|don't|didn't|doesn't)\s+$/i;
  const SPOKEN_NUMBER_RE = new RegExp(
    `(CARD-[A-Za-z0-9-]+|₹[\\d,.]+(?:\\s+(?:crores?|lakhs?|thousands?|hundreds?))?)|` +
    `(?<![-\\w])(?:(${ENG_SCALED_MULTI})|(${ENG_SINGLE})|(${HINGLISH_NUM_ALT}))(?![-\\w])`,
    "gi"
  );

  function parseEnglishNumber(phrase) {
    const tokens = phrase.toLowerCase().split(/[\s-]+/).filter((t) => t && t !== "and");
    let total = 0;
    let current = 0;
    for (const tok of tokens) {
      if (tok in ENG_NUMBER_VALUES) {
        current += ENG_NUMBER_VALUES[tok];
      } else if (tok === "hundred" || tok === "hundreds") {
        current = (current || 1) * 100;
      } else if (tok in SPOKEN_SCALES) {
        total += (current || 1) * SPOKEN_SCALES[tok];
        current = 0;
      } else {
        return null;
      }
    }
    return (total + current).toLocaleString("en-IN");
  }

  function formatSpokenInr(expr) {
    let total = 0;
    const tokenRe = /(\d+(?:,\d+)*(?:\.\d+)?)(?:\s+(crores?|lakhs?|thousands?|hundreds?))?/gi;
    let m;
    while ((m = tokenRe.exec(expr)) !== null) {
      const n = Number(m[1].replaceAll(",", ""));
      if (Number.isNaN(n)) return null;
      const scale = m[2] ? SPOKEN_SCALES[m[2].toLowerCase()] : 1;
      total += n * scale;
    }
    total = Math.round(total * 100) / 100;
    const hasFraction = Math.abs(total - Math.round(total)) > 1e-6;
    return `₹${total.toLocaleString("en-IN", hasFraction ? { minimumFractionDigits: 2, maximumFractionDigits: 2 } : { maximumFractionDigits: 0 })}`;
  }

  function normaliseSpoken(text) {
    if (text == null) return "";
    let out = String(text);
    out = out.replace(
      /(?<!-)\b(?:card\s+)?((?:zero|one|two|three|four|five|six|seven|eight|nine)(?:\s+(?:zero|one|two|three|four|five|six|seven|eight|nine)){4,})\b(?!-)/gi,
      (match, digitsPart) => {
        const words = digitsPart.trim().toLowerCase().split(/\s+/);
        if (words.length !== 5) return match;
        return `CARD-${words.map((w) => SPOKEN_DIGITS[w]).join("")}`;
      }
    );
    const num = "\\d+(?:,\\d+)*(?:\\.\\d+)?";
    const scaled = `${num}\\s+(?:crores?|lakhs?|thousands?|hundreds?)`;
    const sep = "(?:\\s+and\\s+|,\\s*(?:and\\s+)?|\\s+)";
    const inrRe = new RegExp(`\\bINR\\s+(${scaled}(?:${sep}${scaled})*(?:${sep}${num})?|${num})(?:\\s+rupees?)?\\b`, "gi");
    const rupeesRe = new RegExp(`\\b(${scaled}(?:${sep}${scaled})*(?:${sep}${num})?)\\s+rupees?\\b`, "gi");
    out = out.replace(inrRe, (match, expr) => formatSpokenInr(expr) ?? match);
    out = out.replace(rupeesRe, (match, expr) => formatSpokenInr(expr) ?? match);
    out = out.replace(SPOKEN_NUMBER_RE, (match, protectedVal, multiEng, singleEng, hinglish, offset, fullStr) => {
      if (protectedVal) return match;
      if (multiEng) return parseEnglishNumber(multiEng) ?? match;
      const after = fullStr.slice(offset + match.length);
      if (!UNIT_FOLLOW_RE.test(after)) return match;
      const before = fullStr.slice(0, offset);
      if (singleEng) {
        if (singleEng.toLowerCase() === "one" && (ONE_BAD_PREV_RE.test(before) || ONE_BAD_NEXT_RE.test(after))) {
          return match;
        }
        return parseEnglishNumber(singleEng) ?? match;
      }
      if (hinglish) {
        const key = hinglish.toLowerCase();
        if (key === "do" && DO_BAD_PREV_RE.test(before)) return match;
        return String(HINGLISH_NUMBERS[key]);
      }
      return match;
    });
    return out;
  }

  function syncSelectedAlert(alertId) {
    if (!alertId || alertId === lastSyncedAlertId) return;
    lastSyncedAlertId = alertId;
    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(JSON.stringify({ type: "select_alert", alert_id: alertId }));
      } catch (_) {}
    }
  }

  function updateConvEmptyVisibility() {
    if (!els.convEmpty || !els.transcriptFeed) return;
    const hasMessages = els.transcriptFeed.querySelector(".msg") !== null;
    els.convEmpty.classList.toggle("hidden", hasMessages);
  }

  function switchChatToAlert(nextAlertId, { carryPendingUserTurn = false } = {}) {
    if (!nextAlertId || nextAlertId === currentChatAlertId || !els.transcriptFeed) return;

    const currentMsgs = Array.from(els.transcriptFeed.querySelectorAll(".msg"));
    let carriedNode = null;
    if (
      carryPendingUserTurn &&
      pendingUserTurnEl &&
      pendingUserTurnEl.parentElement === els.transcriptFeed
    ) {
      carriedNode = pendingUserTurnEl;
    }

    if (currentChatAlertId) {
      const savedNodes = currentMsgs.filter((el) => el !== carriedNode);
      chatByAlert.set(currentChatAlertId, {
        nodes: savedNodes,
        lastContextKey: lastTranscriptContextKey,
      });
    }

    currentMsgs.forEach((el) => el.remove());

    const restored = chatByAlert.get(nextAlertId);
    if (restored && restored.nodes.length) {
      restored.nodes.forEach((el) => els.transcriptFeed.appendChild(el));
    }
    lastTranscriptContextKey = restored ? restored.lastContextKey : null;

    if (carriedNode) {
      els.transcriptFeed.appendChild(carriedNode);
    }

    currentChatAlertId = nextAlertId;
    updateConvEmptyVisibility();
    els.transcriptFeed.scrollTop = els.transcriptFeed.scrollHeight;
  }

  function resetChatState() {
    chatByAlert.clear();
    currentChatAlertId = null;
    pendingUserTurnEl = null;
    lastTranscriptContextKey = null;
    lastSyncedAlertId = null;
    if (els.transcriptFeed) {
      els.transcriptFeed.querySelectorAll(".msg").forEach((el) => el.remove());
    }
    updateConvEmptyVisibility();
  }

  function appendMessage(role, author, text) {
    if (role === "tool") return null;
    if (els.convEmpty) els.convEmpty.classList.add("hidden");
    const div = document.createElement("div");
    div.className = `msg ${role}`;
    const raw = String(text ?? "");
    const display = role === "agent" ? normaliseSpoken(raw) : raw;
    if (role === "agent") div.dataset.raw = raw;
    div.innerHTML = (role === "tool" || role === "system")
      ? esc(display)
      : `<span class="msg-speaker">${esc(author)}:</span><span class="msg-body">${esc(display)}</span>`;
    els.transcriptFeed.appendChild(div);
    if (role === "user") pendingUserTurnEl = div;
    els.transcriptFeed.scrollTop = els.transcriptFeed.scrollHeight;
    return div;
  }

  function updateStreamingMessage(existingEl, role, author, text, finished) {
    if (!existingEl) existingEl = appendMessage(role, author, text);
    else {
      const body = existingEl.querySelector(".msg-body");
      if (role === "agent") {
        const raw = (existingEl.dataset.raw || "") + String(text ?? "");
        existingEl.dataset.raw = raw;
        body.textContent = normaliseSpoken(raw);
      } else {
        body.textContent = (body.textContent || "") + text;
      }
      if (role === "user") pendingUserTurnEl = existingEl;
      els.transcriptFeed.scrollTop = els.transcriptFeed.scrollHeight;
    }
    return finished ? null : existingEl;
  }

  async function apiPost(url, body = {}, timeoutMs = 15000) {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal: controller ? controller.signal : undefined,
      });
      let data = {};
      try {
        data = await res.json();
      } catch (_) {
        data = {};
      }
      if (!res.ok) {
        appendMessage("system", "Error", data.detail || res.statusText || "Request failed");
        return null;
      }
      if (data.state) renderState(data.state);
      return data;
    } catch (err) {
      const msg = err?.name === "AbortError" ? "Request timed out." : (err?.message || String(err));
      appendMessage("system", "Error", msg);
      return null;
    } finally {
      if (timer) clearTimeout(timer);
    }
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
      cancelled: "Cancelled",
      replaced: "Replaced",
      undone: "Undone (alert reopened)",
    };
    const key = String(status || "").toLowerCase();
    if (map[key]) return map[key];
    return String(status || "—").replaceAll("_", " ");
  }

  function formatCategory(cat) {
    return String(cat || "—").replaceAll("_", " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
  }

  function alertNumberBadge(alertId) {
    const match = /(\d+)$/.exec(String(alertId || ""));
    const num = match ? parseInt(match[1], 10) : null;
    return num != null && !Number.isNaN(num) ? `Alert ${num}` : String(alertId || "Alert");
  }

  function plainEnglishDesc(alert) {
    const catMap = {
      GAMBLING: "Gambling site",
      CRYPTO_EXCHANGE: "Crypto exchange",
      ONLINE_RETAIL: "Online retail",
      RESTAURANT: "Restaurant",
      GROCERY: "Grocery store",
      FUEL: "Fuel station",
    };
    const countryMap = {
      SG: "Singapore",
      IN: "India",
      US: "United States",
      AE: "UAE",
    };
    const cat = catMap[alert.merchant_category] || formatCategory(alert.merchant_category);
    const ctry = countryMap[alert.country] || alert.country || "Unknown";
    return `${cat} in ${ctry}`;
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
    const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const day = d.getUTCDate();
    const mon = months[d.getUTCMonth()];
    const hh = String(d.getUTCHours()).padStart(2, "0");
    const mm = String(d.getUTCMinutes()).padStart(2, "0");
    return `${day} ${mon}, ${hh}:${mm} UTC`;
  }

  function replyShortLabel(reply) {
    const r = String(reply || "").toLowerCase();
    if (r === "no_reply" || r === "no reply") return "No reply";
    if (r === "denied") return "Denied";
    if (r === "confirmed") return "Confirmed";
    if (r === "pending") return "Pending";
    return reply || "Pending";
  }

  function otherOpenAlertsCount(alert, openAlerts) {
    const inv = state?.investigated;
    if (inv?.alert?.alert_id === alert.alert_id && inv.other_open_alerts_count != null) {
      return inv.other_open_alerts_count;
    }
    return openAlerts.filter((o) => o.card_id === alert.card_id && o.alert_id !== alert.alert_id).length;
  }

  function updateHeroAlertLabel(alertObj, planObj = null) {
    if (!els.heroActiveAlert) return;
    if (planObj) {
      els.heroActiveAlert.textContent = `${alertNumberBadge(planObj.alert_id)} · ${formatPlanStatus(planObj.status, planObj.undone)}`;
      els.heroActiveAlert.classList.remove("hidden");
      return;
    }
    if (!alertObj) {
      els.heroActiveAlert.textContent = "";
      els.heroActiveAlert.classList.add("hidden");
      return;
    }
    els.heroActiveAlert.textContent = `${alertNumberBadge(alertObj.alert_id)} · ${fmtInr(alertObj.amount)}`;
    els.heroActiveAlert.classList.remove("hidden");
  }

  function processedAlertPill(alert, plan) {
    if (plan && plan.alert_id === alert.alert_id && !plan.undone) {
      const st = String(plan.status || "").toLowerCase();
      if (st === "done") return { text: "Completed", cls: "done" };
      if (st === "pending_approval") return { text: "Pending approval", cls: "pending" };
      if (st === "partial_manual_queue") return { text: "Manual queue", cls: "warn" };
      if (st === "rejected") return { text: "Rejected", cls: "warn" };
    }
    const statusMap = {
      contained: { text: "Completed", cls: "done" },
      closed: { text: "Completed", cls: "done" },
      escalated: { text: "Escalated", cls: "pending" },
    };
    return statusMap[String(alert.status || "").toLowerCase()] || { text: "Processed", cls: "done" };
  }

  function renderAlertQueue(queueAlerts, scrollMode = false, activePlan = null) {
    els.alertQueueList.innerHTML = queueAlerts.map((a) => {
      const sev = severityInfo(a);
      const rep = replyInfo(a.customer_reply);
      const isAct = a.alert_id === selectedAlertId;
      const isProcessed = a.status !== "open";
      const rules = a.rules_fired || [];
      const usual = usualCountryFor(a);
      const badgeText = alertNumberBadge(a.alert_id);
      const procPill = isProcessed ? processedAlertPill(a, activePlan) : null;
      const rightPill = procPill
        ? `<span class="status-pill ${procPill.cls}">${esc(procPill.text)}</span>`
        : `<span class="sev-pill ${sev.cls}">${sev.label}</span>`;

      if (!isAct) {
        return `<div class="alert-card${isProcessed ? " processed" : ""}" data-alert-id="${esc(a.alert_id)}" role="button" tabindex="0">
          <div class="alert-top">
            <span class="alert-badge">${esc(badgeText)}</span>
            ${rightPill}
          </div>
          <div class="alert-amt">${fmtInr(a.amount)}</div>
          <span class="reply-pill ${rep.cls}">${esc(rep.text)}</span>
        </div>`;
      }

      const otherCount = otherOpenAlertsCount(a, queueAlerts);
      return `<div class="alert-card active${isProcessed ? " processed" : ""}" data-alert-id="${esc(a.alert_id)}" role="button" tabindex="0">
        <div class="alert-top">
          <div class="alert-badge-group">
            <span class="alert-badge">${esc(badgeText)}</span>
            <span class="alert-card-id">${esc(a.card_id)}</span>
          </div>
          ${rightPill}
        </div>
        <div class="alert-amt">${fmtInr(a.amount)}</div>
        <div class="alert-desc">${esc(plainEnglishDesc(a))}</div>
        <div class="alert-details">
          <div class="why-flagged">
            <span class="why-label">Why flagged</span>
            <div class="why-chips">
              ${rules.map((r) => `<span class="rule-chip">${esc(ruleChipLabel(r))}</span>`).join("")}
            </div>
          </div>
          <div class="alert-facts-grid">
            <div class="fact-cell">
              <span class="fact-label">Where</span>
              <span class="fact-val">${esc(a.country)}, usually ${esc(usual)}</span>
            </div>
            <div class="fact-cell">
              <span class="fact-label">When</span>
              <span class="fact-val">${esc(formatTxTime(a.timestamp))}</span>
            </div>
            <div class="fact-cell">
              <span class="fact-label">Other open alerts</span>
              <span class="fact-val">${esc(otherCount)}</span>
            </div>
          </div>
          <div class="reply-strip ${rep.cls}">${esc(rep.text)}</div>
        </div>
      </div>`;
    }).join("");

    els.alertQueueList.querySelectorAll(".alert-card").forEach((card) => {
      const selectCard = () => {
        const id = card.dataset.alertId;
        if (!id || id === selectedAlertId) return;
        selectedAlertId = id;
        if (state) {
          renderState(state, { keepSelection: true, scrollModeOverride: "nearest" });
        }
      };
      card.addEventListener("click", selectCard);
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectCard();
        }
      });
    });

    if (scrollMode && selectedAlertId) {
      const activeEl = els.alertQueueList.querySelector(".alert-card.active");
      if (activeEl) {
        activeEl.scrollIntoView({
          block: scrollMode === "start" ? "start" : "nearest",
          behavior: "smooth",
        });
      }
    }
  }

  function stepLabel(stepName, assignee) {
    const map = {
      card_block: "Card blocked", block_card: "Card blocked",
      dispute_file: "Dispute filed", file_dispute: "Dispute filed",
      temp_refund: "Temporary refund", provisional_refund: "Temporary refund",
      issue_temporary_refund: "Refund issued",
      replacement_order: "Replacement ordered", order_replacement: "Replacement ordered",
      order_replacement_card: "Replacement ordered",
      customer_sms: "Customer informed", send_sms: "Customer informed",
      notify_customer: "Customer informed",
      case_open: "Case opened", open_case: "Case opened",
      assign_analyst: `Assign to ${assignee || "Sophia"}`,
      assign_case: `Assign to ${assignee || "Sophia"}`,
    };
    return map[stepName] || String(stepName || "").replaceAll("_", " ").replace(/^\w/, (c) => c.toUpperCase());
  }

  function systemLabel(sys) {
    const map = {
      card_system: "Card system",
      disputes_ledger: "Disputes",
      customer_messaging: "Notifications",
      case_system: "Cases",
      audit_log: "Audit log",
      alerts: "Alerts",
    };
    return map[sys] || String(sys || "").replaceAll("_", " ").replace(/^\w/, (c) => c.toUpperCase());
  }

  const TIMELINE_GHOST_HTML = `<div class="timeline-ghost" aria-hidden="true">
    <div class="tl-row ghost">
      <div class="tl-left">
        <div class="tl-title">Card blocked</div>
        <div class="tl-sub">Card system</div>
      </div>
      <span class="tl-status-chip pending">pending</span>
    </div>
    <div class="tl-row ghost">
      <div class="tl-left">
        <div class="tl-title">Dispute filed</div>
        <div class="tl-sub">Disputes</div>
      </div>
      <span class="tl-status-chip pending">pending</span>
    </div>
    <div class="tl-row ghost">
      <div class="tl-left">
        <div class="tl-title">Case opened</div>
        <div class="tl-sub">Cases</div>
      </div>
      <span class="tl-status-chip pending">pending</span>
    </div>
  </div>`;

  function renderTimeline(plan, canUndo) {
    const hasSteps = Boolean(plan && (plan.steps || []).length);
    if (els.timelineSubtitle) els.timelineSubtitle.classList.toggle("hidden", hasSteps);
    if (!hasSteps) {
      els.stepStrip.innerHTML = TIMELINE_GHOST_HTML;
      return;
    }
    const steps = plan.steps || [];
    els.stepStrip.innerHTML = steps.map((s) => {
      const st = String(s.status || "pending");
      const cls = st === "unreachable" ? "unreachable" : st;
      const dur = st === "done" && s.duration_ms != null ? ` · ${(s.duration_ms / 1000).toFixed(1)}s` : "";
      const chipText = st === "unreachable" ? "customer unreachable" : (st === "done" ? "done" : st.replaceAll("_", " "));
      return `<div class="tl-row ${esc(cls)}">
        <div class="tl-left">
          <div class="tl-title">${esc(stepLabel(s.step, plan.assignee))}</div>
          <div class="tl-sub">${esc(systemLabel(s.system))}${esc(dur)}</div>
        </div>
        <span class="tl-status-chip ${esc(cls)}">${esc(chipText)}</span>
      </div>`;
    }).join("");
  }

  function renderState(next, options = {}) {
    const { keepSelection = false, scrollModeOverride = null } = options;
    state = next;
    els.modelPill.textContent = next.model || "gemini-3.8-live";

    const allAlerts = next.alerts || [];
    const openAlerts = allAlerts.filter((a) => a.status === "open");
    const openIds = openAlerts.map((a) => a.alert_id);
    els.openCountPill.textContent = `${next.open_count ?? openAlerts.length} open`;

    if (els.latencyBadge) {
      const lat = next.latency || {};
      const p50Sec = lat.p50_ms != null ? `${(lat.p50_ms / 1000).toFixed(1)}s` : "--";
      els.latencyBadge.textContent = `Response time ${p50Sec}`;
      els.latencyBadge.title = `p50: ${lat.p50_ms ?? "--"} ms · p95: ${lat.p95_ms ?? "--"} ms`;
    }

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
    const isPlanPending = Boolean(
      plan && !plan.executed && !plan.undone && (plan.status === "proposed" || plan.status === "updated")
    );
    const newlyInvestigated = !keepSelection && Boolean(inv?.alert?.alert_id && inv.alert.alert_id !== lastInvestigatedAlertId);
    const newlyProposed = !keepSelection && Boolean(isPlanPending && plan?.confirmation_id && plan.confirmation_id !== lastProposedPlanCid);

    if (inv?.alert?.alert_id) lastInvestigatedAlertId = inv.alert.alert_id;
    if (isPlanPending && plan?.confirmation_id) lastProposedPlanCid = plan.confirmation_id;

    if (!keepSelection) {
      if (plan && plan.undone && plan.confirmation_id && plan.confirmation_id !== lastUndoneCid) {
        lastUndoneCid = plan.confirmation_id;
        if (openIds.includes(plan.alert_id)) {
          selectedAlertId = plan.alert_id;
        }
      } else if (!inv && !plan && lastBackendActiveId) {
        lastBackendActiveId = null;
        lastInvestigatedAlertId = null;
        lastProposedPlanCid = null;
        lastUndoneCid = null;
        lastTranscriptContextKey = null;
        selectedAlertId = openIds[0] || null;
      } else if (newlyProposed && openIds.includes(plan.alert_id)) {
        lastBackendActiveId = plan.alert_id;
        selectedAlertId = plan.alert_id;
      } else if (newlyInvestigated && openIds.includes(inv.alert.alert_id)) {
        lastBackendActiveId = inv.alert.alert_id;
        selectedAlertId = inv.alert.alert_id;
      } else if (backendActiveId && backendActiveId !== lastBackendActiveId) {
        lastBackendActiveId = backendActiveId;
        if (openIds.includes(backendActiveId)) {
          selectedAlertId = backendActiveId;
        }
      }

      if (selectedAlertId && !openIds.includes(selectedAlertId)) {
        const keepProcessedSelection = Boolean(
          plan &&
          plan.alert_id === selectedAlertId &&
          !plan.undone &&
          allAlerts.some((a) => a.alert_id === selectedAlertId)
        );
        if (!keepProcessedSelection) {
          const prevIdx = prevOpenIds.indexOf(selectedAlertId);
          const nextAfter = prevIdx >= 0
            ? prevOpenIds.slice(prevIdx + 1).find((id) => openIds.includes(id))
            : null;
          selectedAlertId = nextAfter || openIds[Math.min(Math.max(prevIdx, 0), openIds.length - 1)] || null;
        }
      }
      if (!selectedAlertId && openIds.length > 0) {
        selectedAlertId = openIds[0];
      }
    }

    const selectionChanged = selectedAlertId !== prevSelectedId;
    prevOpenIds = openIds;

    const queueAlerts = (selectedAlertId && !openIds.includes(selectedAlertId))
      ? allAlerts.filter((a) => a.status === "open" || a.alert_id === selectedAlertId)
      : openAlerts;
    const activePlan = (plan && plan.alert_id === selectedAlertId) ? plan : null;
    const activeInv = (inv?.alert?.alert_id === selectedAlertId) ? inv : null;

    if (selectedAlertId) {
      switchChatToAlert(selectedAlertId, {
        carryPendingUserTurn: Boolean(selectionChanged && (newlyInvestigated || newlyProposed)),
      });
      syncSelectedAlert(selectedAlertId);
    }

    const hasContext = Boolean((activeInv && activeInv.alert) || activePlan);
    const canUndo = Boolean(activePlan && activePlan.executed && !activePlan.undone);

    if (els.contextCard) {
      els.contextCard.classList.toggle("hidden", !hasContext);
      if (hasContext) {
        if (els.echoCard) els.echoCard.textContent = activeInv?.card_id || activePlan?.card_id || next.echo_card_id || "—";
        const echoAmtVal = activePlan?.amount ?? activeInv?.alert?.amount;
        if (els.echoAmount) els.echoAmount.textContent = echoAmtVal != null ? fmtInr(echoAmtVal) : (next.echo_amount || "—");
        if (els.echoConf) {
          els.echoConf.textContent = activePlan?.confirmation_id || "";
          els.echoConf.classList.toggle("hidden", !activePlan?.confirmation_id);
        }
        if (els.contextMeta) {
          if (activePlan) {
            els.contextMeta.innerHTML = `<strong>${esc(activePlan.alert_id)}</strong> · ${esc(formatVerdict(activePlan.verdict))} · ${esc(formatPlanStatus(activePlan.status, activePlan.undone))}`;
          } else if (activeInv?.alert) {
            els.contextMeta.innerHTML = `<strong>${esc(activeInv.alert.alert_id)}</strong> (${esc(activeInv.card_status)}) · ${activeInv.history_24h_count} tx in 24h · Suggested: <strong>${esc(formatVerdict(activeInv.suggested_verdict))}</strong>`;
          }
        }
      }
    }

    const modalPlanKey = plan
      ? `${plan.confirmation_id}:${plan.status}:${plan.executed ? 1 : 0}:${plan.undone ? 1 : 0}`
      : null;
    if (modalPlanKey !== lastModalPlanKey) {
      closeConfirmModal(false);
      dismissedModalPlanKey = null;
      lastModalPlanKey = modalPlanKey;
    }

    pendingAction = isPlanPending ? plan : null;
    const showConfirmModal = Boolean(isPlanPending && modalPlanKey !== dismissedModalPlanKey);
    if (els.confirmModalBackdrop) els.confirmModalBackdrop.classList.toggle("hidden", !showConfirmModal);
    els.readbackCard.classList.toggle("hidden", !showConfirmModal);
    els.btnConfirm.classList.toggle("hidden", !isPlanPending);
    els.btnChangeToggle.classList.toggle("hidden", !isPlanPending);
    if (els.btnCancel) els.btnCancel.classList.toggle("hidden", !isPlanPending);
    els.btnUndo.classList.toggle("hidden", !canUndo);

    if (isPlanPending) {
      if (els.rbAlertId) els.rbAlertId.textContent = alertNumberBadge(plan.alert_id);
      els.rbCardId.textContent = plan.card_id || next.echo_card_id || "—";
      els.rbAmount.textContent = plan.amount != null
        ? fmtInr(plan.amount)
        : (plan.echo_amount ? formatStepText(plan.echo_amount) : (next.echo_amount ? formatStepText(next.echo_amount) : "—"));
      els.rbVerdict.textContent = formatVerdict(plan.verdict);

      const rbSteps = plan.steps || [];
      const hasOpenCase = rbSteps.some((s) => s.step === "open_case" || s.step === "case_open");
      if (els.rbAssigneeSep) els.rbAssigneeSep.classList.toggle("hidden", !hasOpenCase);
      if (els.rbAssigneeWrap) els.rbAssigneeWrap.classList.toggle("hidden", !hasOpenCase);
      if (hasOpenCase && els.rbAssignee) els.rbAssignee.textContent = plan.assignee || "Sophia";

      els.rbSteps.innerHTML = rbSteps
        .map((s) => `<li>${esc(formatStepText(s.label || stepLabel(s.step, plan.assignee)))}</li>`)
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
      els.changeVerdict.value = plan.verdict;
      els.changeAssignee.value = plan.assignee || "Sophia";
      setOrb("confirm", 'Awaiting "confirm" (or say a change)');
    } else {
      closeConfirmModal(false);
      pendingAction = null;
      if (hasContext) {
        if (micActive) {
          setOrb("listening", "Listening — speak naturally");
        } else if (els.orbWrap.dataset.state === "confirm") {
          setOrb("idle", "Tap the mic to talk with Cipher");
        }
      } else if (!micActive && els.orbWrap.dataset.state === "confirm") {
        setOrb("idle", "Tap the mic to talk with Cipher");
      }
    }

    if (activePlan) {
      const ctxKey = `plan:${activePlan.confirmation_id}:${activePlan.verdict}:${activePlan.status}:${activePlan.undone ? 1 : 0}`;
      if (ctxKey !== lastTranscriptContextKey) {
        lastTranscriptContextKey = ctxKey;
        appendMessage(
          "system",
          "Status",
          `${alertNumberBadge(activePlan.alert_id)}: verdict is ${formatVerdict(activePlan.verdict)} — ${formatPlanStatus(activePlan.status, activePlan.undone)}.`
        );
      }
    } else if (activeInv?.alert) {
      const ctxKey = `inv:${activeInv.alert.alert_id}:${activeInv.suggested_verdict}:${activeInv.customer_reply}`;
      if (ctxKey !== lastTranscriptContextKey) {
        lastTranscriptContextKey = ctxKey;
        appendMessage(
          "system",
          "Status",
          `Investigating ${alertNumberBadge(activeInv.alert.alert_id)}: my suggestion: ${formatVerdict(activeInv.suggested_verdict)} — ${replyShortLabel(activeInv.customer_reply)}.`
        );
      }
    }

    renderTimeline(activePlan, canUndo);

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

    updateHeroAlertLabel(
      queueAlerts.find((a) => a.alert_id === selectedAlertId) || null,
      activePlan
    );
    const scrollMode = scrollModeOverride || ((newlyInvestigated || newlyProposed) ? "start" : (selectionChanged ? "nearest" : false));
    renderAlertQueue(queueAlerts, scrollMode, activePlan);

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
    if (!bootReady && bootPromise) {
      return bootPromise.then(() => ensureSocket());
    }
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
      let wasOpen = false;
      setOrb("idle", micActive && reconnectAttempts > 0 ? "Reconnecting..." : "Tap the mic to talk with Cipher");

      socket.onopen = () => {
        wsPromise = null;
        settled = true;
        wasOpen = true;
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
        if (selectedAlertId) {
          lastSyncedAlertId = null;
          syncSelectedAlert(selectedAlertId);
        }
        resolve(socket);
      };
      socket.onerror = () => {
        wsPromise = null;
        if (wasOpen && els.confirmModalBackdrop && !els.confirmModalBackdrop.classList.contains("hidden")) {
          closeConfirmModal(true);
        }
        if (!micActive && wasOpen) {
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
        if (wasOpen && els.confirmModalBackdrop && !els.confirmModalBackdrop.classList.contains("hidden")) {
          closeConfirmModal(true);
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
            setOrb("idle", wasOpen ? "Disconnected - tap mic to reconnect" : "Tap the mic to talk with Cipher");
          }
        } else {
          setOrb("idle", wasOpen ? "Disconnected - tap mic to reconnect" : "Tap the mic to talk with Cipher");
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
          pendingUserTurnEl = null;
          activeAgentMsgEl = updateStreamingMessage(activeAgentMsgEl, "agent", "Cipher", msg.text, msg.finished);
        } else if (msg.type === "tool_event") {
          const detail = msg.detail ? ` (${msg.detail})` : "";
          if (msg.kind === "response") appendMessage("tool", "Tool", `${msg.name}${detail}`);
        } else if (msg.type === "interrupted") {
          clearPlaybackQueue();
          activeAgentMsgEl = null;
          setOrb(micActive ? "listening" : "idle", micActive ? "Listening (barge-in)" : "Interrupted");
        } else if (msg.type === "cancelled") {
          handleCancelled(msg);
        } else if (msg.type === "turn_complete") {
          activeAgentMsgEl = null;
          activeUserMsgEl = null;
          pendingUserTurnEl = null;
          const awaiting = state?.latest_plan && !state.latest_plan.executed && ["proposed", "updated"].includes(state.latest_plan.status);
          if (awaiting) setOrb("confirm", 'Awaiting "confirm" (or say a change)');
          else setOrb(micActive ? "listening" : "idle", micActive ? "Listening — speak naturally" : "Tap the mic to talk with Cipher");
        } else if (msg.type === "error") {
          const isNoKeyNotice = typeof msg.message === "string" && msg.message.includes("GOOGLE_API_KEY is not set");
          if (!isNoKeyNotice && (pendingAction || (els.confirmModalBackdrop && !els.confirmModalBackdrop.classList.contains("hidden")))) {
            closeConfirmModal(true);
            setOrb(micActive ? "listening" : "idle", micActive ? "Listening — speak naturally" : "Tap the mic to talk with Cipher");
          }
          if (msg.message && msg.message !== "Live session ended") {
            appendMessage("system", "Live Voice", msg.message);
          }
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
      socket.send(JSON.stringify({
        type: "text",
        text: clean,
        selected_alert_id: selectedAlertId,
      }));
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

  if (els.textForm && els.textInput) {
    els.textForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = els.textInput.value.trim();
      if (!text) return;
      els.textInput.value = "";
      await sendTextTurn(text);
    });
  }

  if (els.starterChips) {
    els.starterChips.querySelectorAll(".starter-chip").forEach((chip) => {
      chip.addEventListener("click", () => sendTextTurn(chip.dataset.prompt));
    });
  }

  if (els.langChips) {
    els.langChips.querySelectorAll(".lang-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        els.langChips.querySelectorAll(".lang-chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        selectedLang = chip.dataset.lang;
      });
    });
  }

  els.btnConfirm.addEventListener("click", async () => {
    const cid = pendingAction?.confirmation_id || state?.latest_plan?.confirmation_id;
    if (!cid) {
      closeConfirmModal(true);
      return;
    }
    els.btnConfirm.disabled = true;
    if (els.btnCancel) els.btnCancel.disabled = true;
    try {
      const res = await apiPost("/api/confirm", {
        confirmation_id: cid,
        transcript_snippet: "Confirmed via console button",
      });
      closeConfirmModal(true);
      if (!res) {
        setOrb(micActive ? "listening" : "idle", micActive ? "Listening — speak naturally" : "Tap the mic to talk with Cipher");
        refreshState().catch(() => {});
      }
    } finally {
      els.btnConfirm.disabled = false;
      if (els.btnCancel) els.btnCancel.disabled = false;
    }
  });

  if (els.btnCancel) {
    els.btnCancel.addEventListener("click", () => {
      cancelPendingActionFromConsole("Cancelled via Cancel button");
    });
  }

  els.btnChangeToggle.addEventListener("click", () => els.changeDrawer.classList.toggle("hidden"));
  els.btnChangeApply.addEventListener("click", async () => {
    const cid = pendingAction?.confirmation_id || state?.latest_plan?.confirmation_id;
    if (!cid) {
      closeConfirmModal(true);
      return;
    }
    const res = await apiPost("/api/change", {
      confirmation_id: cid,
      verdict: els.changeVerdict.value,
      assignee: els.changeAssignee.value.trim() || "Sophia",
      reason: els.changeReason.value.trim(),
    });
    els.changeDrawer.classList.add("hidden");
    if (!res) {
      closeConfirmModal(true);
      refreshState().catch(() => {});
    }
  });

  const handleUndo = () => {
    apiPost("/api/undo", { confirmation_id: state?.latest_plan?.confirmation_id, transcript_snippet: "Undo via console button" });
  };
  els.btnUndo.addEventListener("click", handleUndo);

  els.btnInspector.addEventListener("click", () => els.inspectorBackdrop.classList.remove("hidden"));
  els.btnInspectorClose.addEventListener("click", () => els.inspectorBackdrop.classList.add("hidden"));
  els.inspectorBackdrop.addEventListener("click", (e) => {
    if (e.target === els.inspectorBackdrop) els.inspectorBackdrop.classList.add("hidden");
  });
  if (els.confirmModalBackdrop) {
    els.confirmModalBackdrop.addEventListener("click", (e) => {
      if (e.target === els.confirmModalBackdrop) {
        cancelPendingActionFromConsole("Cancelled via backdrop click");
      }
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && els.confirmModalBackdrop && !els.confirmModalBackdrop.classList.contains("hidden")) {
      cancelPendingActionFromConsole("Cancelled via Escape key");
    }
  });
  els.drawerTabs.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      els.drawerTabs.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      ["audit", "approvals", "queue"].forEach((name) => {
        document.getElementById(`pane-${name}`)?.classList.toggle("hidden", name !== tab.dataset.tab);
      });
    });
  });

  if (els.headerDate) {
    els.headerDate.textContent = new Date().toLocaleDateString("en-IN", {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  }
  async function startFreshSession() {
    resetChatState();
    selectedAlertId = null;
    prevOpenIds = [];
    lastBackendActiveId = null;
    lastInvestigatedAlertId = null;
    lastProposedPlanCid = null;
    lastUndoneCid = null;
    pendingAction = null;
    lastModalPlanKey = null;
    dismissedModalPlanKey = null;

    try {
      const res = await fetch("/api/reset", { method: "POST" });
      if (res.ok) {
        const data = await res.json();
        if (data?.state) {
          renderState(data.state);
          return;
        }
      }
    } catch (_) {}

    await refreshState().catch(() => {});
  }

  checkMediaSupport();
  bootPromise = startFreshSession().finally(() => {
    bootReady = true;
  });
  bootPromise.then(() => ensureSocket().catch(() => {}));
})();

