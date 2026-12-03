"""Authenticated PY-15 operations. Client metadata never supplies policy or trust."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator

from .agents.py12_financial_exposure.integration_schemas import CanonicalClaimSelection
from .agents.py15_negotiation_strategy.schemas import CounterofferRequest, ConcessionRequest

Digest = Annotated[StrictStr,Field(pattern=r'^[0-9a-f]{64}$')]
Identifier = Annotated[StrictStr,Field(min_length=1,max_length=256)]

PY15_ROLE_PERMISSIONS = {
    'GRANT_ADMIN':frozenset({'grant.manage','audit.read'}),
    'ASSESSOR':frozenset({'assessment.execute','assessment.read','session.create','history.read','offer.record',
                         'counteroffer.record','concession.evaluate','communication.record','outcome.record'}),
    'REVIEWER':frozenset({'assessment.read','history.read','decision.record'}),
    'SUPERVISOR':frozenset({'assessment.execute','assessment.read','session.create','history.read','offer.record',
                          'counteroffer.record','concession.evaluate','communication.record','outcome.record',
                          'decision.record','audit.read'}),
}


class APIModel(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,str_strip_whitespace=True)


class AssessNegotiationBody(APIModel):
    claims:tuple[CanonicalClaimSelection,...]=Field(min_length=1,max_length=100)
    negotiation_cycle_id:Identifier
    correlation_id:Identifier
    expected_head_revision:StrictInt=Field(default=0,ge=0)
    expected_head_digest:Digest|None=None

    @model_validator(mode='after')
    def coherent_scope(self):
        if len({c.claim_id for c in self.claims})!=len(self.claims):
            raise ValueError('duplicate claim selection')
        lines=[l for c in self.claims for l in c.line_ids]
        if len(set(lines))!=len(lines):
            raise ValueError('duplicate line selection')
        if (self.expected_head_revision==0)!=(self.expected_head_digest is None):
            raise ValueError('paired assessment CAS revision and digest required')
        return self


class OpenNegotiationSessionBody(APIModel):
    assessment_id:UUID
    assessment_digest:Digest


class SessionCommand(APIModel):
    expected_revision:StrictInt=Field(ge=1)
    expected_digest:Digest
    assessment_digest:Digest
    rationale:StrictStr=Field(min_length=1,max_length=4000)
    evidence_references:tuple[Identifier,...]=Field(min_length=1,max_length=200)

    @model_validator(mode='after')
    def unique_evidence(self):
        if len(set(self.evidence_references))!=len(self.evidence_references):
            raise ValueError('duplicate evidence references')
        return self


class RecordRoundBody(SessionCommand):
    round_id:Identifier
    round_number:StrictInt=Field(ge=1)


class RecordOfferBody(RecordRoundBody):
    amount:ConcessionRequest  # shared exact finite nonnegative amount and currency validation


class RecordCounterofferBody(SessionCommand):
    counteroffer:CounterofferRequest


class EvaluateConcessionBody(RecordRoundBody):
    concession:ConcessionRequest


class HumanDecisionBody(SessionCommand):
    target_event_id:UUID
    decision:Literal['APPROVE','REJECT']


class CommunicationBody(RecordRoundBody):
    direction:Literal['INBOUND','OUTBOUND_DRAFT','OUTBOUND_HUMAN_REPORTED']
    communication_reference:Identifier


class OutcomeBody(SessionCommand):
    outcome:Literal['UNRESOLVED','HUMAN_REPORTED_AGREEMENT','WITHDRAWN','CLOSED']
    external_reference:Identifier
