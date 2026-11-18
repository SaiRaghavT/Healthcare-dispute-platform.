"""Human authentication endpoints. No self-registration is provided."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import (
    AuthPrincipal,
    HumanAuthError,
    _refresh_hash,
    auth_settings,
    get_current_principal,
    login as authenticate,
    logout as revoke_session,
    rotate_refresh_token,
    create_login_csrf_token,
    verify_csrf,
    verify_login_csrf,
)
from backend.app.modules.provider_preidr.models.auth import AppUserSession
from backend.app.modules.provider_preidr.schemas.auth import (
    AuthUserResponse,
    CurrentUserResponse,
    LoginRequest,
    LoginResponse,
)


router = APIRouter(prefix="/api/v1/auth", tags=["Human Authentication"])
REFRESH_COOKIE = "preidr_refresh"
CSRF_COOKIE = "preidr_csrf"
ACCESS_COOKIE = "preidr_access"
LOGIN_CSRF_COOKIE = "preidr_login_csrf"


def _user_payload(principal: AuthPrincipal) -> AuthUserResponse:
    return AuthUserResponse(
        user_id=principal.user_id,
        email=principal.email,
        display_name=principal.display_name,
        roles=sorted(principal.roles),
        permissions=sorted(principal.permissions),
    )


def _set_session_cookies(response: Response, access_token: str, refresh_token: str, csrf_token: str, access_ttl: int) -> None:
    settings = auth_settings()
    cookie_options = {
        "secure": settings.cookie_secure,
        "samesite": settings.cookie_samesite,
        "max_age": settings.refresh_ttl_days * 86400,
    }
    response.set_cookie(REFRESH_COOKIE, refresh_token, httponly=True, path="/api/v1/auth", **cookie_options)
    response.set_cookie(CSRF_COOKIE, csrf_token, httponly=False, path="/", **cookie_options)
    response.set_cookie(ACCESS_COOKIE, access_token, httponly=True, secure=settings.cookie_secure,
                        samesite=settings.cookie_samesite, path="/api/v1", max_age=access_ttl)
    response.delete_cookie(LOGIN_CSRF_COOKIE, path="/", secure=settings.cookie_secure,
                           httponly=False, samesite=settings.cookie_samesite)


def _clear_session_cookies(response: Response) -> None:
    settings = auth_settings()
    for name, path, httponly in ((REFRESH_COOKIE, "/api/v1/auth", True),
                                 (CSRF_COOKIE, "/", False),
                                 (ACCESS_COOKIE, "/api/v1", True),
                                 (LOGIN_CSRF_COOKIE, "/", False)):
        response.delete_cookie(
            name,
            path=path,
            secure=settings.cookie_secure,
            httponly=httponly,
            samesite=settings.cookie_samesite,
        )


def _auth_error(exc: HumanAuthError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
        headers={"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None,
    )


@router.post("/login", response_model=LoginResponse)
def login_endpoint(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    csrf_cookie = request.cookies.get(LOGIN_CSRF_COOKIE)
    csrf_header = request.headers.get("X-CSRF-Token")
    if not verify_login_csrf(csrf_cookie, csrf_header):
        raise HTTPException(status_code=403, detail={"code": "CSRF_VALIDATION_FAILED", "message": "A valid CSRF token is required."})
    try:
        principal, refresh_token, csrf_token, access_token, ttl = authenticate(db, payload.email, payload.password, request)
    except HumanAuthError as exc:
        raise _auth_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_LOGIN", "message": str(exc)}) from exc
    _set_session_cookies(response, access_token, refresh_token, csrf_token, ttl)
    return LoginResponse(expires_in=ttl, user=_user_payload(principal))


@router.get("/csrf", status_code=status.HTTP_204_NO_CONTENT)
def login_csrf(response: Response):
    settings = auth_settings()
    response.set_cookie(LOGIN_CSRF_COOKIE, create_login_csrf_token(), httponly=False,
                        secure=settings.cookie_secure, samesite=settings.cookie_samesite,
                        path="/", max_age=600)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/refresh", response_model=LoginResponse)
def refresh_endpoint(
    request: Request,
    response: Response,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    db: Session = Depends(get_db),
):
    raw_token = request.cookies.get(REFRESH_COOKIE)
    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    if not raw_token:
        _clear_session_cookies(response)
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "A valid refresh session is required."})
    row = db.scalar(select(AppUserSession).where(AppUserSession.refresh_token_hash == _refresh_hash(raw_token)))
    if row is None or not verify_csrf(csrf_cookie, csrf_header, row.csrf_token_hash):
        raise HTTPException(status_code=403, detail={"code": "CSRF_VALIDATION_FAILED", "message": "A valid CSRF token is required."})
    try:
        principal, refresh_token, csrf_token, access_token, ttl = rotate_refresh_token(db, raw_token, request)
    except HumanAuthError as exc:
        _clear_session_cookies(response)
        raise _auth_error(exc) from exc
    _set_session_cookies(response, access_token, refresh_token, csrf_token, ttl)
    return LoginResponse(expires_in=ttl, user=_user_payload(principal))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout_endpoint(
    request: Request,
    response: Response,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    db: Session = Depends(get_db),
):
    raw_token = request.cookies.get(REFRESH_COOKIE)
    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    if raw_token:
        row = db.scalar(select(AppUserSession).where(AppUserSession.refresh_token_hash == _refresh_hash(raw_token)))
        if row is not None and not verify_csrf(csrf_cookie, csrf_header, row.csrf_token_hash):
            raise HTTPException(status_code=403, detail={"code": "CSRF_VALIDATION_FAILED", "message": "A valid CSRF token is required."})
    revoke_session(db, raw_token, request)
    _clear_session_cookies(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=CurrentUserResponse)
def current_user(principal: AuthPrincipal = Depends(get_current_principal)):
    return CurrentUserResponse(
        **_user_payload(principal).model_dump(),
        is_active=principal.is_active,
        created_at=principal.created_at,
        last_login_at=principal.last_login_at,
    )


@router.get("/me/authorization", response_model=AuthUserResponse)
def current_authorization(principal: AuthPrincipal = Depends(get_current_principal)):
    return _user_payload(principal)
