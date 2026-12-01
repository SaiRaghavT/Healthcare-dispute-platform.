"""Synthetic test-only issuer. Never imported by application code."""
from datetime import datetime, timedelta, timezone
from jose import jwt
from pydantic import SecretStr
from app.modules.payer_preidr.config import settings

ISSUER="https://synthetic.invalid/idp"
AUDIENCE="synthetic-py07"
KEY="synthetic-test-key-not-a-real-production-credential"


def configure_identity(monkeypatch):
    for name,value in dict(py07_jwt_issuer=ISSUER,py07_jwt_audience=AUDIENCE,
        py07_jwt_algorithms=("HS256",),py07_jwt_verification_key=SecretStr(KEY),py07_jwt_key_id=None).items():
        monkeypatch.setattr(settings,name,value)


def create_access_token(subject,expires_minutes=30):
    now=datetime.now(timezone.utc)
    return jwt.encode({"sub":subject,"iss":ISSUER,"aud":AUDIENCE,"iat":now,
        "exp":now+timedelta(minutes=expires_minutes)},KEY,algorithm="HS256")
