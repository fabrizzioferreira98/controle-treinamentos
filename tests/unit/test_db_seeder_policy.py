from __future__ import annotations

import pytest
from flask import Flask

from backend.src.controle_treinamentos.db import seeder


def test_execute_script_blocks_secure_env_without_explicit_seed_flag(monkeypatch):
    app = Flask(__name__)
    app.config["APP_ENV"] = "production"

    monkeypatch.delenv("ALLOW_PRODUCTION_DB_SEED", raising=False)
    monkeypatch.setattr(seeder, "get_db", lambda: (_ for _ in ()).throw(AssertionError("get_db não deveria ser chamado")))

    with app.app_context():
        with pytest.raises(RuntimeError) as exc_info:
            seeder.execute_script()

    assert "ALLOW_PRODUCTION_DB_SEED=1" in str(exc_info.value)
