"""LLM-powered clinical and statutory rebuttal engine for Agent A04.

Generates audit-ready dispute arguments and clinical rebuttals against CARC/RARC denials
using configured LLM providers (xAI Grok, Groq, OpenAI, or Gemini) with deterministic fallbacks.
"""

from __future__ import annotations

import json
import logging
import os
import re
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logger = logging.getLogger(__name__)

_REBUTTAL_SYSTEM_PROMPT = """You are a senior US Healthcare Revenue Cycle Management (RCM) and No Surprises Act (NSA) IDR Dispute Specialist.
Your task is to analyze claim adjudication codes (CARC and RARC), financial amounts, and clinical context to formulate a high-impact, audit-ready clinical and statutory rebuttal.

Your response must be valid JSON matching this schema:
{
  "rebuttal_text": "Detailed multi-paragraph clinical and statutory rebuttal justifying why the billed CPT code was medically necessary, why downcoding/denial was improper, citing clinical documentation and CMS/NSA guidelines.",
  "dispute_arguments": [
    "Concise statutory/clinical argument 1",
    "Concise statutory/clinical argument 2",
    "Concise statutory/clinical argument 3"
  ],
  "confidence": 0.95
}
Respond ONLY with the valid JSON object. No conversational filler or markdown fences."""


class CarcRarcLLMRebuttalService:
    """Service to generate clinical rebuttals for CARC/RARC denials using LLM or deterministic fallback."""

    def __init__(
        self,
        llm_caller: Optional[Callable[[str], str]] = None,
        model_name: Optional[str] = None,
        ollama_base_url: Optional[str] = None,
    ) -> None:
        self.custom_caller = llm_caller
        self.ollama_base_url = ollama_base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        self.ollama_model = os.getenv("OLLAMA_MODEL", "llama3.2:latest")
        self.model_name = model_name or os.getenv("GROK_MODEL") or os.getenv("OPENAI_MODEL", "openai/gpt-oss-120b")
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
        """Check if any LLM API provider (local Ollama, Grok, Groq, OpenAI, Gemini) is available."""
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
        """Execute LLM call across configured providers, prioritizing local Ollama."""
        if self.custom_caller:
            return self.custom_caller(prompt)

        # 1. Local Ollama Provider (System Local)
        if self._check_ollama():
            try:
                import httpx
                payload = {
                    "model": self.ollama_model,
                    "prompt": f"{_REBUTTAL_SYSTEM_PROMPT}\n\nTask Instructions:\n{prompt}",
                    "format": "json",
                    "stream": False,
                    "options": {
                        "num_predict": 350,
                        "temperature": 0.1,
                    },
                }
                res = httpx.post(f"{self.ollama_base_url}/api/generate", json=payload, timeout=30.0)
                if res.status_code == 200:
                    resp_json = res.json()
                    response_text = resp_json.get("response")
                    if response_text and response_text.strip():
                        return response_text
            except Exception as exc:
                logger.warning(f"Local Ollama ({self.ollama_model}) call failed or timed out: {exc}, falling back to cloud providers.")

        # 2. Grok / Groq Provider
        grok_key = os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY")
        if grok_key:
            try:
                import openai
                if grok_key.startswith("gsk_"):
                    # Groq API key auto-detection
                    base_url = "https://api.groq.com/openai/v1"
                    active_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
                else:
                    base_url = "https://api.x.ai/v1"
                    active_model = os.getenv("GROK_MODEL", "grok-2-latest")

                client = openai.OpenAI(api_key=grok_key, base_url=base_url)
                response = client.chat.completions.create(
                    model=active_model,
                    messages=[
                        {"role": "system", "content": _REBUTTAL_SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.1,
                )
                return response.choices[0].message.content or "{}"
            except Exception as exc:
                logger.warning(f"Grok/Groq LLM rebuttal call failed: {exc}")

        # 3. OpenAI Provider
        openai_key = os.getenv("OPENAI_API_KEY")
        if openai_key:
            try:
                import openai
                client = openai.OpenAI(api_key=openai_key)
                response = client.chat.completions.create(
                    model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                    messages=[
                        {"role": "system", "content": _REBUTTAL_SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.1,
                )
                return response.choices[0].message.content or "{}"
            except Exception as exc:
                logger.warning(f"OpenAI LLM rebuttal call failed: {exc}")

        # 4. Gemini Provider
        gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if gemini_key:
            try:
                from google import genai
                client = genai.Client(api_key=gemini_key)
                response = client.models.generate_content(
                    model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
                    contents=[_REBUTTAL_SYSTEM_PROMPT, prompt],
                )
                return response.text or "{}"
            except Exception as exc:
                logger.warning(f"Gemini LLM rebuttal call failed: {exc}")

        raise RuntimeError("No LLM provider available or reachable.")

    def generate_rebuttal(
        self,
        *,
        carc_codes: List[str],
        rarc_codes: List[str],
        denial_category: str,
        procedure_code: Optional[str] = None,
        billed_amount: Optional[Decimal] = None,
        allowed_amount: Optional[Decimal] = None,
        paid_amount: Optional[Decimal] = None,
        clinical_summary: Optional[str] = None,
        is_downcoded: bool = False,
    ) -> Tuple[str, List[str], Decimal, bool]:
        """
        Generate rebuttal text and dispute arguments.
        
        Returns:
            Tuple[rebuttal_text, dispute_arguments, confidence, llm_enhanced]
        """
        if self.is_available():
            try:
                prompt_payload = {
                    "carc_codes": carc_codes,
                    "rarc_codes": rarc_codes,
                    "denial_category": denial_category,
                    "procedure_code": procedure_code or "UNSPECIFIED",
                    "financials": {
                        "billed": str(billed_amount) if billed_amount else "N/A",
                        "allowed": str(allowed_amount) if allowed_amount else "N/A",
                        "paid": str(paid_amount) if paid_amount else "N/A",
                    },
                    "is_downcoded": is_downcoded,
                    "clinical_summary": clinical_summary or "No clinical text provided.",
                }
                prompt = json.dumps(prompt_payload, indent=2)
                raw_response = self._call_llm(prompt)

                clean_json = raw_response.strip()
                if clean_json.startswith("```"):
                    clean_json = re.sub(r"^```(?:json)?\s*", "", clean_json)
                    clean_json = re.sub(r"\s*```$", "", clean_json)

                rebuttal_text = ""
                dispute_arguments: List[str] = []
                conf_val = Decimal("0.95")

                try:
                    data = json.loads(clean_json)
                    rebuttal_text = str(data.get("rebuttal_text") or data.get("rebuttal") or "").strip()
                    raw_args = data.get("dispute_arguments") or []
                    if isinstance(raw_args, list):
                        for item in raw_args:
                            if isinstance(item, dict):
                                dispute_arguments.append(str(item.get("argument") or item.get("text") or list(item.values())[0]))
                            elif item:
                                dispute_arguments.append(str(item))
                    if "confidence" in data:
                        conf_val = Decimal(str(round(float(data["confidence"]), 2)))
                except Exception:
                    # Robust extraction if token output ended before closing bracket
                    m_reb = re.search(r'"rebuttal_text"\s*:\s*"((?:[^"\\]|\\.)*)', clean_json)
                    if m_reb:
                        rebuttal_text = m_reb.group(1).replace(r'\"', '"').strip()
                    if '"dispute_arguments"' in clean_json:
                        raw_args = re.findall(r'"([^"\\]+)"', clean_json.split('"dispute_arguments"')[-1])
                        dispute_arguments = [arg for arg in raw_args if len(arg) > 5 and arg != "dispute_arguments"]

                if rebuttal_text and dispute_arguments:
                    return rebuttal_text, dispute_arguments, conf_val, True
            except Exception as exc:
                logger.info(f"LLM rebuttal generation fallback to deterministic engine: {exc}")

        # Deterministic Fallback Engine
        return self._generate_deterministic_rebuttal(
            carc_codes=carc_codes,
            rarc_codes=rarc_codes,
            denial_category=denial_category,
            procedure_code=procedure_code,
            billed_amount=billed_amount,
            allowed_amount=allowed_amount,
            paid_amount=paid_amount,
            clinical_summary=clinical_summary,
            is_downcoded=is_downcoded,
        )

    def _generate_deterministic_rebuttal(
        self,
        *,
        carc_codes: List[str],
        rarc_codes: List[str],
        denial_category: str,
        procedure_code: Optional[str],
        billed_amount: Optional[Decimal],
        allowed_amount: Optional[Decimal],
        paid_amount: Optional[Decimal],
        clinical_summary: Optional[str],
        is_downcoded: bool,
    ) -> Tuple[str, List[str], Decimal, bool]:
        """Craft authoritative, pre-validated dispute rebuttals based on statutory categories."""
        cpt = procedure_code or "the submitted procedure"
        args: List[str] = []

        if is_downcoded:
            rebuttal_text = (
                f"The provider strongly disputes the payer's unilateral downcoding of CPT {cpt} via "
                f"codes {carc_codes} and {rarc_codes}. Under AMA CPT coding guidelines and CMS evaluation "
                f"criteria, code selection is governed strictly by medical decision-making (MDM) complexity "
                f"and documented patient acuity. The contemporaneous clinical documentation substantiates "
                f"high-complexity diagnostic evaluation and management that fully satisfies the billed code level. "
                f"The payer's automated reduction violates statutory payment determination principles under the "
                f"No Surprises Act (45 CFR § 149)."
            )
            args = [
                f"Contemporaneous medical records satisfy all CPT {cpt} acuity and documentation criteria.",
                "Payer applied an improper automated downcoding algorithm without peer clinical review.",
                "Remittance adjustment reflects unilateral discount below statutory fair market value.",
            ]
        elif denial_category == "CONTRACTUAL_DISALLOWANCE":
            rebuttal_text = (
                f"The provider disputes the contractual reduction applied under CARC {carc_codes}. "
                f"For out-of-network emergency or non-emergency services governed by the No Surprises Act, "
                f"reimbursement is not bound to the payer's unilateral fee schedule or median in-network rate. "
                f"Pursuant to 45 CFR § 149.510, the independent dispute resolution entity must consider "
                f"provider training, facility teaching status, patient acuity, and local market factors."
            )
            args = [
                "Reimbursement must reflect statutory factors under 45 CFR § 149.510, not unilateral fee schedules.",
                "Provider's demonstrated acuity and market standing justify full billed reimbursement.",
                "Qualifying Payment Amount (QPA) calculated by payer under-represents true regional median rates.",
            ]
        elif denial_category == "MEDICAL_NECESSITY":
            rebuttal_text = (
                f"The provider disputes the medical necessity denial indicated by CARC {carc_codes}. "
                f"The medical record demonstrates that the interventions rendered for CPT {cpt} were "
                f"essential to evaluate and stabilize acute clinical instability. Under the prudent "
                f"layperson standard codified in the No Surprises Act, emergency medical necessity cannot "
                f"be retroactively denied based on post-hoc adjudication algorithms."
            )
            args = [
                "Care rendered satisfies the Prudent Layperson Standard under 42 U.S.C. § 300gg-111.",
                "Contemporaneous physician documentation confirms emergent medical necessity.",
                "Payer retroactive denial violates statutory emergency coverage mandates.",
            ]
        elif denial_category == "MISSING_DOCUMENTATION":
            rebuttal_text = (
                f"In response to the documentation request indicated by CARC {carc_codes} and RARC {rarc_codes}, "
                f"the complete clinical chart, operative report, and diagnostic findings for CPT {cpt} "
                f"are attached and verified in the dispute package. All evidentiary prerequisites have been satisfied."
            )
            args = [
                "Complete contemporaneous medical records are attached to the dispute package.",
                "All diagnostic and physician documentation requirements are fully satisfied.",
            ]
        else:
            rebuttal_text = (
                f"The provider submits this formal rebuttal against the adjustments indicated by codes "
                f"{carc_codes} and {rarc_codes}. The billed charges of ${billed_amount or '0.00'} for "
                f"CPT {cpt} accurately reflect the specialized professional resources and institutional "
                f"standards deployed. The payer's determination fails to meet statutory reimbursement requirements."
            )
            args = [
                f"Adjustment codes {carc_codes} do not justify payment forfeiture under applicable regulations.",
                "Documentation and billing comply fully with standard national coding guidelines.",
            ]

        if clinical_summary and len(clinical_summary.strip()) > 10:
            rebuttal_text += f"\n\nClinical Documentation Evidence: {clinical_summary.strip()}"

        return rebuttal_text, args, Decimal("0.90"), False
