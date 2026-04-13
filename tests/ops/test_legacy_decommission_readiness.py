from __future__ import annotations

from pathlib import Path

from ops.scripts.release import run_legacy_decommission_readiness as readiness


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_static_summary_detects_legacy_flow_outside_allowlist(tmp_path):
    repo = tmp_path
    _write(
        repo / "backend" / "src" / "controle_treinamentos" / "blueprints" / "cadastros" / "routes_treinamentos.py",
        "@action_required(legacy_flow=True)\n",
    )
    _write(
        repo / "backend" / "src" / "controle_treinamentos" / "legacy" / "nova_surface.py",
        "@action_required(legacy_flow=True)\n",
    )

    summary = readiness._build_static_summary(repo)

    assert "backend/src/controle_treinamentos/legacy/nova_surface.py" in summary["legacy_flow_outside_allowlist"]


def test_static_summary_detects_frontend_compat_outside_allowlist(tmp_path):
    repo = tmp_path
    _write(
        repo / "backend" / "src" / "controle_treinamentos" / "blueprints" / "dashboard" / "routes.py",
        "if frontend_compat_enabled():\n    return None\n",
    )
    _write(
        repo / "backend" / "src" / "controle_treinamentos" / "legacy" / "surface.py",
        "if frontend_compat_enabled():\n    return None\n",
    )

    summary = readiness._build_static_summary(repo)

    assert "backend/src/controle_treinamentos/legacy/surface.py" in summary["frontend_compat_outside_allowlist"]


def test_static_summary_detects_training_legacy_permission_outside_allowlist(tmp_path):
    repo = tmp_path
    _write(
        repo / "backend" / "src" / "controle_treinamentos" / "blueprints" / "cadastros" / "routes_treinamentos.py",
        'permission_keys=("treinamentos_legacy:write",)\n',
    )
    _write(
        repo / "backend" / "src" / "controle_treinamentos" / "legacy" / "writer.py",
        'permission_keys=("treinamentos_legacy:write",)\n',
    )

    summary = readiness._build_static_summary(repo)

    assert (
        "backend/src/controle_treinamentos/legacy/writer.py"
        in summary["training_legacy_permission_outside_allowlist"]
    )


def test_evaluate_readiness_fails_when_high_risk_checks_fail(monkeypatch, tmp_path):
    fake_repo = tmp_path
    _write(
        fake_repo / "backend" / "src" / "controle_treinamentos" / "auth.py",
        "def role_required(*roles):\n    return roles\n",
    )
    _write(
        fake_repo / "backend" / "src" / "controle_treinamentos" / "legacy" / "new.py",
        "@action_required(legacy_flow=True)\n",
    )

    monkeypatch.setattr(readiness, "_repo_root", lambda: fake_repo)
    monkeypatch.setattr(
        readiness,
        "_collect_db_metrics",
        lambda **_kwargs: {
            "db_available": True,
            "legacy_write_success_window": 3,
            "legacy_denied_window": 0,
            "legacy_rule_blocked_window": 0,
            "training_classic_create_window": 0,
            "pilotos_autonomo_migracao_total": 0,
            "treinamentos_classico_total": 0,
            "legacy_top_flows_window": [],
        },
    )

    report = readiness.evaluate_readiness(
        window_hours=168,
        max_legacy_writes=0,
        max_training_classic_creates=0,
        max_autonomo_migracao=0,
        require_read_only_mode=False,
    )

    assert report["ready"] is False
    assert "legacy_writes_window" in report["failed_high"]
    assert "legacy_flow_expansion_frozen" in report["failed_high"]
