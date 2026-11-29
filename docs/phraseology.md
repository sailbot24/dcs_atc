# Phraseology

Controller speech uses curated templates grounded on public military pubs:

- [ALSSA Multi-Service Brevity 2025](https://www.alssa.mil/Portals/9/Documents/mttps/sd_brevity_2025.pdf)
- [NATO APP-7(E) Joint Brevity Words](https://nato.radioscanner.ru/files/article140/brevity_words_app7e_.pdf)
- [ACP 125(G) Radiotelephone Procedures](https://orwg.cap.gov/media/cms/ACP125GRadioTelephoneProceduresNOV2_EFFE1A51BA783.pdf)

Lexicons live under `data/phraseology/`. Full PDFs are not vendored.

## Voice rendering

Default: `TemplateVoiceRenderer` (no local LLM — DCS already uses the GPU/CPU).

Optional remote LLM (another machine / LAN):

```text
DCS_ATC_LLM_ENABLED=1
DCS_ATC_LLM_URL=http://192.168.1.50:11434/v1
DCS_ATC_LLM_MODEL=llama3.2:3b
```

Do not run Ollama on the same box as DCS for this sprint.
