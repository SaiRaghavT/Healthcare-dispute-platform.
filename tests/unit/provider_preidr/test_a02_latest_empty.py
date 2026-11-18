from unittest.mock import MagicMock
from uuid import uuid4

from backend.app.modules.provider_preidr.api import a02_claim_analysis as api


def test_empty_latest_analysis_is_a_successful_nullable_lookup(monkeypatch):
    calls = []

    def no_analysis(db, *, source_type, source_id):
        calls.append((db, source_type, source_id))
        return None

    monkeypatch.setattr(api, "get_latest_claim_analysis", no_analysis)
    monkeypatch.setattr(api, "_authorize_claim_owner", lambda *args, **kwargs: None)
    fake_db = object()
    fake_principal = MagicMock()
    staged_id = uuid4()
    canonical_id = uuid4()

    assert api.retrieve_latest_staged_analysis(staged_id, principal=fake_principal, db=fake_db) is None
    assert api.retrieve_latest_canonical_analysis(canonical_id, principal=fake_principal, db=fake_db) is None
    assert calls == [
        (fake_db, "STAGED", staged_id),
        (fake_db, "CANONICAL", canonical_id),
    ]

    latest_routes = [
        route for route in api.router.routes
        if route.path.endswith("/analysis/latest")
    ]
    assert len(latest_routes) == 2
    assert all(route.status_code == 200 for route in latest_routes)
    assert all(route.response_model is not None for route in latest_routes)
