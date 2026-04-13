from __future__ import annotations

import pytest

from backend.src.controle_treinamentos.service_layers import domain_validation, produtividade


class _Cursor:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows

    def fetchone(self):
        return self._row

    def fetchall(self):
        if self._rows is not None:
            return self._rows
        if self._row is None:
            return []
        return [self._row]


class _RecordingDB:
    def __init__(self, *, active_auto_rows=None):
        self.calls: list[tuple[str, tuple | None]] = []
        self.active_auto_rows = list(active_auto_rows or [])

    def execute(self, query, params=None):
        normalized = " ".join(query.split())
        self.calls.append((normalized, params))
        if normalized.startswith("SELECT * FROM pernoites_operacionais WHERE missao_id = %s"):
            return _Cursor(rows=self.active_auto_rows)
        if normalized.startswith("INSERT INTO pernoites_operacionais"):
            return _Cursor(
                row={
                    "id": 42,
                    "tripulante_id": params[0],
                    "missao_id": params[1],
                    "data_pernoite": params[2],
                    "tipo_pernoite": params[3],
                    "quantidade": params[4],
                    "observacoes": params[5],
                    "origem": params[6],
                    "estado": params[7],
                    "justificativa": params[8],
                    "substitui_pernoite_id": None,
                }
            )
        return _Cursor()


def test_create_manual_pernoite_requires_justificativa():
    with pytest.raises(ValueError) as exc_info:
        domain_validation.create_manual_pernoite(
            object(),
            tripulante_id=1,
            missao_id=None,
            data_pernoite="2026-04-10",
            tipo_pernoite="cobertura_base",
            quantidade=1,
            observacoes="",
            justificativa="",
        )
    assert "obrigatório" in str(exc_info.value)


def test_create_manual_pernoite_substitui_auto_ativo(monkeypatch):
    db = _RecordingDB()
    monkeypatch.setattr(domain_validation, "validate_pernoite_references", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(domain_validation, "_find_active_pernoite_scope", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(domain_validation, "_find_active_auto_pernoites_scope", lambda *_args, **_kwargs: [11])
    monkeypatch.setattr(
        domain_validation,
        "fetch_pernoite_for_write",
        lambda _db, *, pernoite_id: {
            "id": pernoite_id,
            "origem": "manual",
            "estado": "ativo",
            "substitui_pernoite_id": 11,
        },
    )

    created = domain_validation.create_manual_pernoite(
        db,
        tripulante_id=7,
        missao_id=3,
        data_pernoite="2026-04-12",
        tipo_pernoite="operacional_comum",
        quantidade=2,
        observacoes="registro manual",
        justificativa="Ajuste operacional validado.",
    )

    assert created["id"] == 42
    assert created["substitui_pernoite_id"] == 11
    assert any("SET estado = %s, justificativa = %s WHERE id = ANY(%s)" in query for query, _ in db.calls)
    assert any("SET substitui_pernoite_id = %s WHERE id = %s" in query for query, _ in db.calls)


def test_update_manual_pernoite_rejects_auto_origin(monkeypatch):
    monkeypatch.setattr(
        domain_validation,
        "fetch_pernoite_for_write",
        lambda _db, *, pernoite_id: {"id": pernoite_id, "origem": "auto_missao", "estado": "ativo"},
    )

    with pytest.raises(ValueError) as exc_info:
        domain_validation.update_manual_pernoite(
            object(),
            pernoite_id=99,
            tripulante_id=1,
            missao_id=2,
            data_pernoite="2026-04-12",
            tipo_pernoite="cobertura_base",
            quantidade=1,
            observacoes="",
            justificativa="Tentativa indevida.",
        )

    assert "derivado de missão" in str(exc_info.value)


def test_sync_auto_pernoites_respects_manual_precedence(monkeypatch):
    db = _RecordingDB(
        active_auto_rows=[
            {"id": 101, "tripulante_id": 10},
            {"id": 202, "tripulante_id": 20},
        ]
    )

    def _manual_scope(_db, **kwargs):
        if kwargs.get("tripulante_id") == 10 and kwargs.get("origem") == "manual":
            return {"id": 900}
        return None

    monkeypatch.setattr(domain_validation, "_find_active_pernoite_scope", _manual_scope)

    domain_validation._sync_auto_pernoites_for_missao(
        db,
        missao_id=77,
        tripulante_ids=[10, 20],
        data_pernoite="2026-04-13",
        tipo_pernoite="cobertura_base",
        quantidade=1,
    )

    updates = [call for call in db.calls if call[0].startswith("UPDATE pernoites_operacionais")]
    inserts = [call for call in db.calls if call[0].startswith("INSERT INTO pernoites_operacionais")]
    assert not inserts
    assert any(params and params[-1] == 101 for _, params in updates)
    assert any(params and params[-1] == 202 for _, params in updates)


def test_produtividade_bundle_filters_pernoites_by_estado_ativo():
    class _ProdDB:
        def __init__(self):
            self.queries: list[str] = []

        def execute(self, query, params=None):
            normalized = " ".join(query.split())
            self.queries.append(normalized)
            if "FROM produtividade_regras" in normalized:
                return _Cursor(
                    rows=[
                        {
                            "categoria_operacional": "A",
                            "funcao_operacional": "comandante",
                            "piso_minimo_mensal": 0,
                            "valor_missao": 0,
                            "valor_pernoite_cobertura": 0,
                            "valor_idioma_mensal": 0,
                            "valor_instrutor_mensal": 0,
                            "valor_checador_mensal": 0,
                        }
                    ]
                )
            if "FROM produtividade_parametros" in normalized:
                return _Cursor(rows=[])
            return _Cursor(rows=[])

    db = _ProdDB()
    produtividade.ProdutividadeEngine(db).build_bundle(competencia="2026-04", tripulante_ids=[7])

    pernoite_queries = [query for query in db.queries if "FROM pernoites_operacionais p" in query]
    assert pernoite_queries
    assert "p.estado = 'ativo'" in pernoite_queries[0]
