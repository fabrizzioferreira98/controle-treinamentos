from __future__ import annotations

from backend.src.controle_treinamentos.service_layers.domain_validation import resolve_due_date


class _Cursor:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeDB:
    def __init__(self, periodicidade_meses: int):
        self.periodicidade_meses = periodicidade_meses

    def execute(self, _query, _params):
        return _Cursor({"periodicidade_meses": self.periodicidade_meses})


def test_resolve_due_date_returns_none_for_zero_periodicity():
    db = _FakeDB(periodicidade_meses=0)
    due_date = resolve_due_date(
        db,
        tipo_treinamento_id=7,
        data_realizacao="2026-04-10",
        provided_due_date=None,
        due_date_mode="auto",
    )
    assert due_date is None


def test_resolve_due_date_calculates_when_periodicity_is_positive():
    db = _FakeDB(periodicidade_meses=12)
    due_date = resolve_due_date(
        db,
        tipo_treinamento_id=7,
        data_realizacao="2026-04-10",
        provided_due_date=None,
        due_date_mode="auto",
    )
    assert due_date == "2027-04-10"
