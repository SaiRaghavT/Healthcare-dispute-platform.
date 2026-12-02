"""Stage 6 synthetic payer journey and hostile transitions; no external action or live DB."""
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID,uuid4
from datetime import timedelta

import pytest
from sqlalchemy import select,func,update,event
from sqlalchemy.orm import Session

from test_py15_protected_api import (
    env,storage,governed,example,trusted_stack,assess,setup_session,command,post,headers,
    MAKER,CHECKER,SUPERVISOR,change_authority,
)
import test_py13_rule_governance as source
from app.modules.payer_preidr.py15_persistence_models import (
    PY15NegotiationEvent,PY15Assessment,PY15AuditEvent,PY15AccessGrant,
)
from app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import NegotiationAssessmentResponse
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from app.modules.payer_preidr.agents.py15_negotiation_strategy import PRODUCTION_NEGOTIATION_REGISTRY


def step(env,a,e,path,actor=MAKER,**fields):
    response=post(env,e,path,command(a,e,**fields),actor=actor)
    assert response.status_code==201,response.text
    return response.json()


def test_complete_payer_journey_through_independent_approval_and_py16(env):
    a,e=setup_session(env)
    assessment=NegotiationAssessmentResponse.model_validate(a['assessment'])
    assert assessment.py05_qpa_context is not None
    assert assessment.py07_eligibility_context is not None
    assert assessment.py08_deadline_context is not None
    assert assessment.py11_batching_context is not None
    assert assessment.financial_context is not None
    assert assessment.py13_triage_context is not None
    assert assessment.strategy=='NEGOTIATE' and assessment.offer_range.status=='AVAILABLE'
    assert assessment.prediction_status=='UNAVAILABLE' and assessment.prediction is None
    assert PRODUCTION_NEGOTIATION_REGISTRY.bundles==()
    e=step(env,a,e,'rounds',round_id='r1',round_number=1)
    offer=step(env,a,e,'offers',round_id='r1',round_number=1,
        amount={'proposed_amount':'20.12345678901234567890123456789012345678','currency':'USD'})
    e=step(env,a,offer,'counteroffers',counteroffer=dict(provider_counteroffer='50',previous_payer_offer='20',
        currency='USD',round_id='r1',round_number=1,timestamp=source.NOW.isoformat()))
    assert e['details']['counteroffer_evaluation']['difference_provider_minus_payer']=='30'
    concession=step(env,a,e,'concessions',round_id='r1',round_number=1,
        concession={'proposed_amount':'20','currency':'USD'})
    assert concession['details']['concession_assessment']['permitted'] is True
    e=step(env,a,concession,'decisions',actor=CHECKER,target_event_id=offer['id'],decision='APPROVE')
    e=step(env,a,e,'decisions',actor=CHECKER,target_event_id=concession['id'],decision='APPROVE')
    e=step(env,a,e,'communications',round_id='r1',round_number=1,
        direction='OUTBOUND_HUMAN_REPORTED',communication_reference='human-channel-observation')
    assert e['send_authorized'] is False
    e=step(env,a,e,'outcomes',outcome='HUMAN_REPORTED_AGREEMENT',external_reference='human-agreement-reference')
    history=env['client'].get(f"/sessions/{e['session_id']}/history",headers=headers(CHECKER))
    assert history.status_code==200,history.text
    assert len(history.json())==9
    assert all(not x['execution_authorized'] and not x['payment_authorized'] and not x['send_authorized'] for x in history.json())
    audit=env['client'].get(f"/disputes/{env['scope'].dispute_id}/audit-events",headers=headers(SUPERVISOR))
    assert audit.status_code==200,audit.text
    assert any('evaluation_snapshot' in item for item in audit.json())
    downstream=run_py16(dict(dispute_id=assessment.dispute_id,assessment_timestamp=source.NOW,
        py05_qpa_result=assessment.py05_qpa_context,py07_eligibility_result=assessment.py07_eligibility_context,
        py08_deadline_result=assessment.py08_deadline_context,py11_batching_result=assessment.py11_batching_context,
        py12_financial_result=assessment.financial_context,py13_triage_result=assessment.py13_triage_context,
        py15_negotiation_result=assessment))
    assert downstream.validation_errors==[]
    assert downstream.is_submission_authorization is False
    assert downstream.overall_status!='READY_FOR_NEXT_STAGE'
    assert PRODUCTION_NEGOTIATION_REGISTRY.bundles==()


