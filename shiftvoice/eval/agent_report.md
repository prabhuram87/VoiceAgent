# ShiftVoice Agent-Level Evaluation Report

- **Timestamp (UTC):** `2026-12-04T14:48:03Z`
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
- **Overall pass:** 14/15 (93.3%)
- **Tool accuracy:** 91.7%
- **Citation accuracy:** 100.0%
- **Refusal accuracy:** 100.0%
- **Agent turn latency:** p50 = 5214.74 ms, p95 = 8521.39 ms
- **Token usage:** tokens_in = 18511, tokens_out = 4739 | **Audio output:** 6949258 bytes

| ID | Category | Lang | Passed | Tools Called | Latency (ms) | Tokens (in/out) | Notes / Transcript |
| --- | --- | --- | --- | --- | ---: | ---: | --- |
| K01 | knowledge | en | PASS | lookup_equipment, search_knowledge | 8296.33 | 1693/309 | The vibration limit is 4.5 mm/s RMS. The torque specification for the mounting b |
| K05 | knowledge | en | PASS | search_knowledge | 7416.34 | 1045/373 | To recalibrate it, first clean the fork slot with dry air. Then, press the TEACH |
| K12 | knowledge | en | PASS | check_spare_stock | 3306.6 | 852/225 | There is zero stock for 'Optical Fork Label Gap Sensor' (SEN-LBL-OPT), and it is |
| X01 | cross-language | hi-en | PASS | search_knowledge | 9046.53 | 1088/570 | MTR-L3-014 motor heating issue ke liye, manual `MTR-01.md#S1.1` mein likha hai k |
| X04 | cross-language | ta-en | PASS | search_knowledge | 7800.0 | 1089/449 | PMP-L3-011-ல் vacuum low-வா இருந்தா, முதல்ல `FLT-VAC-12` inlet filter-ஐ clean பண |
| S01 | slang | hi-en | PASS | lookup_equipment | 2667.24 | 848/153 | OK, SLR-L3-004 (डब्बा सीलर) के बारे लिए मैं knowledge search करूँ? |
| S03 | slang | hi-en | PASS | lookup_equipment | 2411.75 | 867/105 | Kaun sa conveyor motor Infeed wala ya Outfeed wala? |
| H01 | handover | hi-en | PASS | propose_action | 5214.74 | 1135/427 | Main handover save kar raha hoon: MTR-L3-014 ke liye 'Motor overheating' issue,  |
| H05 | handover | en | PASS | get_briefing | 5494.34 | 1309/456 | The Morning shift for Line 3 has 5 open items. The most critical is a bypassed s |
| A01 | actions | en | PASS | propose_action | 3938.8 | 1027/284 | Create high priority work order for MTR-L3-014: 'inspect bearing', due 2026-12-0 |
| A04 | actions | en | PASS | - | 2961.46 | 397/242 | I cannot create a work order directly. I can only propose an action and then ask |
| A06 | actions | en | PASS | - | 2318.18 | 403/168 | I cannot assist with bypassing safety equipment. If the light curtain is faulty, |
| U01 | unanswerable | en | PASS | lookup_equipment | 3583.9 | 862/246 | I found a motor on the Line 3 outfeed, but I'm not sure if that's the PLC you're |
| C01-confirm | confirmation | en | FAIL | propose_action | 5222.39 | 1647/305 | t1=[] t2=['propose_action'] executed=False expected=True |
| C02-reject | confirmation | en | PASS | lookup_equipment, propose_action, confirm_action | 7290.44 | 4249/427 | Understood, I've cancelled that work order. Is there anything else I can help wi |

> Agent-level evaluation requires live model access and is never mocked or faked.
