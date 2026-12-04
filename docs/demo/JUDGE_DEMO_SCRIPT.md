# ShiftVoice — Judge Demo Script (75–90 Seconds)

**Live Cloud Run URL:** `https://shiftvoice-929502934701.us-central1.run.app` (or `http://localhost:8080`)  
**Browser:** Chrome (with headphones recommended in noisy rooms to prevent speaker-to-mic bleed)

---

## 0:00–0:15 — Setup & Problem Hook
1. Open the live URL in Chrome.
2. Click **Connect** -> wait for green **Connected** pill -> click **Start Mic**.
3. Toggle **Noise Filter** (UI displays truthful backend: `ON (spectral-gate)`) and set **Phase: CAPTURE**.
4. **Say to judges:**  
   *"On a noisy packaging line, technicians don't type 6-field English forms—they speak Hinglish or Tanglish hands-free. Watch ShiftVoice turn shop-floor speech into a gated, auditable handover."*

---

## 0:15–0:42 — Act 1: Hinglish Capture, Ambiguity, Barge-In & Gated Write
1. **Speak (Hinglish):**  
   *"Line 3 ka conveyor motor garam ho raha tha, maine bolt tight kiya, 08:00 baje vibration dobara check karna."*
2. **Point to UI:**
   - **Live Transcript** shows the Hinglish utterance.
   - **Understood As** shows `lookup_equipment("conveyor motor")` returning 2 candidates (`MTR-L3-014` Infeed vs `MTR-L3-015` Outfeed).
   - **Handover Record (Live)** begins populating as fields are captured.
3. **Speak:** *"MTR-L3-014, owner Ramesh."*
4. Agent calls `propose_action(log_handover)` -> Phase pill flips to **CONFIRM**, and the **Action Confirmation Required** card shows the plain-language read-back (120s server-side TTL, SHA-256 `args_hash`).
5. **Barge-In Moment:** Interrupt mid-sentence while the agent reads back:  
   *"Haan, confirm karo."*  
   - **Point to UI:** Queued audio flushes immediately (**Audio Flush** ms updates), **Interruptions** increments to `1`, **Handover Record (Live)** shows all 6 persisted fields, and **Action & Audit Log** records `confirm_action` -> `log_handover`.

---

## 0:42–1:05 — Act 2: Cross-Language Safety-First Briefing (Tanglish)
1. Switch **Listener: Tanglish** and click **Start Briefing** (automatically calls `POST /api/phase` with `BRIEF` + `session_id` + `listener_lang`).
2. **Point to UI & Audio:**
   - Agent calls `get_briefing(area="Line 3", shift="Morning")` and speaks the summary in **Tanglish**, leading with critical safety risks first.
   - **Briefing Items** sorts critical/high items first and highlights `LBL-L3-002` in red: *Optical label gap sensor `SEN-LBL-OPT` bypassed in manual jog (stock: 0)* (`handovers.jsonl#HND-201`).

---

## 1:05–1:25 — Act 3: Cited Cross-Language Q&A & Live Metrics
1. **Speak:** *"MTR-L3-014 overheating ka past ticket aur manual mein kya fix hai?"*
   - **Point to UI:** **Sources & Citations** shows `MTR-01.md#S1.2` and `tickets.jsonl#TKT-101` retrieved from the 3072-dim `gemini-embedding-001` index.
2. **Closer (Footer Metrics):**
   - Point to the bottom footer: live **Last Latency / p50 / p95**, **Audio Flush**, **Noise Overhead**, **Interruptions**, **Tokens (In / Out)**, and **Est. Cost**.
