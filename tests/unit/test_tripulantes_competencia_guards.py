from __future__ import annotations

import pytest

from backend.src.controle_treinamentos.application import tripulantes
from backend.src.controle_treinamentos.application.tripulantes import (
    TripulanteConflictError,
    TripulanteValidationError,
)
from backend.src.controle_treinamentos.service_layers.competencia_lifecycle import CompetenciaLifecycleError


def test_save_tripulante_update_blocks_when_competencia_is_locked(monkeypatch):
    monkeypatch.setattr(tripulantes, "get_db", lambda: object())
    monkeypatch.setattr(
        tripulantes,
        "_parse_tripulante_payload",
        lambda payload: {
            "nome": "Tripulante QA",
            "cpf": "123.456.789-09",
            "licenca_anac": "ANAC001",
            "email": "qa@example.com",
            "telefone": "",
            "base": "Belém",
            "status": "Ativo",
            "funcao_operacional": "Comandante",
            "categoria_operacional": "A",
            "observacoes": "",
            "ativo": True,
            "sdea_ativo": False,
            "instrutor_ativo": False,
            "checador_ativo": False,
            "elegivel_adicional_excepcional": False,
            "submitted_photo": None,
        },
    )
    monkeypatch.setattr(tripulantes, "fetch_tripulante_for_write", lambda _db, tripulante_id: {"id": tripulante_id, "cpf": "000"})
    monkeypatch.setattr(tripulantes, "find_tripulante_by_cpf", lambda _db, _cpf, exclude_id=None: None)

    def _raise_locked(*_args, **_kwargs):
        raise CompetenciaLifecycleError(
            "Competência 2026-04 fechada.",
            code="competencia_fechada_mutation_blocked",
            status=409,
        )

    monkeypatch.setattr(tripulantes, "assert_tripulante_mutation_allowed", _raise_locked)

    with pytest.raises(TripulanteConflictError) as exc_info:
        tripulantes.save_tripulante({}, tripulante_id=7)

    assert exc_info.value.code == "competencia_fechada_mutation_blocked"
    assert exc_info.value.status == 409


def test_delete_tripulante_blocks_when_competencia_is_locked(monkeypatch):
    monkeypatch.setattr(tripulantes, "get_db", lambda: object())
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_delete_target",
        lambda _db, tripulante_id: {
            "id": tripulante_id,
            "nome": "Tripulante QA",
            "cpf": "123",
            "licenca_anac": "ANAC001",
            "base": "Belém",
            "status": "Ativo",
            "ativo": 1,
            "foto_storage_ref": None,
        },
    )

    def _raise_locked(*_args, **_kwargs):
        raise CompetenciaLifecycleError(
            "Competência 2026-04 em revisão.",
            code="competencia_em_revisao_requires_governance",
            status=409,
        )

    monkeypatch.setattr(tripulantes, "assert_tripulante_mutation_allowed", _raise_locked)

    with pytest.raises(TripulanteConflictError) as exc_info:
        tripulantes.delete_tripulante(tripulante_id=11)

    assert exc_info.value.code == "competencia_em_revisao_requires_governance"
    assert exc_info.value.status == 409


def test_delete_tripulante_hard_blocks_when_history_exists(monkeypatch):
    monkeypatch.setattr(tripulantes, "get_db", lambda: object())
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_delete_target",
        lambda _db, tripulante_id: {
            "id": tripulante_id,
            "nome": "Tripulante QA",
            "cpf": "123",
            "licenca_anac": "ANAC001",
            "base": "Belém",
            "status": "Afastado",
            "ativo": 0,
            "foto_storage_ref": None,
        },
    )
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_dependencies",
        lambda _db, tripulante_id: {"treinamentos": 1},
    )
    monkeypatch.setattr(tripulantes, "assert_tripulante_mutation_allowed", lambda *_args, **_kwargs: {})

    with pytest.raises(TripulanteConflictError) as exc_info:
        tripulantes.delete_tripulante_hard_command(tripulante_id=22)

    assert exc_info.value.code == "tripulante_hard_delete_blocked_by_history"
    assert exc_info.value.status == 409


def test_delete_tripulante_hard_requires_inactive(monkeypatch):
    monkeypatch.setattr(tripulantes, "get_db", lambda: object())
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_delete_target",
        lambda _db, tripulante_id: {
            "id": tripulante_id,
            "nome": "Tripulante QA",
            "cpf": "123",
            "licenca_anac": "ANAC001",
            "base": "Belém",
            "status": "Ativo",
            "ativo": 1,
            "foto_storage_ref": None,
        },
    )
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_dependencies",
        lambda _db, tripulante_id: {
            "treinamentos": 0,
            "missoes": 0,
            "pernoites": 0,
            "adicionais": 0,
            "conferencias": 0,
            "arquivos_file": 0,
        },
    )
    monkeypatch.setattr(tripulantes, "assert_tripulante_mutation_allowed", lambda *_args, **_kwargs: {})

    with pytest.raises(TripulanteConflictError) as exc_info:
        tripulantes.delete_tripulante_hard_command(tripulante_id=23)

    assert exc_info.value.code == "tripulante_hard_delete_requires_inactive"
    assert exc_info.value.status == 409


