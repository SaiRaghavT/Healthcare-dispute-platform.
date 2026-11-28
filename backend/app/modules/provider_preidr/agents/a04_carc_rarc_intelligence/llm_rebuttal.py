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

_REBUTTAL_SYSTEM_PROMPT = """You are a senior US Healthcare Revenue Cycle Management (RCM) CARC/RARC Intelligence Specialist.
Your task is to interpret the claim's persisted CARC and RARC codes strictly using ONLY the validated claim-linked evidence provided in the prompt.

Strict Rules:
1. Do NOT invent denial reasons, clinical facts, CPT correctness, medical necessity, patient consent, network status, payer misconduct, or contractual violations unless explicitly supported by the provided evidence.
2. Do NOT calculate or declare underpayment from (billed - allowed), (allowed - paid), patient responsibility, or missing QPA. Agent A03 owns underpayment detection and Agent A05 owns Federal IDR eligibility.
3. Cite the provided evidence references when making any argument.
4. If evidence is incomplete, state only what the codes mean and what supporting evidence is missing.

Your response must be valid JSON matching this schema:
{
  "rebuttal_text": "Evidence-grounded interpretation and dispute guidance strictly supported by the provided claim evidence.",
  "dispute_arguments": [
    "Evidence-backed argument 1",
    "Evidence-backed argument 2"
  ],
  "confidence": 0.90
}
Respond ONLY with the valid JSON object. No conversational filler or markdown fences."""


