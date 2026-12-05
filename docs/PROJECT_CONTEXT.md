# Cipher — Project Context (Part 0)

## 1. Product & Hackathon Goal
- **Product:** **Cipher** is a voice-first fraud operations agent for bank fraud analysts. The analyst only talks; Cipher listens, investigates, proposes a plan, reads it back, acts across five simulated systems after a spoken `"confirm"`, and confirms by voice in **Hinglish** (plus one stretch Indian regional language, Marathi, if time allows).
- **Core rule:** Rules flag transactions; **the analyst makes the call**. Cipher reads freely, writes **only** after a spoken `"confirm"` (or Sophia's approval for out-of-policy cases), and **never declares fraud itself**.
- **Hackathon:** *Build with Gemini* (YourStory + Google Cloud + Hack2skill), **PS 02: Voice-Driven Agentic Workflow Automation**. Deadline: **6 Dec 2026, 11:59 PM IST**. GCP Project: `project-3105aabb-591e-4179-8fe` (~$100 credits).
- **Users:** **John** (logged-in fraud analyst) and **Sophia** (senior approver). All data is synthetic and all five connected systems are simulated.

## 2. Scope & Stack (from Official Docs & Reference Engine)
- **Voice & Agent Runtime:** Python **Google ADK** (`google-adk`) using `runner.run_live()` with `LiveRequestQueue` for bidirectional native audio (`gemini-2.5-flash-native-audio-preview-12-2025` on Google AI Studio; `gemini-live-2.5-flash-native-audio` on Vertex AI), supporting natural barge-in and Hinglish/regional speech.
- **Text Case Summaries:** `write_case_summary` uses a standard Gemini text model (not Live) to summarize the alert, 24h history, and customer reply for Sophia, with a deterministic template fallback on API failure.
- **Analyst Console:** FastAPI + WebSocket + browser mic/speaker (`PORT` env var) matching the deck wireframe: header (`Cipher`, live latency p50/p95 badge, Audit log button, `John, Analyst`), 3 columns (Alert queue, Conversation with Cipher + Hinglish/language chip + Confirm/Change fallback buttons, Workflow timeline with Undo), on-screen card ID & amount echo, Sophia's approvals panel, Manual queue panel, Audit log panel, and synthetic-data footer.
- **Cloud & Enterprise Integration:** Cloud Run (console + backend), Vertex AI Agent Engine (`adk deploy agent_engine`), and Gemini Enterprise registration (`Custom agent via Agent Runtime` using `projects/PROJECT_ID/locations/LOCATION/reasoningEngines/RESOURCE_ID`). Note: `agent-starter-pack` (`GoogleCloudPlatform/agent-starter-pack`) provides reference templates for ADK live + Agent Engine.

## 3. Agent Roles & Verdicts
Implemented as a root voice agent with three modular tool groups (Investigator, Policy Guard, Executor):
1. **Investigator (read-only):** Fetches the flagged alert, card's 24-hour transaction history, other open alerts on the card, and customer reply; speaks a concise summary and a **suggested** verdict.
2. **Policy Guard:** Checks policy limits (amount threshold, replacement-card rules, approver rules). Blocks out-of-policy execution and routes a `pending_approval` case to **Sophia**.
3. **Executor:** `propose_plan(alert_id, verdict)` returns steps + `confirmation_id` with zero side effects; `execute_plan(confirmation_id)` executes steps with retries, clean stop on failure, and full **Undo**.

**Three Verdicts:**
- `stolen_card` (per-card containment): block card → file dispute → temporary refund → order replacement card → SMS customer → open case for Sophia with written summary → audit log.
- `risky_but_genuine` (escalate): add card to watchlist → add note → send to Sophia with written summary (no block, no replacement, no refund).
- `false_alarm` (per-transaction): close alert with reason → unblock card if blocked → inform customer by SMS.

## 4. Safeguards & Exception Routing (Enforced in Code)
- **Confirmation gating & idempotency:** `execute_plan` rejects any unconfirmed `confirmation_id`; idempotency keys prevent a repeated `"confirm"` from executing twice.
- **Read-back + on-screen echo:** Cipher always reads back card ID, amount, and full plan by voice and echoes card ID + amount on screen before any write.
- **Append-only audit log:** Records who, when, why, before/after state, transcript snippet, `confirmation_id`, and `approver` (`John` or `Sophia`).
- **Undo:** Every completed step has a reverse action (`unblock`, `reverse_refund`, `cancel_dispute`, `cancel_replacement`, `close_case`), each logged.
- **Six routed exceptions:** (1) card already blocked → skip step; (2) case already open → link existing case; (3) customer unreachable (`no_reply` or SMS failure) → flag & escalate; (4) simulated system down (failure-injection switch) → stop cleanly and move remaining steps to Manual Queue; (5) unclear speech/noise → read back card ID & amount for correction; (6) out-of-policy / over-limit → create `pending_approval` case for Sophia (Approve/Reject buttons execute via `execute_plan` with `approver="Sophia"`).

## 5. Data Shape (Matched to `engine-reference`)
Aligned with `engine-reference/fraud-service` (`Transaction`, `Alert`, four `FraudRule` classes, and `TransactionFactory`):
- **Rule names (exact):** `HIGH_AMOUNT` (`amount > 50,000` INR), `VELOCITY` (`> 10` tx on a card in `60 s`), `COUNTRY_CHANGE` (country differs from previous tx within `30 min`), `HIGH_RISK_MERCHANT` (`GAMBLING`, `CRYPTO_EXCHANGE`).
- **Card & Transaction fields:** `card_id` (`CARD-10001` etc.), `amount` (INR, normal `100–5,000`, high `100,000–500,000`), `currency` (`"INR"`), `merchant_category` (`GROCERY`, `FUEL`, `RESTAURANT`, `ONLINE_RETAIL`, `GAMBLING`, `CRYPTO_EXCHANGE`), `country` (`IN`, `US`, `SG`, `AE`), `timestamp` (UTC ISO-8601).
- **Alert fields:** `alert_id`, `transaction_id`, `card_id`, `amount`, `merchant_category`, `country`, `timestamp`, `rules_fired` (list of 1–4 real rule names), `rule_reasons`, `customer_reply` (`confirmed` / `denied` / `no_reply` / `pending` — evidence only), plus ~24h card history and multi-alert cards.
- **Queue sorting (fixed, no voice re-sort):** Descending by `len(rules_fired)`, then descending by `amount`.