def test_reactivate_tripulante_rejects_afastado_status(monkeypatch):
    monkeypatch.setattr(tripulantes, "get_db", lambda: object())
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_for_write",
        lambda _db, tripulante_id: {
            "id": tripulante_id,
            "nome": "Tripulante QA",
            "cpf": "123",
            "licenca_anac": "ANAC001",
            "base": "Belém",
            "status": "Afastado",
            "ativo": 0,
        },
    )
    monkeypatch.setattr(tripulantes, "assert_tripulante_mutation_allowed", lambda *_args, **_kwargs: {})

    with pytest.raises(TripulanteValidationError):
        tripulantes.reactivate_tripulante_command(tripulante_id=24, status="Afastado")


def test_apply_tripulante_projection_updates_via_canonical_writer(monkeypatch):
    db = object()
    captured = {}
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_for_write",
        lambda _db, tripulante_id: {
            "id": tripulante_id,
            "nome": "Tripulante QA",
            "cpf": "123",
            "licenca_anac": "ANAC001",
            "base": "Belém",
            "status": "Ativo",
            "ativo": 1,
        },
    )
    monkeypatch.setattr(tripulantes, "assert_tripulante_mutation_allowed", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(tripulantes, "ensure_base_exists", lambda *_args, **_kwargs: {"id": 1, "nome": "Belém"})
    monkeypatch.setattr(
        tripulantes,
        "update_tripulante_projection_fields",
        lambda *_args, **kwargs: captured.update({"projection": kwargs}),
    )
    monkeypatch.setattr(
        tripulantes,
        "sync_linked_pilot_from_tripulante",
        lambda *_args, **kwargs: captured.update({"pilot_sync": kwargs}),
    )
    monkeypatch.setattr(tripulantes, "audit_event", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_detail",
        lambda _db, tripulante_id: {"id": tripulante_id, "status": "Folga", "ativo": True},
    )

    detail = tripulantes.apply_tripulante_projection_command(
        db=db,
        tripulante_id=7,
        nome="Tripulante QA",
        base_nome="Belém",
        status_text="Folga",
        command_label="ajuste operacional",
    )

    assert detail["id"] == 7
    assert captured["projection"]["tripulante_id"] == 7
    assert captured["projection"]["status"] == "Folga"
    assert captured["pilot_sync"]["status_text"] == "Folga"


def test_delete_tripulante_without_history_inactivates_before_hard_delete(monkeypatch):
    monkeypatch.setattr(tripulantes, "get_db", lambda: object())
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_delete_target",
        lambda _db, tripulante_id: {
            "id": tripulante_id,
            "nome": "Tripulante QA",
            "cpf": "123",
            "licenca_anac": "ANAC001",
            "base": "Belém",
            "status": "Ativo",
            "ativo": 1,
            "foto_storage_ref": None,
        },
    )
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_dependencies",
        lambda _db, tripulante_id: {
            "treinamentos": 0,
            "missoes": 0,
            "pernoites": 0,
            "adicionais": 0,
            "conferencias": 0,
            "arquivos_file": 0,
        },
    )
    monkeypatch.setattr(
        tripulantes,
        "inactivate_tripulante_command",
        lambda **kwargs: {"operation": "inactivated", "message": "ok", "tripulante": {"id": kwargs["tripulante_id"]}},
    )
    monkeypatch.setattr(
        tripulantes,
        "delete_tripulante_hard_command",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("hard delete should not run on first delete")),
    )

    result = tripulantes.delete_tripulante(tripulante_id=30)
    assert result["operation"] == "inactivated"


def test_delete_tripulante_inactive_without_history_requires_explicit_hard_command(monkeypatch):
    monkeypatch.setattr(tripulantes, "get_db", lambda: object())
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_delete_target",
        lambda _db, tripulante_id: {
            "id": tripulante_id,
            "nome": "Tripulante QA",
            "cpf": "123",
            "licenca_anac": "ANAC001",
            "base": "Belém",
            "status": "Afastado",
            "ativo": 0,
            "foto_storage_ref": None,
        },
    )
    monkeypatch.setattr(
        tripulantes,
        "fetch_tripulante_dependencies",
        lambda _db, tripulante_id: {
            "treinamentos": 0,
            "missoes": 0,
            "pernoites": 0,
            "adicionais": 0,
            "conferencias": 0,
            "arquivos_file": 0,
        },
    )
    monkeypatch.setattr(
        tripulantes,
        "inactivate_tripulante_command",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("inactivate should not run for already inactive tripulante")),
    )
    monkeypatch.setattr(
        tripulantes,
        "delete_tripulante_hard_command",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("hard delete must require explicit endpoint")),
    )

    with pytest.raises(TripulanteConflictError) as exc_info:
        tripulantes.delete_tripulante(tripulante_id=31)

    assert exc_info.value.code == "tripulante_hard_delete_requires_explicit_command"
    assert exc_info.value.status == 409