def contains_unsupported_assertions(
    text: str,
    *,
    has_carc_or_rarc: bool,
    has_clinical_summary: bool,
    has_network_evidence: bool = False,
    has_consent_evidence: bool = False,
    has_contract_evidence: bool = False,
) -> bool:
    """Detect unsupported clinical, regulatory, or financial assertions in rebuttal text."""
    lower = (text or "").lower()
    if not lower.strip():
        return False
    if not has_carc_or_rarc:
        return True
    if not has_clinical_summary and any(
        phrase in lower
        for phrase in (
            "medically necessary",
            "medical necessity",
            "clinical documentation substantiates",
            "medical record demonstrates",
            "contemporaneous medical records satisfy",
        )
    ):
        return True
    if not has_network_evidence and any(
        phrase in lower for phrase in ("in-network provider", "out-of-network provider", "in-network facility")
    ):
        return True
    if not has_consent_evidence and "patient consent" in lower:
        return True
    if not has_contract_evidence and any(
        phrase in lower for phrase in ("contractual violation", "breach of contract", "violates contract")
    ):
        return True
    if any(
        phrase in lower
        for phrase in (
            "verified underpayment",
            "proves underpayment",
            "qualifies for federal idr",
            "eligible for idr",
        )
    ):
        return True
    return False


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
        sufficiency_status: str = "EVIDENCE_GROUNDED",
        available_evidence: Optional[List[str]] = None,
        missing_evidence: Optional[List[str]] = None,
        limitations: Optional[List[str]] = None,
        evidence_references: Optional[List[Dict[str, str]]] = None,
    ) -> Tuple[str, List[str], Decimal, bool]:
        """Generate evidence-grounded rebuttal text and dispute arguments."""
        has_codes = bool(carc_codes or rarc_codes)
        if sufficiency_status == "INSUFFICIENT_EVIDENCE" or not has_codes:
            return (
                "No CARC or RARC denial/adjustment codes are available for this claim. "
                "A04 cannot invent a denial reason or generate a payer-specific rebuttal without persisted remittance adjustment codes.",
                [],
                Decimal("0.00"),
                False,
            )

        if sufficiency_status in ("LIMITED_INTERPRETATION", "NEEDS_REVIEW"):
            return self._generate_limited_interpretation(
                carc_codes=carc_codes,
                rarc_codes=rarc_codes,
                denial_category=denial_category,
                procedure_code=procedure_code,
                available_evidence=available_evidence or [],
                missing_evidence=missing_evidence or [],
                limitations=limitations or [],
                evidence_references=evidence_references or [],
                needs_review=(sufficiency_status == "NEEDS_REVIEW"),
            )

        has_clinical = bool(clinical_summary and len(clinical_summary.strip()) > 0)
        if self.is_available():
            try:
                prompt_payload = {
                    "carc_codes": carc_codes,
                    "rarc_codes": rarc_codes,
                    "denial_category": denial_category,
                    "procedure_code": procedure_code or "NOT_REPORTED",
                    "financials": {
                        "billed": str(billed_amount) if billed_amount is not None else "NOT_REPORTED",
                        "allowed": str(allowed_amount) if allowed_amount is not None else "NOT_REPORTED",
                        "paid": str(paid_amount) if paid_amount is not None else "NOT_REPORTED",
                    },
                    "is_downcoded": is_downcoded,
                    "clinical_summary": clinical_summary or "NOT_REPORTED",
                    "available_evidence": available_evidence or [],
                    "evidence_references": evidence_references or [],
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
                    m_reb = re.search(r'"rebuttal_text"\s*:\s*"((?:[^"\\]|\\.)*)', clean_json)
                    if m_reb:
                        rebuttal_text = m_reb.group(1).replace(r'\"', '"').strip()
                    if '"dispute_arguments"' in clean_json:
                        raw_args = re.findall(r'"([^"\\]+)"', clean_json.split('"dispute_arguments"')[-1])
                        dispute_arguments = [arg for arg in raw_args if len(arg) > 5 and arg != "dispute_arguments"]

                if (
                    rebuttal_text
                    and dispute_arguments
                    and not contains_unsupported_assertions(
                        rebuttal_text + " " + " ".join(dispute_arguments),
                        has_carc_or_rarc=has_codes,
                        has_clinical_summary=has_clinical,
                    )
                ):
                    return rebuttal_text, dispute_arguments, conf_val, True
                if rebuttal_text:
                    logger.warning("A04 LLM output contained unsupported assertions; falling back to grounded deterministic output.")
            except Exception as exc:
                logger.info(f"LLM rebuttal generation fallback to deterministic engine: {exc}")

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
            evidence_references=evidence_references or [],
        )

    def _generate_limited_interpretation(
        self,
        *,
        carc_codes: List[str],
        rarc_codes: List[str],
        denial_category: str,
        procedure_code: Optional[str],
        available_evidence: List[str],
        missing_evidence: List[str],
        limitations: List[str],
        evidence_references: List[Dict[str, str]],
        needs_review: bool,
    ) -> Tuple[str, List[str], Decimal, bool]:
        """Produce a strictly bounded interpretation when supporting evidence is incomplete or conflicting."""
        code_parts = []
        if carc_codes:
            code_parts.append(f"CARC {carc_codes}")
        if rarc_codes:
            code_parts.append(f"RARC {rarc_codes}")
        codes_label = " and ".join(code_parts)
        proc_note = f" for procedure {procedure_code}" if procedure_code else ""
        avail_str = "; ".join(available_evidence) if available_evidence else "Adjustment/remark codes only"
        missing_str = "; ".join(missing_evidence) if missing_evidence else "None specified"
        lim_str = " ".join(limitations) if limitations else ""

        prefix = "Conflicting evidence requires review." if needs_review else "Limited code-level interpretation (supporting evidence incomplete)."
        rebuttal_text = (
            f"{prefix} Observed {codes_label}{proc_note} (category: {denial_category}). "
            f"Available evidence: {avail_str}. Missing evidence: {missing_str}. "
            f"{lim_str} No clinical necessity, network status, underpayment, or IDR eligibility conclusions are made without supporting records."
        ).strip()
        args = [
            f"Verify claim-linked documentation for {codes_label} before asserting dispute arguments.",
        ]
        if evidence_references:
            refs = ", ".join(f"{r.get('source_type')}:{r.get('source_id')}" for r in evidence_references[:4])
            args.append(f"Evidence reviewed: {refs}.")
        return rebuttal_text, args, Decimal("0.50") if not needs_review else Decimal("0.30"), False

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
        evidence_references: Optional[List[Dict[str, str]]] = None,
    ) -> Tuple[str, List[str], Decimal, bool]:
        """Craft evidence-grounded dispute guidance strictly scoped to supplied claim evidence."""
        cpt = procedure_code or "the reported procedure"
        code_parts = []
        if carc_codes:
            code_parts.append(f"CARC {carc_codes}")
        if rarc_codes:
            code_parts.append(f"RARC {rarc_codes}")
        codes_label = " and ".join(code_parts)

        if is_downcoded:
            rebuttal_text = (
                f"The provider challenges the downcoding/level-reduction adjustment indicated by {codes_label} "
                f"for CPT {cpt} based on the documented clinical record. Code level selection must align with "
                f"documented medical decision-making and clinical findings in the attached record."
            )
            args = [
                f"Clinical documentation for CPT {cpt} supports the billed service level against {codes_label}.",
                "Downcoding adjustments require claim-specific clinical record review.",
            ]
        elif denial_category == "CONTRACTUAL_DISALLOWANCE":
            rebuttal_text = (
                f"Adjustment {codes_label} for CPT {cpt} reflects a payer allowed-amount/fee-schedule reduction. "
                f"Any underpayment or statutory benchmark comparison must be evaluated separately by A03 against verified contractual or regulatory benchmarks."
            )
            args = [
                f"Review {codes_label} remittance calculation for CPT {cpt} against verified A03 benchmarks.",
            ]
        elif denial_category == "MEDICAL_NECESSITY":
            rebuttal_text = (
                f"Payer cited medical necessity under {codes_label} for CPT {cpt}. "
                f"The claim-linked clinical documentation should be submitted to substantiate the clinical indication for the rendered service."
            )
            args = [
                f"Clinical documentation for CPT {cpt} addresses the medical-necessity basis cited by {codes_label}.",
            ]
        elif denial_category == "MISSING_DOCUMENTATION":
            rebuttal_text = (
                f"Payer requested or cited missing documentation under {codes_label} for CPT {cpt}. "
                f"Submit the claim-linked clinical and supporting records to resolve the documentation hold."
            )
            args = [
                f"Attach claim-linked clinical documentation to address {codes_label} for CPT {cpt}.",
            ]
        else:
            billed_note = f" (billed {billed_amount})" if billed_amount is not None else ""
            rebuttal_text = (
                f"Remittance adjustment {codes_label} was applied to CPT {cpt}{billed_note}. "
                f"Dispute guidance is scoped to the documented claim and remittance evidence without inferring unverified underpayment or eligibility."
            )
            args = [
                f"Address {codes_label} for CPT {cpt} using the documented claim and remittance evidence.",
            ]

        if clinical_summary and len(clinical_summary.strip()) > 0:
            rebuttal_text += f"\n\nSupporting Clinical Evidence: {clinical_summary.strip()}"
        if evidence_references:
            refs = ", ".join(f"{r.get('source_type')}:{r.get('source_id')}" for r in evidence_references[:5])
            rebuttal_text += f"\n\nEvidence References: {refs}"

        return rebuttal_text, args, Decimal("0.90"), False
