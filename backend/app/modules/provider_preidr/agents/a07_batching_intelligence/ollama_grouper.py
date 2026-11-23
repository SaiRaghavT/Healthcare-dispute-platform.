"""Ollama-powered AI candidate batch generator for Agent A07.

Uses local Ollama (llama3.2:latest) or LangChain ChatOllama with strict prompt governance
and deterministic JSON output schema enforcement.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import httpx

from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
    BatchCandidateClaim,
    OllamaBatchProposalResponse,
    ProposedGroupCandidate,
    SimilarityPathway,
)

logger = logging.getLogger(__name__)

A07_SYSTEM_PROMPT = """You are the AI candidate-grouping component of a Federal IDR Batching Intelligence system.

Your task is to propose logical groups of adjudicated healthcare claim items using the structured claim information and the supplied versioned regulatory rule context.

You must identify candidate groups using the three CMS similar-condition pathways when those rules are applicable:
1. SINGLE_PATIENT_ENCOUNTER: Same patient, same encounter, consecutive service dates, same claim form.
2. SAME_OR_COMPARABLE_SERVICE_CODE: Same primary service code or verified comparable CPT/HCPCS code.
3. SPECIALTY_SPECIFIC_CPT_RANGE: Codes falling within the same CMS Category I CPT range (Anesthesiology, Radiology, Pathology/Lab).

You must not invent regulatory rules, provider identities, payer identities, service-code equivalence, dates, or missing evidence.
You must not make final legal or regulatory eligibility decisions.
You must not override deterministic validation results.
If evidence is incomplete or ambiguous, report the ambiguity.

Return machine-readable structured JSON only, matching this exact schema:
{
  "proposed_groups": [
    {
      "candidate_group_id": "candidate-001",
      "claim_ids": ["claim-101", "claim-102"],
      "line_ids": ["line-1", "line-2"],
      "proposed_similarity_pathway": "SAME_OR_COMPARABLE_SERVICE_CODE",
      "candidate_code_relationships": ["93000 <=> G0403"],
      "supporting_facts": ["Same NPI", "Same Payer"],
      "missing_facts": [],
      "potential_conflicts": [],
      "explanation": "Brief rationale for why these claims are grouped."
    }
  ],
  "unassigned_claim_ids": [],
  "review_required_items": []
}

