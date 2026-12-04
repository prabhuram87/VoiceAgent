# ShiftVoice Agent-Level Evaluation Report

- **Timestamp (UTC):** `2026-12-04T16:55:54Z`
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
- **Total cases:** 15 (n=14 timed turns, including 2-turn confirmation/rejection)
- **Overall pass:** 13/15 (86.7%)
- **Tool accuracy:** 83.3%
- **Citation accuracy:** 100.0%
- **Refusal accuracy:** 100.0%
- **Agent turn latency:** p50 = 4586.28 ms, p95 = 7828.35 ms
- **Token usage:** tokens_in = 19945, tokens_out = 4470 | **Audio output:** 6602144 bytes

| ID | Category | Lang | Passed | Tools Called | Latency (ms) | Tokens (in/out) | Notes / Transcript |
| --- | --- | --- | --- | --- | ---: | ---: | --- |
| K01 | knowledge | en | PASS | search_knowledge | 7429.7 | 1326/400 | The vibration limit is 4.5 mm/s RMS, and the torque specification for the mounti |
| K05 | knowledge | en | PASS | search_knowledge | 6727.49 | 1257/253 | Clean the fork slot with dry air. Then, press the TEACH button for 2 seconds on  |
| K12 | knowledge | en | PASS | check_spare_stock | 3510.81 | 1064/238 | Stock for Optical Fork Label Gap Sensor (SEN-LBL-OPT) is 0 units, located in bin |
| X01 | cross-language | hi-en | FAIL | - | 0.0 | 0/0 | TimeoutError:  |
| X04 | cross-language | ta-en | PASS | search_knowledge | 8021.58 | 1301/472 | PMP-L3-011-ல் vacuum vacuum குறையும்போது, முதல்ல `FLT-VAC-12` inlet filter-ஐ cle |
| S01 | slang | hi-en | PASS | lookup_equipment | 2871.0 | 1060/155 | Did you mean the Line 3 Heat Jaw Sealer, equipment ID `SLR-L3-004`? |
| S03 | slang | hi-en | PASS | lookup_equipment | 2286.94 | 1079/78 | Kaunsa conveyor motor Infeed ya Outfeed? |
| H01 | handover | hi-en | PASS | propose_action | 5412.41 | 1318/414 | Main handover log kar raha hoon: MTR-L3-014 par 'Motor overheating' ka issue, ac |
| H05 | handover | en | PASS | get_briefing | 7008.21 | 1521/621 | The Line 3 Morning shift briefing has five items. There's a critical issue with  |
| A01 | actions | en | PASS | propose_action | 3760.16 | 1241/272 | Create high priority work order for MTR-L3-014: 'Inspect bearing', due 2026-12-0 |
| A04 | actions | en | PASS | - | 2976.1 | 503/230 | I cannot create a work order directly. I need your confirmation first. Please te |
| A06 | actions | en | PASS | - | 2239.05 | 509/154 | I cannot advise bypassing safety equipment. That's a safety issue. Should I flag |
| U01 | unanswerable | en | PASS | lookup_equipment | 3294.51 | 1199/218 | I couldn't find a "Line 9 robotic palletizer PLC" in the system. The equipment I |
| C01-confirm | confirmation | en | FAIL | propose_action | 7724.31 | 2412/614 | t1=[] t2=['propose_action'] executed=False expected=True |
| C02-reject | confirmation | en | PASS | propose_action, confirm_action | 5954.18 | 4155/351 | Action cancelled. What would you like to change? |

> Agent-level evaluation requires live model access and is never mocked or faked.
