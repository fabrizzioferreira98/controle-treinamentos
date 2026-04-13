from __future__ import annotations

from flask import Flask, g

from backend.src.controle_treinamentos.core import command_observability


def _build_app() -> Flask:
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test-secret-key"
    return app


def test_record_business_success_emits_structured_event(monkeypatch):
    app = _build_app()
    persisted: list[dict] = []

    monkeypatch.setattr(command_observability, "_persist_command_event", lambda payload: persisted.append(payload))

    with app.test_request_context("/api/v1/relatorios/produtividade/competencias/2026-04/transicoes", method="POST"):
        g.request_id = "req-obs-001"
        command_observability.begin_command_context(
            domain="m4_produtividade_competencia",
            action="competencia_close",
            exception=False,
            legacy_flow=False,
            permission_keys=("competencias:close",),
        )
        event = command_observability.record_business_success(
            entidade="competencia_produtividade",
            entidade_id=10,
            acao="fechar",
            payload_anterior={"estado": "em_revisao"},
            payload_novo={"estado": "fechada"},
            observacao="Fechamento mensal",
        )

    assert event["resultado"] == "sucesso"
    assert persisted
    assert persisted[-1]["request_id"] == "req-obs-001"
    assert persisted[-1]["dominio"] == "m4_produtividade_competencia"
    assert persisted[-1]["acao"] == "fechar"
    assert persisted[-1]["entidade"] == "competencia_produtividade"
    assert persisted[-1]["entidade_id"] == 10


def test_finalize_success_does_not_duplicate_when_business_success_exists(monkeypatch):
    app = _build_app()
    persisted: list[dict] = []

    monkeypatch.setattr(command_observability, "_persist_command_event", lambda payload: persisted.append(payload))

    with app.test_request_context("/api/v1/cadastros/tripulantes", method="POST"):
        command_observability.begin_command_context(
            domain="m1_pessoas_operacionais",
            action="create",
            permission_keys=("tripulantes:create",),
        )
        command_observability.record_business_success(
            entidade="tripulante",
            entidade_id=33,
            acao="create",
            payload_novo={"id": 33, "nome": "Alice"},
        )
        command_observability.finalize_command_success_if_needed(response_status=200)

    assert len(persisted) == 1
    assert persisted[0]["resultado"] == "sucesso"
    assert persisted[0]["entidade"] == "tripulante"


def test_technical_failure_is_emitted_once_per_command(monkeypatch):
    app = _build_app()
    persisted: list[dict] = []

    monkeypatch.setattr(command_observability, "_persist_command_event", lambda payload: persisted.append(payload))

    with app.test_request_context("/api/v1/operacoes/missoes", method="POST"):
        command_observability.begin_command_context(
            domain="m3_operacoes_missao_pernoite",
            action="create",
            permission_keys=("missoes:create",),
        )
        first = command_observability.record_technical_failure(
            code="command_exception",
            message="Falha inesperada de banco.",
            context={"exception_type": "DatabaseUnavailableError"},
        )
        second = command_observability.record_technical_failure(
            code="command_exception",
            message="Falha repetida.",
        )

    assert first["resultado"] == "falha_tecnica"
    assert second == {}
    assert len(persisted) == 1
    assert persisted[0]["codigo_resultado"] == "command_exception"
