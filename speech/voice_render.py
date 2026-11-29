from __future__ import annotations

import json
import os
import random
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Protocol

from radio.facts import RadioFacts


def _phraseology_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "phraseology"


class VoiceRenderer(Protocol):
    def render(self, facts: RadioFacts) -> str: ...


class TemplateVoiceRenderer:
    """Primary path: multi-variant phraseology templates. No LLM required."""

    def __init__(self, templates: dict[str, Any] | None = None, *, seed: int | None = None) -> None:
        self._templates = templates or self._load_templates()
        self._rng = random.Random(seed)

    @staticmethod
    def _load_templates() -> dict[str, Any]:
        path = _phraseology_dir() / "templates_by_facility.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def render(self, facts: RadioFacts) -> str:
        if facts.fallback_text and not facts.template_key:
            text = facts.fallback_text
            return self._validate(text, facts)

        facility = (facts.facility or "").upper()
        # Map station callsigns / facilities to template buckets
        bucket = facility
        if facility not in self._templates:
            if "OVERLORD" in facility or facts.template_key and facts.template_key.startswith("task_"):
                bucket = "AWACS"
            elif any(k in facility for k in ("TOWER", "GROUND", "CLEARANCE")):
                bucket = facility
            else:
                # Try agency-style keys from slots
                bucket = str(facts.slots.get("template_facility") or facility)

        key = facts.template_key or ""
        variants = []
        fac_map = self._templates.get(bucket) or self._templates.get("AWACS") or {}
        if key and key in fac_map:
            variants = list(fac_map[key])
        if not variants and facts.fallback_text:
            return self._validate(facts.fallback_text, facts)
        if not variants:
            return self._validate(
                facts.fallback_text
                or f"{facts.callsign}, {facts.facility}, go ahead.",
                facts,
            )

        tmpl = self._rng.choice(variants)
        slots = {
            "callsign": facts.callsign,
            "facility": facts.facility,
            **facts.slots,
        }
        # Sensible defaults for optional format fields
        slots.setdefault("wind_txt", "")
        slots.setdefault("route", "taxiways")
        slots.setdefault("runway", "")
        slots.setdefault("playtime_min", 30)
        slots.setdefault("bearing", "000")
        slots.setdefault("range_nm", "0")
        slots.setdefault("angels", "0")
        slots.setdefault("aspect", "hot")
        slots.setdefault("jtac", "Pointer")
        slots.setdefault("jtac_freq", 138.05)
        slots.setdefault("target_name", "target")
        slots.setdefault("next", "Overlord")
        slots.setdefault("freq", 251.0)
        slots.setdefault("picture_text", "picture clean.")
        slots.setdefault("braa_text", "bogey dope clean.")
        try:
            text = tmpl.format(**slots)
        except (KeyError, ValueError):
            text = facts.fallback_text or tmpl
        return self._validate(text, facts)

    def _validate(self, text: str, facts: RadioFacts) -> str:
        out = (text or "").strip()
        if not out:
            out = facts.fallback_text or f"{facts.callsign}, {facts.facility}, go ahead."
        lower = out.lower()
        for token in facts.must_include:
            t = str(token).strip()
            if not t:
                continue
            if t.lower() not in lower and t not in out:
                # Append missing critical token rather than inventing a new clearance
                out = f"{out} {t}".strip()
                lower = out.lower()
        for bad in facts.forbidden:
            if bad and bad.lower() in lower:
                return facts.fallback_text or out
        return out


class RemoteLlmVoiceRenderer:
    """
    Optional OpenAI-compatible rewriter. Off unless DCS_ATC_LLM_ENABLED=1 and URL set.
    Falls back to templates on any failure. Not for on-box Ollama beside DCS.
    """

    def __init__(
        self,
        fallback: TemplateVoiceRenderer | None = None,
        *,
        url: str | None = None,
        model: str | None = None,
        enabled: bool | None = None,
        timeout_s: float = 2.5,
    ) -> None:
        self.fallback = fallback or TemplateVoiceRenderer()
        env_on = os.environ.get("DCS_ATC_LLM_ENABLED", "").strip() in {"1", "true", "yes"}
        self.enabled = env_on if enabled is None else enabled
        self.url = (url or os.environ.get("DCS_ATC_LLM_URL") or "").rstrip("/")
        self.model = model or os.environ.get("DCS_ATC_LLM_MODEL") or "llama3.2:3b"
        self.timeout_s = timeout_s

    def render(self, facts: RadioFacts) -> str:
        base = self.fallback.render(facts)
        if not self.enabled or not self.url:
            return base
        try:
            rewritten = self._call_llm(facts, base)
            if not rewritten:
                return base
            return self.fallback._validate(rewritten, facts)  # noqa: SLF001
        except Exception:
            return base

    def _call_llm(self, facts: RadioFacts, fallback: str) -> str:
        endpoint = self.url
        if not endpoint.endswith("/chat/completions"):
            endpoint = f"{endpoint}/chat/completions"
        system = (
            "You rewrite military/civil ATC radio transmissions. "
            "Keep the same meaning and all numbers, callsigns, and frequencies. "
            "Do not invent clearances. Output one transmission only, no quotes."
        )
        user = (
            f"Style: {facts.style}\n"
            f"Facts JSON: {facts.model_dump_json()}\n"
            f"Fallback: {fallback}\n"
            "Rewrite briefly."
        )
        body = json.dumps(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": 0.4,
                "max_tokens": 180,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return str(data["choices"][0]["message"]["content"]).strip()


def build_voice_renderer() -> VoiceRenderer:
    templates = TemplateVoiceRenderer()
    env_on = os.environ.get("DCS_ATC_LLM_ENABLED", "").strip() in {"1", "true", "yes"}
    url = os.environ.get("DCS_ATC_LLM_URL", "").strip()
    if env_on and url:
        return RemoteLlmVoiceRenderer(fallback=templates, enabled=True, url=url)
    return templates
