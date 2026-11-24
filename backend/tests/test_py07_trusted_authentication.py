"""Synthetic JWT trust tests: test signing helpers are never application imports."""
import time
from unittest.mock import Mock
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization
from fastapi import HTTPException
from jose import jwt
from pydantic import SecretStr
import pytest

from app.modules.payer_preidr.config import settings
from app.modules.payer_preidr.py07_security import require_py07_subject
from py07_test_identity import configure_identity, create_access_token, ISSUER, AUDIENCE, KEY


@pytest.fixture(autouse=True)
def trust(monkeypatch):
    configure_identity(monkeypatch)


def claims(**changes):
    now=int(time.time())
    return {"iss":ISSUER,"aud":AUDIENCE,"sub":"synthetic-subject","iat":now,"exp":now+300,**changes}


def test_valid_trusted_subject_is_opaque_and_preserved():
    assert require_py07_subject(create_access_token("opaque-subject-001"))=="opaque-subject-001"


@pytest.mark.parametrize("field,value", [("iss","https://untrusted.invalid"),("aud","another-service"),
    ("exp",0),("exp",True),("iat",True),("iat",9999999999),("sub"," "),("sub",7),
    ("sub"," a"),("aud",[]),("nbf",9999999999),("nbf",True)])
def test_invalid_claims_are_rejected(field,value):
    with pytest.raises(HTTPException) as error:
        require_py07_subject(jwt.encode(claims(**{field:value}),KEY,algorithm="HS256"))
    assert error.value.status_code==401


@pytest.mark.parametrize("field",["iss","aud","sub","exp","iat"])
def test_required_claims(field):
    payload=claims();payload.pop(field)
    with pytest.raises(HTTPException) as error:
        require_py07_subject(jwt.encode(payload,KEY,algorithm="HS256"))
    assert error.value.status_code==401


@pytest.mark.parametrize("header",[{"alg":"none"},{"alg":"HS512"},{"jku":"https://untrusted.invalid/key"},
    {"jwk":{"kty":"oct","k":"fake"}},{"x5u":"https://untrusted.invalid/key"},{"crit":["untrusted"]}])
def test_untrusted_headers(header):
    # The altered alg cases use actual alternate/unsigned encodings.
    if header.get("alg")=="none":
        from jose.utils import base64url_encode
        import json
        token=b".".join([base64url_encode(json.dumps(header).encode()),base64url_encode(json.dumps(claims()).encode()),b""]).decode()
    else:
        token=jwt.encode(claims(),KEY,algorithm=header.get("alg","HS256"),headers=header)
    with pytest.raises(HTTPException) as error:
        require_py07_subject(token)
    assert error.value.status_code==401


@pytest.mark.parametrize("field,value",[("py07_jwt_issuer",None),("py07_jwt_issuer","http://untrusted.invalid"),
    ("py07_jwt_audience",None),("py07_jwt_algorithms",()),("py07_jwt_algorithms",("none",)),
    ("py07_jwt_algorithms",("HS256","RS256")),("py07_jwt_verification_key",None),
    ("py07_jwt_verification_key",SecretStr("short"))])
def test_unconfigured_trust_fails_closed(monkeypatch,field,value):
    monkeypatch.setattr(settings,field,value)
    with pytest.raises(HTTPException) as error:
        require_py07_subject(create_access_token("synthetic"))
    assert error.value.status_code==503
    assert "short" not in str(error.value.detail)


def test_configured_key_id_is_pinned(monkeypatch):
    monkeypatch.setattr(settings,"py07_jwt_key_id","approved-key")
    with pytest.raises(HTTPException):
        require_py07_subject(jwt.encode(claims(),KEY,algorithm="HS256",headers={"kid":"untrusted-key"}))
    assert require_py07_subject(jwt.encode(claims(),KEY,algorithm="HS256",headers={"kid":"approved-key"}))=="synthetic-subject"


def test_rsa_verification_and_algorithm_confusion_rejection(monkeypatch):
    private=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    public=private.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    private_pem=private.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    monkeypatch.setattr(settings,"py07_jwt_algorithms",("RS256",))
    monkeypatch.setattr(settings,"py07_jwt_verification_key",SecretStr(public))
    assert require_py07_subject(jwt.encode(claims(),private_pem,algorithm="RS256"))=="synthetic-subject"
    with pytest.raises(HTTPException) as error:
        require_py07_subject(jwt.encode(claims(),KEY,algorithm="HS256"))
    assert error.value.status_code==401
    monkeypatch.setattr(settings,"py07_jwt_algorithms",("HS256",))
    with pytest.raises(HTTPException) as error:
        require_py07_subject(create_access_token("synthetic"))
    assert error.value.status_code==503


def test_missing_token_is_401_even_when_configuration_missing(monkeypatch):
    monkeypatch.setattr(settings,"py07_jwt_issuer",None)
    with pytest.raises(HTTPException) as error:
        require_py07_subject(None)
    assert error.value.status_code==401
