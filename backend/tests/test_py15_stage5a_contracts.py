"""Offline operational request and permission boundaries, before Stage 5B implementation."""
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError
from app.modules.payer_preidr.py15_api_schemas import (
    AssessNegotiationBody,RecordOfferBody,HumanDecisionBody,PY15_ROLE_PERMISSIONS,
)


def command():
    return dict(expected_revision=1,expected_digest='a'*64,assessment_digest='b'*64,
                rationale='Synthetic reviewed proposal',evidence_references=['doc-1'],round_id='r1',round_number=1)


@pytest.mark.parametrize('injected',['actor_reference','policy','registry','financial_authority','handling_tier'])
def test_client_cannot_inject_trusted_authority(injected):
    with pytest.raises(ValidationError):
        AssessNegotiationBody.model_validate(dict(claims=[dict(claim_id=uuid4(),claim_number='C1')],
            negotiation_cycle_id='cycle',correlation_id='corr',**{injected:'untrusted'}))


@pytest.mark.parametrize('amount',['NaN','Infinity','-1',True,0.1,'1e1000000'])
def test_api_rejects_unsafe_money(amount):
    with pytest.raises(ValidationError):
        RecordOfferBody.model_validate(dict(**command(),amount=dict(proposed_amount=amount,currency='USD')))


def test_exact_money_and_independent_role_boundaries():
    amount='123456789012345678901234567890.1234567895'
    body=RecordOfferBody.model_validate(dict(**command(),amount=dict(proposed_amount=amount,currency='USD')))
    assert body.amount.proposed_amount==Decimal(amount)
    assert 'decision.record' not in PY15_ROLE_PERMISSIONS['ASSESSOR']
    assert 'offer.record' not in PY15_ROLE_PERMISSIONS['REVIEWER']
    assert PY15_ROLE_PERMISSIONS['GRANT_ADMIN']==frozenset({'grant.manage','audit.read'})


@pytest.mark.parametrize('revision,digest',[(0,'a'*64),(1,None)])
def test_assessment_cas_tokens_must_be_paired(revision,digest):
    with pytest.raises(ValidationError):
        AssessNegotiationBody.model_validate(dict(claims=[dict(claim_id=uuid4(),claim_number='C1')],
            negotiation_cycle_id='cycle',correlation_id='corr',expected_head_revision=revision,expected_head_digest=digest))


def test_approval_contract_requires_target_and_no_execution_authorization():
    data=command()
    del data['round_id'],data['round_number']
    with pytest.raises(ValidationError):
        HumanDecisionBody.model_validate(dict(**data,decision='APPROVE'))
    with pytest.raises(ValidationError):
        HumanDecisionBody.model_validate(dict(**data,decision='APPROVE',target_event_id=uuid4(),execution_authorized=True))
