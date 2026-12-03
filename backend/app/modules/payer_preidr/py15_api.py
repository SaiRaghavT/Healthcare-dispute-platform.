"""Protected negotiation history and human decisions; no external execution integrations."""
from datetime import datetime,timezone,date
from decimal import Decimal
from uuid import UUID

from fastapi import FastAPI,Depends,Header,HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ValidationError
from sqlalchemy.exc import SQLAlchemyError

from .py07_security import api_error,utc
from .py15_db import get_py15_db
from .py15_security import require_py15_subject
from .py15_api_schemas import (
    AssessNegotiationBody,OpenNegotiationSessionBody,RecordRoundBody,RecordOfferBody,
    RecordCounterofferBody,EvaluateConcessionBody,HumanDecisionBody,CommunicationBody,OutcomeBody,
)
from .py15_persistence_service import (
    assess_op,open_session_op,mutation_op,read_assessment_op,read_history_op,list_assessments_op,read_audit_op,
)

py15_app=FastAPI(title='Protected PY-15 negotiation decision support',version='0.1.0')


def get_py15_clock():return lambda:datetime.now(timezone.utc)
def get_py15_runtime_provider():return None
def get_py15_provider_verifier():return None
def get_py15_evidence_provider():return None
def get_py15_policy_verifier():return None
def get_py15_grant_provider():return None


def key_header(value:str=Header(alias='Idempotency-Key',min_length=1,max_length=128)):
    if not value.strip() or value!=value.strip():raise api_error(422,'invalid_idempotency_key','A bounded nonblank Idempotency-Key is required.')
    return value


def operation_context(actor=Depends(require_py15_subject),session=Depends(get_py15_db),clock=Depends(get_py15_clock),
    runtime=Depends(get_py15_runtime_provider),provider=Depends(get_py15_provider_verifier),
    evidence=Depends(get_py15_evidence_provider),policy=Depends(get_py15_policy_verifier),grant=Depends(get_py15_grant_provider)):
    now=clock()
    if now.tzinfo is None or now.utcoffset() is None:raise api_error(503,'clock_unavailable','Trusted clock unavailable.')
    return dict(session=session,actor=actor,now=utc(now),clock=clock,
        providers=(runtime,provider,evidence,policy),grant_provider=grant)


def json_value(value):
    if isinstance(value,BaseModel):return json_value(value.model_dump(mode='python'))
    if isinstance(value,Decimal):return str(value)
    if isinstance(value,(UUID,datetime,date)):return value.isoformat() if hasattr(value,'isoformat') else str(value)
    if isinstance(value,dict):return {str(k):json_value(v) for k,v in value.items()}
    if isinstance(value,(list,tuple,set,frozenset)):return [json_value(v) for v in value]
    return value


def respond(value,status=200):return JSONResponse(json_value(value),status_code=status)


@py15_app.exception_handler(HTTPException)
async def http_error(_request,exc):
    detail=exc.detail if isinstance(exc.detail,dict) else {'code':'request_failed','message':'Negotiation operation unavailable.'}
    return JSONResponse({'error':detail},status_code=exc.status_code,headers=exc.headers)


@py15_app.exception_handler(RequestValidationError)
async def invalid_input(_request,_exc):
    return JSONResponse({'error':{'code':'invalid_input','message':'Negotiation request validation failed.'}},status_code=422)


@py15_app.exception_handler(SQLAlchemyError)
@py15_app.exception_handler(ValidationError)
@py15_app.exception_handler(ValueError)
async def unavailable(_request,_exc):
    return JSONResponse({'error':{'code':'negotiation_unavailable','message':'Negotiation storage or trusted context unavailable.'}},status_code=503)


@py15_app.exception_handler(Exception)
async def failed(_request,_exc):
    return JSONResponse({'error':{'code':'negotiation_failed','message':'Negotiation operation failed.'}},status_code=500)