Respond ONLY with the valid JSON object. Do not wrap in markdown fences or include conversational text."""


class OllamaBatchGrouper:
    """Ollama AI service for proposing candidate claim batches."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        custom_caller: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")).rstrip("/")
        self.model = model or os.getenv("OLLAMA_MODEL", "llama3.2:latest")
        self.timeout_seconds = timeout_seconds or float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "120.0"))
        self.custom_caller = custom_caller
        self.prompt_version = "2026.11.v1"

    def is_available(self) -> bool:
        """Check if local Ollama server is running and reachable."""
        try:
            res = httpx.get(f"{self.base_url}/api/tags", timeout=1.5)
            return res.status_code == 200
        except Exception:
            return False

    def propose_candidate_batches(
        self,
        claims: List[BatchCandidateClaim],
        rule_context_description: str,
    ) -> Tuple[OllamaBatchProposalResponse, Dict[str, Any]]:
        """Call Ollama to propose candidate batches from pre-filtered claims."""
        start_time = time.time()
        llm_metadata: Dict[str, Any] = {
            "model_name": self.model,
            "prompt_version": self.prompt_version,
            "used_ai": False,
            "latency_ms": 0,
            "fallback_used": False,
        }

        # Build compact pseudonymous claim context for the model (zero PHI)
        claim_context = []
        all_valid_claim_ids: Set[str] = set()
        all_valid_line_ids: Set[str] = set()

        for c in claims:
            all_valid_claim_ids.add(c.claim_id)
            lines_summary = []
            for line in c.lines:
                all_valid_line_ids.add(line.line_id)
                lines_summary.append({
                    "line_id": line.line_id,
                    "service_code": line.service_code,
                    "service_description": line.service_description,
                    "service_date": str(line.service_date),
                    "modifiers": line.modifiers,
                })
            claim_context.append({
                "claim_id": c.claim_id,
                "provider_npi": c.provider_npi,
                "payer_id": c.payer_id,
                "plan_id": c.plan_id,
                "patient_pseudonym": c.patient_id,
                "encounter_pseudonym": c.encounter_id,
                "claim_form_id": c.claim_form_id,
                "service_lines": lines_summary,
            })

        user_prompt = f"""Regulatory Context:
{rule_context_description}

Claims Data:
{json.dumps(claim_context, indent=2)}

Propose logical candidate batches under the 3 CMS pathways. Ensure no claim or line item is assigned to multiple groups."""

        raw_response: Optional[str] = None
        used_ai = False

        if self.custom_caller:
            try:
                raw_response = self.custom_caller(A07_SYSTEM_PROMPT, user_prompt)
                used_ai = True
            except Exception as e:
                logger.warning(f"Custom LLM caller failed: {e}")
                llm_metadata["error"] = str(e)
        elif self.is_available():
            try:
                # Use langchain_ollama if available, else direct HTTP
                try:
                    from langchain_ollama import ChatOllama
                    from langchain_core.messages import SystemMessage, HumanMessage
                    llm = ChatOllama(
                        base_url=self.base_url,
                        model=self.model,
                        temperature=0.0,
                        timeout=self.timeout_seconds,
                    )
                    messages = [SystemMessage(content=A07_SYSTEM_PROMPT), HumanMessage(content=user_prompt)]
                    ai_msg = llm.invoke(messages)
                    raw_response = ai_msg.content
                    used_ai = True
                except ImportError:
                    payload = {
                        "model": self.model,
                        "messages": [
                            {"role": "system", "content": A07_SYSTEM_PROMPT},
                            {"role": "user", "content": user_prompt},
                        ],
                        "stream": False,
                        "options": {"temperature": 0.0},
                    }
                    res = httpx.post(
                        f"{self.base_url}/api/chat",
                        json=payload,
                        timeout=self.timeout_seconds,
                    )
                    if res.status_code == 200:
                        raw_response = res.json().get("message", {}).get("content", "")
                        used_ai = True
            except Exception as e:
                logger.warning(f"Ollama call failed or timed out: {e}")
                llm_metadata["error"] = str(e)

        elapsed_ms = int((time.time() - start_time) * 1000)
        llm_metadata["latency_ms"] = elapsed_ms
        llm_metadata["used_ai"] = used_ai

        if raw_response and used_ai:
            parsed = self._clean_and_parse_llm_json(raw_response)
            if parsed:
                # Validate that proposed claim IDs and line IDs actually exist
                validated_groups: List[ProposedGroupCandidate] = []
                assigned_lines: Set[str] = set()

                for g in parsed.get("proposed_groups", []):
                    c_ids = [cid for cid in g.get("claim_ids", []) if cid in all_valid_claim_ids]
                    l_ids = [lid for lid in g.get("line_ids", []) if lid in all_valid_line_ids]
                    
                    # Prevent duplicate line assignment in LLM proposal
                    deduped_lines = []
                    for lid in l_ids:
                        if lid not in assigned_lines:
                            deduped_lines.append(lid)
                            assigned_lines.add(lid)
                    
                    if c_ids and deduped_lines:
                        pathway_str = g.get("proposed_similarity_pathway", "UNRESOLVED")
                        try:
                            pathway_enum = SimilarityPathway(pathway_str)
                        except ValueError:
                            pathway_enum = SimilarityPathway.UNRESOLVED

                        validated_groups.append(
                            ProposedGroupCandidate(
                                candidate_group_id=g.get("candidate_group_id", f"candidate-{len(validated_groups)+1}"),
                                claim_ids=c_ids,
                                line_ids=deduped_lines,
                                proposed_similarity_pathway=pathway_enum,
                                candidate_code_relationships=g.get("candidate_code_relationships", []),
                                supporting_facts=g.get("supporting_facts", []),
                                missing_facts=g.get("missing_facts", []),
                                potential_conflicts=g.get("potential_conflicts", []),
                                explanation=g.get("explanation", ""),
                            )
                        )

                unassigned = [cid for cid in all_valid_claim_ids if cid not in {c for g in validated_groups for c in g.claim_ids}]
                return (
                    OllamaBatchProposalResponse(
                        proposed_groups=validated_groups,
                        unassigned_claim_ids=unassigned,
                        review_required_items=parsed.get("review_required_items", []),
                    ),
                    llm_metadata,
                )

        # Fallback to deterministic candidate grouping
        llm_metadata["fallback_used"] = True
        fallback_proposal = self._deterministic_fallback_grouping(claims)
        return (fallback_proposal, llm_metadata)

    def _clean_and_parse_llm_json(self, raw_text: str) -> Optional[Dict[str, Any]]:
        """Extract and parse structured JSON from LLM response text."""
        try:
            # Strip markdown fences if present
            cleaned = re.sub(r"^```(?:json)?\s*", "", raw_text.strip(), flags=re.MULTILINE)
            cleaned = re.sub(r"\s*```$", "", cleaned.strip(), flags=re.MULTILINE)
            
            # Find outermost JSON object
            match = re.search(r"(\{.*\})", cleaned, re.DOTALL)
            if match:
                return json.loads(match.group(1))
            return json.loads(cleaned)
        except Exception as e:
            logger.warning(f"Failed to parse LLM JSON output: {e}. Raw: {raw_text[:200]}")
            return None

    def _deterministic_fallback_grouping(
        self, claims: List[BatchCandidateClaim]
    ) -> OllamaBatchProposalResponse:
        """Deterministic grouping fallback when Ollama is unavailable."""
        groups: List[ProposedGroupCandidate] = []
        assigned_claim_ids: Set[str] = set()

        # Group by (provider_npi, payer_id, plan_id)
        buckets: Dict[Tuple[str, str, Optional[str]], List[BatchCandidateClaim]] = {}
        for c in claims:
            key = (c.provider_npi, c.payer_id, c.plan_id)
            buckets.setdefault(key, []).append(c)

        idx = 1
        for (npi, payer, plan), bucket_claims in buckets.items():
            # Sub-bucket by primary service code
            code_buckets: Dict[str, List[BatchCandidateClaim]] = {}
            for c in bucket_claims:
                codes = {line.service_code for line in c.lines}
                primary = sorted(codes)[0] if codes else "UNKNOWN"
                code_buckets.setdefault(primary, []).append(c)

            for code, code_claims in code_buckets.items():
                c_ids = [c.claim_id for c in code_claims]
                l_ids = [line.line_id for c in code_claims for line in c.lines]
                assigned_claim_ids.update(c_ids)

                groups.append(
                    ProposedGroupCandidate(
                        candidate_group_id=f"det-candidate-{idx:03d}",
                        claim_ids=c_ids,
                        line_ids=l_ids,
                        proposed_similarity_pathway=SimilarityPathway.SAME_OR_COMPARABLE_SERVICE_CODE,
                        candidate_code_relationships=[f"Service Code {code}"],
                        supporting_facts=[f"Same NPI {npi}", f"Same Payer {payer}", f"Identical Code {code}"],
                        missing_facts=[],
                        potential_conflicts=[],
                        explanation=f"Deterministic fallback grouped {len(c_ids)} claims sharing NPI {npi}, Payer {payer}, and Code {code}.",
                    )
                )
                idx += 1

        unassigned = [c.claim_id for c in claims if c.claim_id not in assigned_claim_ids]
        return OllamaBatchProposalResponse(
            proposed_groups=groups,
            unassigned_claim_ids=unassigned,
            review_required_items=[],
        )
