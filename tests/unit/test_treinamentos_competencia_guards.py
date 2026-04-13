from __future__ import annotations

import pytest

from backend.src.controle_treinamentos.application import training_program, treinamentos
from backend.src.controle_treinamentos.application.training_program import TrainingProgramValidationError
from backend.src.controle_treinamentos.application.treinamentos import TreinamentoConflictError
from backend.src.controle_treinamentos.application.tripulantes import TripulanteValidationError
from backend.src.controle_treinamentos.service_layers.competencia_lifecycle import CompetenciaLifecycleError


def test_save_treinamento_propagates_competencia_block(monkeypatch):
    monkeypatch.setattr(treinamentos, "get_db", lambda: object())
    monkeypatch.setattr(treinamentos, "fetch_treinamento_detail", lambda _db, treinamento_id=None: None)
    monkeypatch.setattr(
        treinamentos,
        "_parse_training_payload",
        lambda payload, current_training=None: {
            "tripulante_id": 7,
            "equipamento_id": 3,
            "tipo_treinamento_id": 2,
            "data_realizacao": "2026-04-01",
            "data_vencimento": "2026-10-01",
            "due_date_mode": "manual",
            "observacao": "",
        },
    )

    def _raise_closed(*_args, **_kwargs):
        raise CompetenciaLifecycleError(
            "Competência 2026-04 fechada.",
            code="competencia_fechada_mutation_blocked",
            status=409,
        )

    monkeypatch.setattr(treinamentos, "assert_competencias_mutable", _raise_closed)

    with pytest.raises(TripulanteValidationError) as exc_info:
        treinamentos.save_treinamento({})

    assert exc_info.value.code == "competencia_fechada_mutation_blocked"
    assert exc_info.value.status == 409


def test_delete_treinamento_propagates_competencia_block(monkeypatch):
    monkeypatch.setattr(treinamentos, "get_db", lambda: object())
    monkeypatch.setattr(
        treinamentos,
        "fetch_treinamento_detail",
        lambda _db, treinamento_id: {"id": treinamento_id, "data_realizacao": "2026-04-15", "data_vencimento": "2026-10-15"},
    )

    def _raise_closed(*_args, **_kwargs):
        raise CompetenciaLifecycleError(
            "Competência 2026-04 fechada.",
            code="competencia_fechada_mutation_blocked",
            status=409,
        )

    monkeypatch.setattr(treinamentos, "assert_competencias_mutable", _raise_closed)

    with pytest.raises(TreinamentoConflictError) as exc_info:
        treinamentos.delete_treinamento(treinamento_id=99)

    assert exc_info.value.code == "competencia_fechada_mutation_blocked"
    assert exc_info.value.status == 409


def test_training_program_guard_wraps_lifecycle_error(monkeypatch):
    def _raise_closed(*_args, **_kwargs):
        raise CompetenciaLifecycleError(
            "Competência 2026-04 fechada.",
            code="competencia_fechada_mutation_blocked",
            status=409,
        )

    monkeypatch.setattr(training_program, "assert_competencias_mutable", _raise_closed)

    with pytest.raises(TrainingProgramValidationError) as exc_info:
        training_program._assert_training_competencias_mutable(
            object(),
            competencias=["2026-04"],
            command_label="teste",
        )

    assert exc_info.value.code == "competencia_fechada_mutation_blocked"
    assert exc_info.value.status == 409


def test_upload_treinamento_attachment_blocks_em_revisao(monkeypatch):
    monkeypatch.setattr(treinamentos, "get_db", lambda: object())
    monkeypatch.setattr(
        treinamentos,
        "fetch_treinamento_detail",
        lambda _db, treinamento_id: {
            "id": treinamento_id,
            "tripulante_id": 7,
            "tripulante_nome": "Tripulante QA",
            "data_realizacao": "2026-04-11",
            "data_vencimento": "2026-10-11",
        },
    )

    def _raise_review(*_args, **kwargs):
        assert kwargs["allow_in_review"] is False
        raise CompetenciaLifecycleError(
            "Competência 2026-04 em revisão.",
            code="competencia_em_revisao_requires_governance",
            status=409,
        )

    monkeypatch.setattr(treinamentos, "assert_competencias_mutable", _raise_review)

    with pytest.raises(TripulanteValidationError) as exc_info:
        treinamentos.upload_treinamento_attachment(
            {},
            treinamento_id=88,
            enviado_por=99,
        )

    assert exc_info.value.code == "competencia_em_revisao_requires_governance"
    assert exc_info.value.status == 409


def test_delete_treinamento_attachment_blocks_em_revisao(monkeypatch):
    monkeypatch.setattr(treinamentos, "get_db", lambda: object())
    monkeypatch.setattr(
        treinamentos,
        "fetch_treinamento_detail",
        lambda _db, treinamento_id: {
            "id": treinamento_id,
            "tripulante_id": 7,
            "tripulante_nome": "Tripulante QA",
            "data_realizacao": "2026-04-11",
            "data_vencimento": "2026-10-11",
        },
    )

    def _raise_review(*_args, **kwargs):
        assert kwargs["allow_in_review"] is False
        raise CompetenciaLifecycleError(
            "Competência 2026-04 em revisão.",
            code="competencia_em_revisao_requires_governance",
            status=409,
        )

    monkeypatch.setattr(treinamentos, "assert_competencias_mutable", _raise_review)

    with pytest.raises(TreinamentoConflictError) as exc_info:
        treinamentos.delete_treinamento_attachment(treinamento_id=88, anexo_id=3)

    assert exc_info.value.code == "competencia_em_revisao_requires_governance"
    assert exc_info.value.status == 409
