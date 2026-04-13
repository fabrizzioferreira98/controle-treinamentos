from __future__ import annotations

import pytest
from flask import Flask

from backend.src.controle_treinamentos import auth


class _StubUser:
    def __init__(self, *, authenticated: bool, allowed_permissions: set[str] | None = None):
        self.is_authenticated = authenticated
        self.perfil = "operador"
        self._allowed_permissions = allowed_permissions or set()

    def has_permission(self, key: str) -> bool:
        return key in self._allowed_permissions


def _app() -> Flask:
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "unit-test"
    return app


def test_action_required_denied_emits_authorization_observability(monkeypatch):
    app = _app()
    calls: list[tuple[str, dict]] = []
    requirement = auth.AuthorizationRequirement(
        domain="m4_produtividade_competencia",
        action="competencia_close",
        permission_keys=("competencias:close",),
    )
    decision = auth.AuthorizationDecision(
        allowed=False,
        status=403,
        code="forbidden",
        message="Acesso negado para esta operação.",
        requirement=requirement,
    )

    monkeypatch.setattr(auth, "current_user", _StubUser(authenticated=True))
    monkeypatch.setattr(auth, "evaluate_authorization_requirement", lambda _user, _req: decision)
    monkeypatch.setattr(auth, "begin_command_context", lambda **kwargs: calls.append(("begin", kwargs)))
    monkeypatch.setattr(auth, "record_authorization_denied", lambda **kwargs: calls.append(("denied", kwargs)))
    monkeypatch.setattr(auth, "record_exception_attempt", lambda **kwargs: calls.append(("exception", kwargs)))

    protected = auth.action_required(
        domain="m4_produtividade_competencia",
        action="competencia_close",
        permission_keys=("competencias:close",),
    )(lambda: ("ok", 200))

    with app.test_request_context("/api/v1/relatorios/produtividade/competencias/2026-04/transicoes", method="POST", headers={"Accept": "application/json"}):
        response = protected()
        status = app.make_response(response).status_code

    assert status == 403
    assert any(name == "begin" for name, _kwargs in calls)
    denied_calls = [kwargs for name, kwargs in calls if name == "denied"]
    assert denied_calls
    assert denied_calls[-1]["domain"] == "m4_produtividade_competencia"
    assert denied_calls[-1]["action"] == "competencia_close"


def test_action_required_technical_failure_emits_signal(monkeypatch):
    app = _app()
    calls: list[tuple[str, dict]] = []
    requirement = auth.AuthorizationRequirement(
        domain="m1_pessoas_operacionais",
        action="edit",
        permission_keys=("tripulantes:edit",),
    )
    decision = auth.AuthorizationDecision(
        allowed=True,
        status=200,
        code="authz_allowed",
        message="Acesso autorizado.",
        requirement=requirement,
    )

    monkeypatch.setattr(auth, "current_user", _StubUser(authenticated=True))
    monkeypatch.setattr(auth, "evaluate_authorization_requirement", lambda _user, _req: decision)
    monkeypatch.setattr(auth, "begin_command_context", lambda **kwargs: calls.append(("begin", kwargs)))
    monkeypatch.setattr(auth, "record_technical_failure", lambda **kwargs: calls.append(("technical", kwargs)))
    monkeypatch.setattr(auth, "finalize_command_success_if_needed", lambda **kwargs: calls.append(("finalize", kwargs)))

    protected = auth.action_required(
        domain="m1_pessoas_operacionais",
        action="edit",
        permission_keys=("tripulantes:edit",),
    )(lambda: (_ for _ in ()).throw(RuntimeError("boom")))

    with app.test_request_context("/api/v1/cadastros/tripulantes/10", method="PATCH", headers={"Accept": "application/json"}):
        with pytest.raises(RuntimeError):
            protected(tripulante_id=10)

    technical_calls = [kwargs for name, kwargs in calls if name == "technical"]
    assert technical_calls
    assert technical_calls[-1]["code"] == "command_exception"
    assert not [kwargs for name, kwargs in calls if name == "finalize"]


def test_permission_required_skips_trace_for_read_only_get(monkeypatch):
    app = _app()
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(auth, "current_user", _StubUser(authenticated=True, allowed_permissions={"tripulantes:view"}))
    monkeypatch.setattr(auth, "begin_command_context", lambda **kwargs: calls.append(("begin", kwargs)))
    monkeypatch.setattr(auth, "finalize_command_success_if_needed", lambda **kwargs: calls.append(("finalize", kwargs)))

    protected = auth.permission_required("tripulantes:view")(lambda: ("ok", 200))

    with app.test_request_context("/tripulantes", method="GET", headers={"Accept": "application/json"}):
        response = protected()
        status = app.make_response(response).status_code

    assert status == 200
    assert not [kwargs for name, kwargs in calls if name == "begin"]