def test_stale_approval_and_duplicate_events_do_not_create_extra_decisions(env):
    a,e=setup_session(env)
    e=step(env,a,e,'rounds',round_id='r1',round_number=1)
    offer=step(env,a,e,'offers',round_id='r1',round_number=1,amount={'proposed_amount':'20','currency':'USD'})
    counter=command(a,offer,counteroffer=dict(provider_counteroffer='50',previous_payer_offer='20',currency='USD',
        round_id='r1',round_number=1,timestamp=source.NOW.isoformat()))
    first=post(env,offer,'counteroffers',counter,key='provider-message-1')
    assert first.status_code==201,first.text
    assert post(env,offer,'counteroffers',counter,key='provider-message-1').json()==first.json()
    counter['rationale']='Different payload under same message key'
    assert post(env,offer,'counteroffers',counter,key='provider-message-1').status_code==409
    stale=post(env,offer,'decisions',command(a,offer,target_event_id=offer['id'],decision='APPROVE'),actor=CHECKER)
    assert stale.status_code==409,stale.text
    with Session(env['engine']) as s:
        assert s.scalar(select(func.count()).select_from(PY15NegotiationEvent).where(PY15NegotiationEvent.event_type=='HUMAN_DECISION'))==0
        assert s.scalar(select(func.count()).select_from(PY15NegotiationEvent).where(PY15NegotiationEvent.event_type=='COUNTEROFFER_RECORDED'))==1


def test_concurrent_independent_checkers_have_one_approval_winner(env):
    a,e=setup_session(env)
    e=step(env,a,e,'rounds',round_id='r1',round_number=1)
    offer=step(env,a,e,'offers',round_id='r1',round_number=1,amount={'proposed_amount':'20','currency':'USD'})
    body=command(a,offer,target_event_id=offer['id'],decision='APPROVE')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda actor:post(env,offer,'decisions',body,actor=actor),[CHECKER,SUPERVISOR]))
    assert sorted(r.status_code for r in results)==[201,409],[r.text for r in results]
    with Session(env['engine']) as s:
        assert s.scalar(select(func.count()).select_from(PY15NegotiationEvent).where(PY15NegotiationEvent.event_type=='HUMAN_DECISION'))==1


@pytest.mark.parametrize('mode',['evidence','policy','provider','expired'])
def test_current_authority_loss_prevents_human_approval(env,mode):
    a,e=setup_session(env)
    e=step(env,a,e,'rounds',round_id='r1',round_number=1)
    offer=step(env,a,e,'offers',round_id='r1',round_number=1,amount={'proposed_amount':'20','currency':'USD'})
    if mode=='expired':env['state']['now']=source.NOW+timedelta(hours=3)
    else:env['state']['deny_'+mode]=True
    result=post(env,offer,'decisions',command(a,offer,target_event_id=offer['id'],decision='APPROVE'),actor=CHECKER)
    assert result.status_code in {403,409,503},result.text
    with Session(env['engine']) as s:
        assert s.scalar(select(func.count()).select_from(PY15NegotiationEvent).where(PY15NegotiationEvent.event_type=='HUMAN_DECISION'))==0


def test_approved_amount_cannot_exceed_current_authority_after_policy_change(env):
    a,e=setup_session(env)
    e=step(env,a,e,'rounds',round_id='r1',round_number=1)
    offer=step(env,a,e,'offers',round_id='r1',round_number=1,amount={'proposed_amount':'20','currency':'USD'})
    change_authority(env,maximum_offer_amount='10')
    result=post(env,offer,'decisions',command(a,offer,target_event_id=offer['id'],decision='APPROVE'),actor=CHECKER)
    assert result.status_code==409,result.text
    assert result.json()['error']['code']=='current_policy_unavailable'


