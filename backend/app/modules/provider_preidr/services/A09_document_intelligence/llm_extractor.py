"""LLM-powered document intelligence extractor for Agent A09.

Extracts semantic document classifications, clinical acuity, medical necessity rationales,
unstructured denial explanations, and CARC/RARC codes using generative AI models
(Google Gemini, OpenAI, or injected mock callers) with structured JSON schemas.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Callable, Dict, List, Optional
from decimal import Decimal

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from pydantic import BaseModel, Field

from backend.app.modules.provider_preidr.agents.a09_document_intelligence.schemas import (
    ExtractedEntity,
)

logger = logging.getLogger(__name__)


class LLMDocumentAnalysisSchema(BaseModel):
    """Pydantic schema for structured LLM document intelligence output."""

    document_type: str = Field(
        default="OTHER",
        description="Classified document category: CLINICAL_RECORD, EOB, CONTRACT, IDR_NOTICE, DENIAL_LETTER, or OTHER.",
    )
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    classification_rationale: str = Field(default="")
    clinical_summary: Optional[str] = Field(default=None)
    medical_necessity_rationale: Optional[str] = Field(default=None)
    patient_acuity: Optional[str] = Field(default=None)
    denial_reasons: List[str] = Field(default_factory=list)
    carc_codes: List[str] = Field(default_factory=list)
    rarc_codes: List[str] = Field(default_factory=list)
    financial_amounts: Dict[str, str] = Field(default_factory=dict)


_SYSTEM_PROMPT = """You are a senior US Healthcare Revenue Cycle Management (RCM) and No Surprises Act (NSA) dispute specialist.
Analyze the provided healthcare document text and extract structured intelligence in valid JSON format matching this schema:
{
  "document_type": "CLINICAL_RECORD | EOB | CONTRACT | IDR_NOTICE | DENIAL_LETTER | OTHER",
  "confidence": 0.95,
  "classification_rationale": "One-sentence reason for classification",
  "clinical_summary": "Brief summary of patient encounter or dispute context",
  "medical_necessity_rationale": "Clinical rationale explaining treatment severity and necessity",
  "patient_acuity": "High / Medium / Low / Emergency",
  "denial_reasons": ["List of payer denial or downcoding justifications"],
  "carc_codes": ["e.g. 45, 96"],
  "rarc_codes": ["e.g. N56, MA01"],
  "financial_amounts": {"billed": "12500.00", "allowed": "1800.00", "paid": "1200.00"}
}
Respond ONLY with the valid JSON object. No conversational filler or markdown fences."""


class LLMDocumentIntelligenceService:
    """Service orchestrating AI LLM calls for document understanding."""

    def __init__(
        self,
        llm_caller: Optional[Callable[[str], str]] = None,
        model_name: Optional[str] = None,
    ) -> None:
        self.custom_caller = llm_caller
        self.model_name = model_name or os.getenv("PREIDR_LLM_MODEL", "gemini-2.5-flash")

    def is_available(self) -> bool:
        """Check if an active LLM provider or custom caller is configured."""
        if self.custom_caller is not None:
            return True
        return bool(
            os.getenv("XAI_API_KEY")
            or os.getenv("GROK_API_KEY")
            or os.getenv("GEMINI_API_KEY")
            or os.getenv("GOOGLE_API_KEY")
            or os.getenv("OPENAI_API_KEY")
        )

    def _call_llm(self, prompt: str) -> str:
        """Execute raw LLM call against configured provider."""
        if self.custom_caller:
            return self.custom_caller(prompt)

        # 1. Grok / Groq Provider (OpenAI SDK Compatible)
        llm_key = os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY") or os.getenv("GROQ_API_KEY")
        if llm_key:
            try:
                import openai
                
                # Auto-detect Groq LPU (keys starting with 'gsk_') vs xAI Grok
                if llm_key.startswith("gsk_"):
                    base_url = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
                    default_model = "openai/gpt-oss-120b"
                else:
                    base_url = os.getenv("XAI_BASE_URL", "https://api.x.ai/v1")
                    default_model = "grok-2-latest"

                model = os.getenv("GROK_MODEL", os.getenv("XAI_MODEL", os.getenv("GROQ_MODEL", default_model)))

                client = openai.OpenAI(
                    api_key=llm_key,
                    base_url=base_url,
                )
                response = client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                )
                return response.choices[0].message.content or "{}"
            except Exception as exc:
                logger.error(f"Grok/Groq LLM call failed: {exc}")
                raise

        # 2. Google Gemini Provider
        gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if gemini_key:
            try:
                from google import genai
                client = genai.Client(api_key=gemini_key)
                response = client.models.generate_content(
                    model=self.model_name,
                    contents=[_SYSTEM_PROMPT, prompt],
                )
                return response.text or "{}"
            except Exception as exc:
                logger.error(f"Gemini LLM call failed: {exc}")
                raise

        # 3. OpenAI Provider
        openai_key = os.getenv("OPENAI_API_KEY")
        if openai_key:
            try:
                import openai
                client = openai.OpenAI(api_key=openai_key)
                response = client.chat.completions.create(
                    model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                    messages=[
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                )
                return response.choices[0].message.content or "{}"
            except Exception as exc:
                logger.error(f"OpenAI LLM call failed: {exc}")
                raise

        raise RuntimeError("No LLM API key configured (GEMINI_API_KEY or OPENAI_API_KEY).")

    def analyze_document_text(
        self,
        text: str,
        page_number: int = 1,
    ) -> tuple[str, Decimal, List[ExtractedEntity]]:
        """
        Invoke LLM to analyze document text and return classification and entities.
        
        Returns:
            (document_type, confidence, list_of_extracted_entities)
        """
        if not text or not text.strip():
            return "OTHER", Decimal("0.0"), []

        # If LLM is not configured, return empty to allow deterministic fallback
        if not self.is_available():
            return "OTHER", Decimal("0.0"), []

        # Truncate prompt text to avoid oversize context on giant docs
        prompt_input = text[:6000]

        try:
            raw_response = self._call_llm(prompt_input)
            
            # Clean possible markdown wrapping ```json ... ```
            clean_json = raw_response.strip()
            if clean_json.startswith("```"):
                clean_json = re.sub(r"^```(?:json)?\s*", "", clean_json)
                clean_json = re.sub(r"\s*```$", "", clean_json)

            data = json.loads(clean_json)
            parsed = LLMDocumentAnalysisSchema(**data)
        except Exception as exc:
            logger.warning(f"Failed to parse LLM document response: {exc}")
            return "OTHER", Decimal("0.0"), []

        entities: List[ExtractedEntity] = []
        conf_dec = Decimal(str(round(parsed.confidence, 2)))

        # Add clinical entities
        if parsed.clinical_summary:
            entities.append(
                ExtractedEntity(
                    field_name="clinical_summary",
                    extracted_value=parsed.clinical_summary,
                    confidence=conf_dec,
                    page_number=page_number,
                    source_context="LLM_CLINICAL_ANALYSIS",
                )
            )

        if parsed.medical_necessity_rationale:
            entities.append(
                ExtractedEntity(
                    field_name="medical_necessity",
                    extracted_value=parsed.medical_necessity_rationale,
                    confidence=conf_dec,
                    page_number=page_number,
                    source_context="LLM_MEDICAL_NECESSITY",
                )
            )

        if parsed.patient_acuity:
            entities.append(
                ExtractedEntity(
                    field_name="patient_acuity",
                    extracted_value=parsed.patient_acuity,
                    confidence=conf_dec,
                    page_number=page_number,
                    source_context="LLM_ACUITY_ASSESSMENT",
                )
            )

        # Add denial reason entities
        for denial in parsed.denial_reasons:
            entities.append(
                ExtractedEntity(
                    field_name="denial_reason",
                    extracted_value=denial,
                    confidence=conf_dec,
                    page_number=page_number,
                    source_context="LLM_DENIAL_EXTRACTION",
                )
            )

        # Add CARC / RARC code entities
        for carc in parsed.carc_codes:
            clean_carc = re.sub(r"[^\w-]", "", carc).strip()
            entities.append(
                ExtractedEntity(
                    field_name="carc",
                    extracted_value=clean_carc,
                    confidence=conf_dec,
                    page_number=page_number,
                    source_context="LLM_CODE_EXTRACTION",
                )
            )

        for rarc in parsed.rarc_codes:
            clean_rarc = re.sub(r"[^\w-]", "", rarc).strip()
            entities.append(
                ExtractedEntity(
                    field_name="rarc",
                    extracted_value=clean_rarc,
                    confidence=conf_dec,
                    page_number=page_number,
                    source_context="LLM_CODE_EXTRACTION",
                )
            )

        # Add financial amount entities
        for field, amt in parsed.financial_amounts.items():
            entities.append(
                ExtractedEntity(
                    field_name=f"{field}_amount",
                    extracted_value=str(amt),
                    confidence=conf_dec,
                    page_number=page_number,
                    source_context="LLM_FINANCIAL_EXTRACTION",
                )
            )

        return parsed.document_type, conf_dec, entities
