from __future__ import annotations

from datetime import datetime

import pytest

from backend.src.controle_treinamentos.service_layers import competencia_lifecycle


class _Cursor:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeDB:
    def __init__(self):
        self._rows: dict[str, dict] = {}
        self._next_id = 1

    def _ensure_row(self, competencia: str):
        if competencia in self._rows:
            return
        now = datetime(2026, 4, 13, 10, 0, 0)
        self._rows[competencia] = {
            "id": self._next_id,
            "competencia": competencia,
            "estado": "aberta",
            "motivo_transicao": None,
            "revisao_iniciada_em": None,
            "revisao_iniciada_por": None,
            "fechada_em": None,
            "fechada_por": None,
            "reaberta_em": None,
            "reaberta_por": None,
            "criada_em": now,
            "atualizada_em": now,
        }
        self._next_id += 1

    def execute(self, query, params=()):
        normalized_query = " ".join(str(query).split()).lower()

        if normalized_query.startswith("insert into produtividade_competencias"):
            competencia = str(params[0])
            self._ensure_row(competencia)
            return _Cursor()

        if normalized_query.startswith("select") and "from produtividade_competencias" in normalized_query:
            competencia = str(params[0])
            return _Cursor(self._rows.get(competencia))

        if normalized_query.startswith("update produtividade_competencias"):
            target_state = str(params[0])
            motivo = params[1]
            action = str(params[2])
            user_id = int(params[4])
            competencia = str(params[-1])
            self._ensure_row(competencia)
            row = self._rows[competencia]
            now = datetime(2026, 4, 13, 10, 0, 0)
            row["estado"] = target_state
            row["motivo_transicao"] = motivo
            if action == "iniciar_revisao":
                row["revisao_iniciada_em"] = now
                row["revisao_iniciada_por"] = user_id
            if action == "fechar":
                row["fechada_em"] = now
                row["fechada_por"] = user_id
            if action == "reabrir":
                row["reaberta_em"] = now
                row["reaberta_por"] = user_id
            row["atualizada_em"] = now
            return _Cursor()

        raise AssertionError(f"Query inesperada no teste: {query}")


def test_assert_competencias_mutable_blocks_closed_competencia():
    db = _FakeDB()
    competencia_lifecycle.ensure_competencia_row(db, competencia="2026-04")
    db._rows["2026-04"]["estado"] = "fechada"

    with pytest.raises(competencia_lifecycle.CompetenciaLifecycleError) as exc_info:
        competencia_lifecycle.assert_competencias_mutable(
            db,
            competencias=["2026-04"],
            command_label="teste de mutacao",
        )

    assert exc_info.value.code == "competencia_fechada_mutation_blocked"
    assert exc_info.value.status == 409


def test_assert_competencias_mutable_blocks_em_revisao_by_default():
    db = _FakeDB()
    competencia_lifecycle.ensure_competencia_row(db, competencia="2026-04")
    db._rows["2026-04"]["estado"] = "em_revisao"

    with pytest.raises(competencia_lifecycle.CompetenciaLifecycleError) as exc_info:
        competencia_lifecycle.assert_competencias_mutable(
            db,
            competencias=["2026-04"],
            command_label="teste em revisão",
        )

    assert exc_info.value.code == "competencia_em_revisao_requires_governance"
    assert exc_info.value.status == 409


def test_assert_competencias_mutable_allows_em_revisao_when_explicit():
    db = _FakeDB()
    competencia_lifecycle.ensure_competencia_row(db, competencia="2026-04")
    db._rows["2026-04"]["estado"] = "em_revisao"

    states = competencia_lifecycle.assert_competencias_mutable(
        db,
        competencias=["2026-04"],
        command_label="checkpoint",
        allow_in_review=True,
    )

    assert states["2026-04"]["estado"] == "em_revisao"


def test_transition_requires_governance_for_close():
    db = _FakeDB()

    with pytest.raises(competencia_lifecycle.CompetenciaLifecycleError) as exc_info:
        competencia_lifecycle.transition_competencia_state(
            db,
            competencia="2026-04",
            action="fechar",
            user_id=99,
            actor_profile="operador",
        )

    assert exc_info.value.code == "competencia_governance_required"
    assert exc_info.value.status == 403


def test_transition_reabrir_requires_justificativa():
    db = _FakeDB()
    db._ensure_row("2026-04")
    db._rows["2026-04"]["estado"] = "fechada"

    with pytest.raises(competencia_lifecycle.CompetenciaLifecycleError) as exc_info:
        competencia_lifecycle.transition_competencia_state(
            db,
            competencia="2026-04",
            action="reabrir",
            user_id=1,
            actor_profile="gestora",
            justificativa="",
        )

    assert exc_info.value.code == "competencia_reopen_requires_reason"
    assert exc_info.value.status == 400


def test_transition_updates_state_and_records_audit(monkeypatch):
    db = _FakeDB()
    audit_calls: list[dict] = []
    monkeypatch.setattr(competencia_lifecycle, "record_audit_event", lambda _db, **kwargs: audit_calls.append(kwargs))

    closed = competencia_lifecycle.transition_competencia_state(
        db,
        competencia="2026-04",
        action="fechar",
        user_id=7,
        actor_profile="gestora",
    )

    assert closed["acao"] == "fechar"
    assert closed["competencia"]["estado"] == "fechada"
    assert closed["competencia"]["fechada_por"] == 7
    assert audit_calls[-1]["acao"] == "fechar"

    reopened = competencia_lifecycle.transition_competencia_state(
        db,
        competencia="2026-04",
        action="reabrir",
        user_id=7,
        actor_profile="gestora",
        justificativa="Ajuste operacional autorizado",
    )

    assert reopened["acao"] == "reabrir"
    assert reopened["competencia"]["estado"] == "reaberta"
    assert reopened["competencia"]["reaberta_por"] == 7
    assert audit_calls[-1]["acao"] == "reabrir"
    assert len(audit_calls) == 2


def test_assert_competencias_mutable_emits_block_event(monkeypatch):
    db = _FakeDB()
    db._ensure_row("2026-04")
    db._rows["2026-04"]["estado"] = "fechada"
    blocked_calls: list[dict] = []

    monkeypatch.setattr(
        competencia_lifecycle,
        "record_state_blocked",
        lambda **kwargs: blocked_calls.append(kwargs),
    )

    with pytest.raises(competencia_lifecycle.CompetenciaLifecycleError):
        competencia_lifecycle.assert_competencias_mutable(
            db,
            competencias=["2026-04"],
            command_label="ajuste de missão",
        )

    assert blocked_calls
    assert blocked_calls[-1]["code"] == "competencia_fechada_mutation_blocked"


def test_transition_invalid_action_emits_rule_rejected(monkeypatch):
    db = _FakeDB()
    rejected_calls: list[dict] = []

    monkeypatch.setattr(
        competencia_lifecycle,
        "record_rule_rejected",
        lambda **kwargs: rejected_calls.append(kwargs),
    )

    with pytest.raises(competencia_lifecycle.CompetenciaLifecycleError):
        competencia_lifecycle.transition_competencia_state(
            db,
            competencia="2026-04",
            action="acao_inexistente",
            user_id=1,
            actor_profile="gestora",
        )

    assert rejected_calls
    assert rejected_calls[-1]["code"] == "competencia_transition_invalid_action"