@py15_app.post('/disputes/{dispute_id}/assessments',status_code=201)
def create_assessment(dispute_id:UUID,body:AssessNegotiationBody,key=Depends(key_header),ctx=Depends(operation_context)):
    return respond(assess_op(dispute_id=dispute_id,body=body,key=key,**ctx),201)


@py15_app.get('/disputes/{dispute_id}/assessments')
def list_assessments(dispute_id:UUID,ctx=Depends(operation_context)):
    return respond(list_assessments_op(ctx['session'],ctx['actor'],dispute_id,ctx['now'],ctx['providers'][2],ctx['grant_provider'],ctx['clock']))


@py15_app.get('/assessments/{identifier}')
def get_assessment(identifier:UUID,ctx=Depends(operation_context)):
    return respond(read_assessment_op(ctx['session'],ctx['actor'],identifier,ctx['now'],ctx['providers'][2],ctx['grant_provider'],ctx['clock']))


@py15_app.post('/disputes/{dispute_id}/sessions',status_code=201)
def create_session(dispute_id:UUID,body:OpenNegotiationSessionBody,key=Depends(key_header),ctx=Depends(operation_context)):
    return respond(open_session_op(dispute_id=dispute_id,body=body,key=key,**ctx),201)


@py15_app.get('/sessions/{identifier}/history')
def get_history(identifier:UUID,ctx=Depends(operation_context)):
    return respond(read_history_op(ctx['session'],ctx['actor'],identifier,ctx['now'],ctx['providers'][2],ctx['grant_provider'],ctx['clock']))


@py15_app.get('/sessions/{identifier}')
def get_session(identifier:UUID,ctx=Depends(operation_context)):
    events=read_history_op(ctx['session'],ctx['actor'],identifier,ctx['now'],ctx['providers'][2],ctx['grant_provider'],ctx['clock'])
    return respond(dict(session_id=identifier,revision=events[-1]['revision'],digest=events[-1]['digest'],
        assessment_id=events[0]['assessment_id'],execution_authorized=False))


@py15_app.get('/disputes/{dispute_id}/audit-events')
def get_audit(dispute_id:UUID,ctx=Depends(operation_context)):
    return respond(read_audit_op(ctx['session'],ctx['actor'],dispute_id,ctx['now'],ctx['providers'][2],ctx['grant_provider'],ctx['clock']))


def command_endpoint(model,event_type):
    def endpoint(identifier:UUID,body:model,key=Depends(key_header),ctx=Depends(operation_context)):
        return respond(mutation_op(identifier=identifier,event_type=event_type,body=body,key=key,**ctx),201)
    endpoint.__name__='record_'+event_type.lower()
    return endpoint


def history_endpoint(event_type):
    def endpoint(identifier:UUID,ctx=Depends(operation_context)):
        records=read_history_op(ctx['session'],ctx['actor'],identifier,ctx['now'],ctx['providers'][2],ctx['grant_provider'],ctx['clock'])
        return respond([record for record in records if record['event_type']==event_type])
    endpoint.__name__='history_'+event_type.lower()
    return endpoint


for path,model,kind in (
    ('rounds',RecordRoundBody,'ROUND_OPEN'),('offers',RecordOfferBody,'OFFER_RECORDED'),
    ('counteroffers',RecordCounterofferBody,'COUNTEROFFER_RECORDED'),
    ('concessions',EvaluateConcessionBody,'CONCESSION_EVALUATED'),('decisions',HumanDecisionBody,'HUMAN_DECISION'),
    ('communications',CommunicationBody,'COMMUNICATION_RECORDED'),('outcomes',OutcomeBody,'OUTCOME_RECORDED'),
):
    py15_app.add_api_route('/sessions/{identifier}/'+path,command_endpoint(model,kind),methods=['POST'],status_code=201)
    py15_app.add_api_route('/sessions/{identifier}/'+path,history_endpoint(kind),methods=['GET'])
