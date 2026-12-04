# ShiftVoice — Judge Demo Script (90–120 Seconds)

**Target URL:** `https://shiftvoice-929502934701.us-central1.run.app` (or `http://localhost:8080`)  
**Browser:** Chrome (for `AudioWorklet` + WebSocket support; use headphones in noisy rooms to prevent speaker-to-mic feedback)

> **Pre-Demo Note (Verified Code Reality):**
> Until P0-2 fixes are applied, select **Phase: BRIEF** in the dropdown before clicking **Start Briefing**, and note that the **Handover Record (Live)** panel updates on `propose_action` only if `handover_draft` is at top level (the **Action & Audit Log** and **Confirm** card show the full live payload).

---

## 0:00–0:15 — Setup & Problem Hook
1. Open the app in Chrome.
2. Click **Connect** -> wait for green **Connected** pill -> click **Start Mic**.
3. Toggle **Noise Filter: RNNOISE** and set **Phase: CAPTURE**.
4. **Say to judges:**  
   *"On a noisy packaging line, technicians don't stop to type 6-field English forms—they speak Hinglish or Tanglish hands-free. Watch ShiftVoice turn messy shop-floor speech into a gated, auditable handover."*

---

## 0:15–0:45 — Act 1: Hinglish Capture, Ambiguity & Barge-In
1. **Speak (Hinglish):**  
   *"Line 3 ka conveyor motor garam ho raha tha, maine bolt tight kiya, 08:00 baje vibration dobara check karna."*
2. **Point to UI:**
   - **Live Transcript** transcribes the Hinglish utterance.
   - **Understood As** shows `lookup_equipment("conveyor motor")` returning 2 candidates (`MTR-L3-014` Infeed vs `MTR-L3-015` Outfeed).
   - Agent asks which motor and who the owner is.
3. **Speak:** *"MTR-L3-014, owner Ramesh."*
4. Agent calls `propose_action(log_handover)` -> Phase pill flips to **CONFIRM**, and the yellow **Action Confirmation Required** card displays the plain-language read-back (60s TTL, SHA-256 hash).
5. **Barge-In Moment:** While the agent is speaking the read-back, interrupt mid-sentence:  
   *"Haan, confirm karo."*  
   - **Point to UI:** Agent audio stops immediately, footer **Interruptions** increments to `1`, and **Action & Audit Log** logs `confirm_action` -> `log_handover` executed.

---

## 0:45–1:15 — Act 2: Cross-Language Safety-First Briefing (Tanglish)
1. Switch **Listener: Tanglish** and **Phase: BRIEF** in the top bar.
2. Click **Start Briefing**.
3. **Point to UI & Audio:**
   - Agent calls `get_briefing(area="Line 3", shift="Morning")` and speaks the summary in **Tanglish**, leading with critical safety risks first.
   - **Briefing Items** highlights `LBL-L3-002` in red: *Optical label gap sensor `SEN-LBL-OPT` bypassed in manual jog (stock: 0)* (`handovers.jsonl#HND-201`).

---

## 1:15–1:50 — Act 3: Cited Troubleshooting & Live Knowledge Write-Back
1. Set **Phase: QUERY** (or continue after `confirm_action` auto-transitions to `QUERY`).
2. **Speak:** *"MTR-L3-014 overheating ka past ticket aur manual mein kya fix hai?"*
   - **Point to UI:** **Sources & Citations** shows `MTR-01.md#S1.2` and `tickets.jsonl#TKT-101`.
3. **Speak:** *"Maine bearing grease kar diya aur alignment fix ho gaya, isse knowledge base mein save karo."*
   - Agent calls `propose_action(save_knowledge_entry)` -> click **YES — Confirm** (or confirm by voice).
4. **Immediately re-query:** *"MTR-L3-014 alignment fix kaise kiya tha?"*
   - **Point to UI:** **Sources & Citations** now includes the newly indexed `knowledge_base#KB-...` entry.

---

## 1:50–2:00 — Closer (Metrics & Cost)
- Point to the bottom footer bar:
  *"Live turn latency (`p50`/`p95`), noise filter overhead, barge-in interruptions, and token cost per shift—all running live on Vertex AI Gemini Live and Cloud Run."*
