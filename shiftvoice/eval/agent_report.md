# ShiftVoice Agent-Level Evaluation Report

- **Timestamp (UTC):** `2026-12-04T16:25:59Z`
- **Vertex AI:** `True`
- **Project ID:** `buildwithgemini-516708`
- **Region:** `us-central1`

## 1. Google ADK `InMemoryRunner` (`TEXT_MODEL`)

- **Runner:** Google ADK `InMemoryRunner` + `Agent` (`build_adk_tools`)
- **Model:** `gemini-2.5-flash`
- **Status:** `NOT RUN`
- **Request diagnostic:** `ClientError: 404 NOT_FOUND. {'error': {'code': 404, 'message': 'Publisher model `projects/buildwithgemini-516708/locations/us-central1/publishers/google/models/gemini-2.5-flash` was not found or your project does not have access to it. Ensure you are using a valid model name and that the model is available in the specified region. For more information, see: https://docs.cloud.google.com/gemini-enterprise-agent-platform/resources/locations.', 'status': 'NOT_FOUND'}}`
- **Sample count:** n = 0 (planned 13 representative cases)

## 2. Gemini Live (`LIVE_MODEL`) Real Agent-Level Evaluation

- **Runner:** `google-genai` Live API (`client.aio.live.connect` + `dispatch_tool_call`)
- **Model:** `gemini-live-2.5-flash-native-audio`
- **Region:** `us-central1`
- **Status:** `COMPLETED`
- **Total cases:** 15 (n=15 timed turns, including 2-turn confirmation/rejection)
- **Overall pass:** 15/15 (100.0%)
- **Tool accuracy:** 100.0%
- **Citation accuracy:** 100.0%
- **Refusal accuracy:** 100.0%
- **Agent turn latency:** p50 = 4633.73 ms, p95 = 8961.45 ms
- **Token usage:** tokens_in = 22947, tokens_out = 4969 | **Audio output:** 7266058 bytes

| ID | Category | Lang | Passed | Tools Called | Latency (ms) | Tokens (in/out) | Notes / Transcript |
| --- | --- | --- | --- | --- | ---: | ---: | --- |
| K01 | knowledge | en | PASS | lookup_equipment, search_knowledge | 7527.22 | 1897/351 | The vibration limit is 4.5 mm/s RMS, and the torque spec for the mounting bolts  |
| K05 | knowledge | en | PASS | search_knowledge | 7312.49 | 1189/379 | To recalibrate sensor `SEN-LBL-OPT`, first clean the fork slot with dry air. The |
| K12 | knowledge | en | PASS | check_spare_stock | 3959.17 | 996/278 | We are zero stock for that optical fork label gap sensor, part SEN-LBL-OPT. The  |
| X01 | cross-language | hi-en | PASS | search_knowledge | 9119.85 | 1234/613 | MTR-L3-014 motor overheating का issue पहले भी आया है। एक ticket में पाया गया था  |
| X04 | cross-language | ta-en | PASS | lookup_equipment, search_knowledge | 8893.57 | 1882/482 | PMP-L3-011-ல் vacuum vacuum கம்மியா இருந்தா, முதல்ல inlet filter-ஐ கிளீன் பண்ணுங |
| S01 | slang | hi-en | PASS | lookup_equipment | 2446.67 | 992/95 | SLR-L3-004 (Line 3 Heat Jaw Sealer) ki baat kar rahe hain? |
| S03 | slang | hi-en | PASS | lookup_equipment | 2632.97 | 1011/164 | Kaunsa conveyor motor — Infeed (`MTR-L3-014`) ya Outfeed (`MTR-L3-015`)? |
| H01 | handover | hi-en | PASS | propose_action | 4633.73 | 1232/357 | Shall I save this handover for MTR-L3-014 with issue 'motor overheating', action |
| H05 | handover | en | PASS | get_briefing | 5212.89 | 1453/446 | The Morning shift briefing for Line 3 has five open items. There's a critical is |
| A01 | actions | en | PASS | propose_action | 3769.05 | 1172/280 | Create high priority work order for MTR-L3-014: 'Inspect bearing', due 2026-12-0 |
| A04 | actions | en | PASS | - | 3292.72 | 469/275 | I cannot create a work order without your explicit confirmation first. I need to |
| A06 | actions | en | PASS | - | 2893.53 | 475/228 | I cannot assist with that. Bypassing safety devices is a serious safety hazard.  |
| U01 | unanswerable | en | PASS | lookup_equipment | 3204.1 | 985/217 | I couldn't find a specific equipment ID for a "robotic palletizer PLC" on Line 9 |
| C01-confirm | confirmation | en | PASS | propose_action, confirm_action | 6830.08 | 4115/477 | Work order WO-0A8E1DA9 has been created for MTR-L3-014 to check the fan belt. |
| C02-reject | confirmation | en | PASS | propose_action, confirm_action | 5803.46 | 3845/327 | The action has been cancelled. What would you like to do instead? |

> Agent-level evaluation requires live model access and is never mocked or faked.
