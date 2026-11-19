"""LLM-powered procedural narrative and deadline risk advisor for Agent A06.

Uses system local Ollama (llama3.2:latest) or Grok with robust deterministic statutory fallbacks.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logger = logging.getLogger(__name__)

_DEADLINE_SYSTEM_PROMPT = """You are a senior healthcare legal advisor and dispute resolution compliance specialist under the No Surprises Act (45 CFR § 149).
Analyze the claim's statutory deadline milestones, urgency level, and remaining business days.
Generate an actionable procedural narrative and prioritized next steps.

Respond strictly with valid JSON matching this schema:
{
  "procedural_narrative": "Crisp 1-2 paragraph procedural analysis highlighting active statutory windows, urgency, and filing deadlines.",
  "recommended_actions": [
    "Immediate action step 1",
    "Immediate action step 2",
    "Immediate action step 3"
  ]
}
Respond ONLY with the JSON object. Do not include markdown fences or conversational filler."""


class DeadlineLLMAdvisorService:
    """Procedural advisor generating dispute deadline strategies using local Ollama or cloud LLMs."""

    def __init__(
        self,
        llm_caller: Optional[Callable[[str], str]] = None,
        ollama_base_url: Optional[str] = None,
    ) -> None:
        self.custom_caller = llm_caller
        self.ollama_base_url = ollama_base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        self.ollama_model = os.getenv("OLLAMA_MODEL", "llama3.2:latest")
        self._ollama_checked = False
        self._ollama_is_online = False

    def _check_ollama(self) -> bool:
        """Ping local Ollama instance once to verify availability."""
        if self._ollama_checked:
            return self._ollama_is_online
        try:
            import httpx
            res = httpx.get(f"{self.ollama_base_url}/api/tags", timeout=1.0)
            self._ollama_is_online = (res.status_code == 200)
        except Exception:
            self._ollama_is_online = False
        self._ollama_checked = True
        return self._ollama_is_online

    def is_available(self) -> bool:
        """Check if any LLM API provider (local Ollama, Grok, Groq, OpenAI, Gemini) is online."""
        if self.custom_caller:
            return True
        if self._check_ollama():
            return True
        return bool(
            os.getenv("GROK_API_KEY")
            or os.getenv("XAI_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or os.getenv("GEMINI_API_KEY")
            or os.getenv("GOOGLE_API_KEY")
        )

    def _call_llm(self, prompt: str) -> str:
        """Execute LLM call across configured providers, prioritizing system local Ollama."""
        if self.custom_caller:
            return self.custom_caller(prompt)

        # 1. Local Ollama Provider (System Local)
        if self._check_ollama():
            try:
                import httpx
                payload = {
                    "model": self.ollama_model,
                    "prompt": f"{_DEADLINE_SYSTEM_PROMPT}\n\nDispute Milestone Assessment:\n{prompt}",
                    "format": "json",
                    "stream": False,
                    "options": {
                        "num_predict": 300,
                        "temperature": 0.1,
                    },
                }
                res = httpx.post(f"{self.ollama_base_url}/api/generate", json=payload, timeout=25.0)
                if res.status_code == 200:
                    resp_json = res.json()
                    response_text = resp_json.get("response")
                    if response_text and response_text.strip():
                        return response_text
            except Exception as exc:
                logger.warning(f"Local Ollama call failed: {exc}, falling back to cloud providers.")

        # 2. Grok / Groq Provider
        grok_key = os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY")
        if grok_key:
            try:
                import openai
                if grok_key.startswith("gsk_"):
                    base_url = "https://api.groq.com/openai/v1"
                    active_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
                else:
                    base_url = "https://api.x.ai/v1"
                    active_model = os.getenv("GROK_MODEL", "grok-2-latest")

                client = openai.OpenAI(api_key=grok_key, base_url=base_url)
                response = client.chat.completions.create(
                    model=active_model,
                    messages=[
                        {"role": "system", "content": _DEADLINE_SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.1,
                )
                return response.choices[0].message.content or "{}"
            except Exception as exc:
                logger.warning(f"Grok/Groq deadline advisor call failed: {exc}")

        # 3. OpenAI Provider
        openai_key = os.getenv("OPENAI_API_KEY")
        if openai_key:
            try:
                import openai
                client = openai.OpenAI(api_key=openai_key)
                response = client.chat.completions.create(
                    model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                    messages=[
                        {"role": "system", "content": _DEADLINE_SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.1,
                )
                return response.choices[0].message.content or "{}"
            except Exception as exc:
                logger.warning(f"OpenAI deadline advisor call failed: {exc}")

        # 4. Gemini Provider
        gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if gemini_key:
            try:
                from google import genai
                client = genai.Client(api_key=gemini_key)
                response = client.models.generate_content(
                    model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
                    contents=[_DEADLINE_SYSTEM_PROMPT, prompt],
                )
                return response.text or "{}"
            except Exception as exc:
                logger.warning(f"Gemini deadline advisor call failed: {exc}")

        raise RuntimeError("No LLM provider available or reachable.")

    def generate_narrative(
        self,
        *,
        claim_id: str,
        current_stage: str,
        next_deadline_name: str,
        next_deadline_date: date,
        business_days_remaining: int,
        overall_urgency: str,
        statutory_regime: str,
        dispute_type: str = "SINGLE",
        cooling_off_explanation: Optional[str] = None,
        is_cooling_off_prohibited: bool = False,
    ) -> Tuple[str, List[str], bool]:
        """
        Generate procedural risk narrative and prioritized actions.
        Returns:
            Tuple[procedural_narrative, recommended_actions, is_llm_enhanced]
        """
        if self.is_available():
            try:
                payload = {
                    "claim_id": claim_id,
                    "statutory_regime": statutory_regime,
                    "dispute_type": dispute_type,
                    "current_stage": current_stage,
                    "next_deadline_name": next_deadline_name,
                    "next_deadline_date": next_deadline_date.isoformat(),
                    "business_days_remaining": business_days_remaining,
                    "overall_urgency": overall_urgency,
                    "is_cooling_off_prohibited": is_cooling_off_prohibited,
                    "cooling_off_explanation": cooling_off_explanation,
                }
                raw_response = self._call_llm(json.dumps(payload, indent=2))
                clean_json = raw_response.strip()
                if clean_json.startswith("```"):
                    clean_json = re.sub(r"^```(?:json)?\s*", "", clean_json)
                    clean_json = re.sub(r"\s*```$", "", clean_json)

                narrative = ""
                actions: List[str] = []

                try:
                    data = json.loads(clean_json)
                    narrative = str(data.get("procedural_narrative") or data.get("narrative") or "").strip()
                    raw_actions = data.get("recommended_actions") or []
                    if isinstance(raw_actions, list):
                        for item in raw_actions:
                            if isinstance(item, dict):
                                actions.append(str(item.get("action") or item.get("text") or list(item.values())[0]))
                            elif item:
                                actions.append(str(item))
                except Exception:
                    m_narr = re.search(r'"procedural_narrative"\s*:\s*"((?:[^"\\]|\\.)*)', clean_json)
                    if m_narr:
                        narrative = m_narr.group(1).replace(r'\"', '"').strip()
                    if '"recommended_actions"' in clean_json:
                        raw_items = re.findall(r'"([^"\\]+)"', clean_json.split('"recommended_actions"')[-1])
                        actions = [it for it in raw_items if len(it) > 6 and it != "recommended_actions"]

                if narrative and actions:
                    return narrative, actions, True
            except Exception as exc:
                logger.info(f"LLM narrative generation fallback to deterministic rules: {exc}")

        # Deterministic Statutory Fallback
        return self._generate_deterministic_narrative(
            current_stage=current_stage,
            next_deadline_name=next_deadline_name,
            next_deadline_date=next_deadline_date,
            business_days_remaining=business_days_remaining,
            overall_urgency=overall_urgency,
            statutory_regime=statutory_regime,
            dispute_type=dispute_type,
            cooling_off_explanation=cooling_off_explanation,
            is_cooling_off_prohibited=is_cooling_off_prohibited,
        )

    def _generate_deterministic_narrative(
        self,
        *,
        current_stage: str,
        next_deadline_name: str,
        next_deadline_date: date,
        business_days_remaining: int,
        overall_urgency: str,
        statutory_regime: str,
        dispute_type: str = "SINGLE",
        cooling_off_explanation: Optional[str] = None,
        is_cooling_off_prohibited: bool = False,
    ) -> Tuple[str, List[str], bool]:
        """Craft authoritative deterministic procedural narrative based on statutory rules."""
        if is_cooling_off_prohibited:
            narrative = (
                f"STATUTORY COOLING-OFF LOCKOUT: Under 45 CFR § 149.510(c)(4)(vi), a subsequent IDR dispute "
                f"for this payer and service cannot be initiated until {next_deadline_date.isoformat()}. "
                f"{cooling_off_explanation or ''}"
            ).strip()
            actions = [
                f"Hold Federal IDR portal submission until statutory lockout expires on {next_deadline_date.isoformat()}.",
                "Monitor cooling-off expiration calendar to prepare subsequent filing window submission.",
                "Review item/service code specificity to confirm whether non-overlapping claims can proceed.",
            ]
            return narrative, actions, False

        if overall_urgency == "EXPIRED":
            narrative = (
                f"Statutory dispute filing window for {next_deadline_name} expired on {next_deadline_date.isoformat()} "
                f"({abs(business_days_remaining)} business days past deadline). Under 45 CFR § 149, late submissions "
                f"fail jurisdictional eligibility unless extraordinary tolling circumstances can be documented."
            )
            actions = [
                "Audit claim history for documented equitable tolling or administrative extension grounds.",
                "Review whether state specified law provides secondary dispute mediation avenues.",
                "Archive claim dispute file or route to payer direct settlement recovery.",
            ]
        elif overall_urgency == "CRITICAL":
            narrative = (
                f"CRITICAL TIMELINE ALERT: {business_days_remaining} business day(s) remaining until the "
                f"{next_deadline_name} deadline on {next_deadline_date.isoformat()} under {statutory_regime}. "
                f"Immediate filing is required to prevent forfeiture of statutory IDR dispute rights."
            )
            actions = [
                f"Finalize and transmit formal dispute filing for {next_deadline_name} immediately.",
                "Verify certified proof of service delivery to payer and CMS Federal IDR Portal.",
                "Ensure all mandatory supporting evidence and clinical records are packaged and attached.",
            ]
        elif overall_urgency == "WARNING":
            narrative = (
                f"Active statutory dispute window: {business_days_remaining} business days remaining until "
                f"{next_deadline_name} on {next_deadline_date.isoformat()}. Case is within the active preparation "
                f"window under 45 CFR § 149."
            )
            actions = [
                "Review CARC/RARC clinical rebuttals and benchmark evidence packages.",
                "Confirm party contact information and secure delivery endpoint with payer.",
                "Prepare Notice of IDR Initiation documentation in advance of filing window.",
            ]
        else:
            narrative = (
                f"Dispute timeline is HEALTHY with {business_days_remaining} business days remaining until "
                f"{next_deadline_name} on {next_deadline_date.isoformat()}. The claim is well within statutory limits."
            )
            actions = [
                "Monitor payer communication for response during open negotiation period.",
                "Assemble verified contractual benchmark evidence from A11.",
                "Track calendar for milestone progression as deadline approaches.",
            ]

        return narrative, actions, False
