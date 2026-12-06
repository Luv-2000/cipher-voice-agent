# Cipher — Voice-First Fraud Operations Agent

Cipher is a voice-first fraud operations agent for bank fraud analysts (**PS 02: Voice-Driven Agentic Workflow Automation**). Fraud rules flag transactions; the human analyst (**John**) speaks in **Hinglish**, **English**, or **Marathi**, and Cipher investigates, proposes a plan, reads back the exact Card ID and INR amount, acts across five simulated systems **only after spoken `"confirm"`** (or senior approver **Sophia**'s approval for out-of-policy cases), and supports full **Undo**.

All alerts, 24h card histories, and the 5 connected systems are synthetic/simulated.

---

## Quickstart (Local)

1. **Configure `.env`:**
   ```bash
   cp .env.example .env
   # Set GOOGLE_API_KEY in .env (CIPHER_LIVE_MODEL=gemini-3.8-live)
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Run the Voice Agent Console:**
   ```bash
   python -m cipher.server
   ```
   Open **http://localhost:8000**, tap the orb, and speak (e.g., *"Is top alert ka kya scene hai?"* → *"Theek hai, stolen card"* → *"confirm"* → *"undo"*).

4. **Run Tests & 30-Scenario Evaluation:**
   ```bash
   pytest -v
   python scripts/evaluate_scenarios.py
   python scripts/evaluate_scenarios.py --live   # includes live Hinglish/English/Marathi voice probe
   ```

---

## Cloud Run Deployment

```bash
gcloud run deploy cipher-voice-agent \
  --source . \
  --project project-3105aabb-591e-4179-8fe \
  --region us-central1 \
  --allow-unauthenticated \
  --min-instances=1 \
  --max-instances=1 \
  --session-affinity \
  --timeout=3600 \
  --set-env-vars GOOGLE_GENAI_USE_VERTEXAI=FALSE,CIPHER_LIVE_MODEL=gemini-3.8-live,CIPHER_TEXT_MODEL=gemini-3.5-flash-lite,CIPHER_SUMMARY_MODEL=gemini-3.5-flash-lite,CIPHER_VOICE_NAME=Zephyr,CIPHER_SPEECH_LANGUAGE=en-IN \
  --set-secrets GOOGLE_API_KEY=CIPHER_GOOGLE_API_KEY:latest
```

---

## Vertex AI Agent Engine & Gemini Enterprise

1. Set `GOOGLE_GENAI_USE_VERTEXAI=TRUE` with your GCP project & region.
2. Deploy the ADK root agent (`agents/cipher_agent`):
   ```bash
   adk deploy agent_engine \
     --project project-3105aabb-591e-4179-8fe \
     --region us-central1 \
     agents/cipher_agent
   ```
3. In **Gemini Enterprise**, register via **Custom agent via Agent Runtime** using the deployed resource path:
   `projects/project-3105aabb-591e-4179-8fe/locations/us-central1/reasoningEngines/<RESOURCE_ID>`