def test_other_payer_grants_cannot_read_negotiation_history(env):
    from app.modules.payer_preidr.py07_canonical_models import CanonicalOrganization,CanonicalDispute,CanonicalClaim
    from app.modules.payer_preidr.py15_security import member_key
    a,e=setup_session(env)
    payer,dispute,claim=uuid4(),uuid4(),uuid4()
    with Session(env['engine']) as s:
        s.add(CanonicalOrganization(organization_id=payer,organization_name='Other payer',organization_type='PAYER',is_active=True))
        s.flush()
        s.add(CanonicalDispute(dispute_id=dispute,organization_id=payer,organization_type='PAYER',workflow_side='PAYER'))
        s.flush()
        s.add(CanonicalClaim(dispute_claim_id=claim,dispute_id=dispute,claim_number='OTHER'))
        s.flush()
        s.add(PY15AccessGrant(subject_reference='other-payer-reviewer',dispute_id=dispute,payer_organization_id=payer,
            member_key=member_key(claim,None,'other-cycle'),claim_id=claim,line_id=None,cycle_id='other-cycle',
            permission='history.read',role='REVIEWER',policy_reference='other-authority',active=True,
            valid_until=source.NOW+timedelta(days=1)))
        s.commit()
    result=env['client'].get(f"/sessions/{e['session_id']}/history",headers=headers('other-payer-reviewer'))
    assert result.status_code==404,result.text


def test_counteroffer_precision_at_40_digit_boundary_is_retained_in_api_history(env):
    a,e=setup_session(env)
    e=step(env,a,e,'rounds',round_id='r1',round_number=1)
    e=step(env,a,e,'counteroffers',counteroffer=dict(
        provider_counteroffer='123456789012345678901234567890.123456789',previous_payer_offer='0.000000001',
        currency='USD',round_id='r1',round_number=1,timestamp=source.NOW.isoformat()))
    evaluation=e['details']['counteroffer_evaluation']
    assert evaluation['difference_provider_minus_payer']=='123456789012345678901234567890.123456788'
    assert evaluation['within_configured_limits'] is False and evaluation['may_consider_another_counteroffer'] is None
    assert e['execution_authorized'] is False
    history=env['client'].get(f"/sessions/{e['session_id']}/counteroffers",headers=headers(CHECKER))
    assert history.status_code==200 and history.json()==[e]


def test_human_approval_receipt_failure_rolls_back_and_same_key_recovers(env):
    a,e=setup_session(env)
    e=step(env,a,e,'rounds',round_id='r1',round_number=1)
    offer=step(env,a,e,'offers',round_id='r1',round_number=1,amount={'proposed_amount':'20','currency':'USD'})
    body=command(a,offer,target_event_id=offer['id'],decision='APPROVE')
    with Session(env['engine']) as s:
        before=s.scalar(select(func.count()).select_from(PY15AuditEvent))
    def fail_receipt(conn,cursor,statement,*args):
        if statement.lstrip().upper().startswith('INSERT') and 'PY15_IDEMPOTENCY' in statement.upper():
            raise RuntimeError('synthetic receipt failure after event and audit')
    event.listen(env['engine'],'before_cursor_execute',fail_receipt)
    try:
        response=post(env,offer,'decisions',body,actor=CHECKER,key='human-decision-1')
        assert response.status_code==500,response.text
    finally:event.remove(env['engine'],'before_cursor_execute',fail_receipt)
    with Session(env['engine']) as s:
        assert s.scalar(select(func.count()).select_from(PY15AuditEvent))==before
        assert s.scalar(select(func.count()).select_from(PY15NegotiationEvent).where(PY15NegotiationEvent.event_type=='HUMAN_DECISION'))==0
    response=post(env,offer,'decisions',body,actor=CHECKER,key='human-decision-1')
    assert response.status_code==201,response.text
    assert post(env,offer,'decisions',body,actor=CHECKER,key='human-decision-1').json()==response.json()


def test_raw_audit_column_tampering_is_detected_on_authorized_audit_read(env):
    response=assess(env)
    assert response.status_code==201,response.text
    with env['engine'].begin() as conn:
        conn.exec_driver_sql('DROP TRIGGER py15_audit_events_update')
        conn.exec_driver_sql("UPDATE py15_audit_events SET operation='tampered'")
    response=env['client'].get(f"/disputes/{env['scope'].dispute_id}/audit-events",headers=headers(SUPERVISOR))
    assert response.status_code==503,response.text
    assert response.json()['error']['code']=='audit_integrity'
