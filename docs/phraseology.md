# Phraseology

Controller speech uses curated templates grounded on public military pubs:

- [ALSSA Multi-Service Brevity 2025](https://www.alssa.mil/Portals/9/Documents/mttps/sd_brevity_2025.pdf)
- [NATO APP-7(E) Joint Brevity Words](https://nato.radioscanner.ru/files/article140/brevity_words_app7e_.pdf)
- [ACP 125(G) Radiotelephone Procedures](https://orwg.cap.gov/media/cms/ACP125GRadioTelephoneProceduresNOV2_EFFE1A51BA783.pdf)

Lexicons live under `data/phraseology/`. Full PDFs are not vendored.

## Handoffs (Contact / Switch)

**Controller → pilot**

| Lane | Verb | Example |
|------|------|---------|
| Civil | Contact | `… Contact Batumi Departure 128.500.` |
| Military | Switch | `… Switch Overlord 251.000.` |
| Advisory | Expect | `… Expect Kutaisi Approach 133.000.` (not armed yet) |

Saying Contact/Switch **arms** the next facility (`pending_handoff`). That agency is then *listening* for your first call on their frequency.

**Pilot accept (still on the old freq)** — accepted as `AcceptHandoff`:

- `switching` / `switch to …`
- `contacting` / `going over` / `over to …`
- `changing frequency` / `frequency change`

Reply is a short roger (optionally reminding the next callsign). You still must **retune** before the next agency answers.

**Pilot first call on the next freq** (clears pending; next system answers):

| Facility | Accepted openers |
|----------|------------------|
| Departure / Center | `radar contact`, `with you`, callsign alone after arm |
| AWACS | `checking in`, `with you`, `on station`, `available for tasking` |
| Approach | `field in sight`, inbound landing calls |
| JTAC | CAS check-in / push as today |

Lenient mode never blocks a wrong-ladder call; arming only softens the first contact on the expected freq.

## Voice rendering

Default: `TemplateVoiceRenderer` (no local LLM — DCS already uses the GPU/CPU).

Optional remote LLM (another machine / LAN):

```text
DCS_ATC_LLM_ENABLED=1
DCS_ATC_LLM_URL=http://192.168.1.50:11434/v1
DCS_ATC_LLM_MODEL=llama3.2:3b
```

Do not run Ollama on the same box as DCS for this sprint.
