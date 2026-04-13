from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ReadinessCheck:
    name: str
    ok: bool
    severity: str
    observed: int | str
    threshold: int | str | None
    detail: str


ALLOWED_LEGACY_FLOW_FILES = {
    "backend/src/controle_treinamentos/api/http/cadastros/routes.py",
    "backend/src/controle_treinamentos/blueprints/cadastros/routes_treinamentos.py",
    "backend/src/controle_treinamentos/core/security.py",
    "backend/src/controle_treinamentos/auth.py",
}

ALLOWED_FRONTEND_COMPAT_FILES = {
    "backend/src/controle_treinamentos/blueprints/cadastros/routes.py",
    "backend/src/controle_treinamentos/blueprints/cadastros/routes_treinamentos.py",
    "backend/src/controle_treinamentos/blueprints/dashboard/routes.py",
    "backend/src/controle_treinamentos/blueprints/relatorios/routes.py",
    "backend/src/controle_treinamentos/core/frontend_routes.py",
}

ALLOWED_TRAINING_LEGACY_PERMISSION_FILES = {
    "backend/src/controle_treinamentos/api/http/cadastros/routes.py",
    "backend/src/controle_treinamentos/blueprints/cadastros/routes_treinamentos.py",
    "backend/src/controle_treinamentos/auth.py",
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _iter_python_files(root: Path):
    for path in root.rglob("*.py"):
        parts = set(path.parts)
        if "__pycache__" in parts:
            continue
        if ".venv" in parts:
            continue
        yield path


def _collect_marker_files(root: Path, marker: str) -> list[str]:
    matches: list[str] = []
    for file_path in _iter_python_files(root):
        try:
            content = file_path.read_text(encoding="utf-8")
        except OSError:
            continue
        if marker in content:
            matches.append(str(file_path.relative_to(root)).replace("\\", "/"))
    return sorted(matches)


def _collect_db_metrics(*, window_hours: int) -> dict:
    try:
        from backend.src.controle_treinamentos import create_app
        from backend.src.controle_treinamentos.db import get_db
    except Exception as exc:
        return {
            "db_available": False,
            "db_error": f"import_error:{exc.__class__.__name__}",
        }

    app = create_app()
    with app.app_context():
        db = get_db()

        def count(query: str, params: tuple = ()) -> int:
            row = db.execute(query, params).fetchone()
            return int((row or {}).get("total") or 0)

        metrics: dict[str, object] = {"db_available": True}
        metrics["legacy_write_success_window"] = count(
            """
            SELECT COUNT(*) AS total
            FROM auditoria_comandos_sensiveis
            WHERE fluxo_legado = TRUE
              AND resultado = 'sucesso'
              AND TRIM(COALESCE(acao, '')) <> ''
              AND LOWER(TRIM(COALESCE(acao, ''))) <> 'view'
              AND ocorrido_em >= NOW() - make_interval(hours => %s)
            """,
            (int(window_hours),),
        )
        metrics["legacy_denied_window"] = count(
            """
            SELECT COUNT(*) AS total
            FROM auditoria_comandos_sensiveis
            WHERE fluxo_legado = TRUE
              AND resultado = 'negado_autorizacao'
              AND ocorrido_em >= NOW() - make_interval(hours => %s)
            """,
            (int(window_hours),),
        )
        metrics["legacy_rule_blocked_window"] = count(
            """
            SELECT COUNT(*) AS total
            FROM auditoria_comandos_sensiveis
            WHERE fluxo_legado = TRUE
              AND resultado IN ('bloqueado_estado', 'recusado_regra')
              AND ocorrido_em >= NOW() - make_interval(hours => %s)
            """,
            (int(window_hours),),
        )
        metrics["training_classic_create_window"] = count(
            """
            SELECT COUNT(*) AS total
            FROM auditoria_eventos
            WHERE entidade = 'treinamento'
              AND acao = 'create'
              AND COALESCE(payload_novo->>'origem_modelo', '') = 'classico_compat'
              AND realizado_em >= NOW() - make_interval(hours => %s)
            """,
            (int(window_hours),),
        )
        metrics["pilotos_autonomo_migracao_total"] = count(
            """
            SELECT COUNT(*) AS total
            FROM pilotos
            WHERE origem_vinculo = 'autonomo_migracao'
            """
        )
        metrics["treinamentos_classico_total"] = count(
            """
            SELECT COUNT(*) AS total
            FROM treinamentos
            WHERE origem_modelo = 'classico_compat'
            """
        )
        top_rows = db.execute(
            """
            SELECT
                COALESCE(NULLIF(TRIM(dominio), ''), 'unknown_domain') AS dominio,
                COALESCE(NULLIF(TRIM(acao), ''), 'unknown_action') AS acao,
                COUNT(*) AS total
            FROM auditoria_comandos_sensiveis
            WHERE fluxo_legado = TRUE
              AND ocorrido_em >= NOW() - make_interval(hours => %s)
            GROUP BY dominio, acao
            ORDER BY total DESC, dominio, acao
            LIMIT 20
            """,
            (int(window_hours),),
        ).fetchall()
        metrics["legacy_top_flows_window"] = [
            {
                "dominio": row.get("dominio"),
                "acao": row.get("acao"),
                "total": int(row.get("total") or 0),
            }
            for row in top_rows or []
        ]
        return metrics


def _build_static_summary(repo_root: Path) -> dict:
    legacy_flow_files = _collect_marker_files(repo_root / "backend", "legacy_flow=True")
    training_legacy_permission_files = _collect_marker_files(repo_root / "backend", "treinamentos_legacy:write")
    role_required_files = [
        path
        for path in _collect_marker_files(repo_root / "backend", "role_required(")
        if path != "src/controle_treinamentos/auth.py"
    ]
    compat_redirect_files = _collect_marker_files(repo_root / "backend", "frontend_compat_enabled(")

    legacy_flow_outside_allowlist = []
    for relative_path in legacy_flow_files:
        normalized = f"backend/{relative_path}"
        if normalized not in ALLOWED_LEGACY_FLOW_FILES:
            legacy_flow_outside_allowlist.append(normalized)

    frontend_compat_outside_allowlist = []
    for relative_path in compat_redirect_files:
        normalized = f"backend/{relative_path}"
        if normalized not in ALLOWED_FRONTEND_COMPAT_FILES:
            frontend_compat_outside_allowlist.append(normalized)

    training_legacy_permission_outside_allowlist = []
    for relative_path in training_legacy_permission_files:
        normalized = f"backend/{relative_path}"
        if normalized not in ALLOWED_TRAINING_LEGACY_PERMISSION_FILES:
            training_legacy_permission_outside_allowlist.append(normalized)

    return {
        "legacy_flow_files": [f"backend/{path}" for path in legacy_flow_files],
        "legacy_flow_outside_allowlist": sorted(legacy_flow_outside_allowlist),
        "role_required_files_outside_auth": [f"backend/{path}" for path in role_required_files],
        "frontend_compat_files": [f"backend/{path}" for path in compat_redirect_files],
        "frontend_compat_outside_allowlist": sorted(frontend_compat_outside_allowlist),
        "training_legacy_permission_files": [f"backend/{path}" for path in training_legacy_permission_files],
        "training_legacy_permission_outside_allowlist": sorted(training_legacy_permission_outside_allowlist),
    }


def evaluate_readiness(
    *,
    window_hours: int,
    max_legacy_writes: int,
    max_training_classic_creates: int,
    max_autonomo_migracao: int,
    require_read_only_mode: bool,
) -> dict:
    repo_root = _repo_root()
    static_summary = _build_static_summary(repo_root)
    db_metrics = _collect_db_metrics(window_hours=window_hours)

    legacy_mode = str(os.getenv("LEGACY_FLOW_WRITE_MODE", "enabled") or "").strip().lower() or "enabled"
    authz_matrix_enforced = (os.getenv("AUTHZ_ENFORCE_ROLE_MATRIX", "0") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }

    checks: list[ReadinessCheck] = []

    checks.append(
        ReadinessCheck(
            name="legacy_flow_expansion_frozen",
            ok=len(static_summary["legacy_flow_outside_allowlist"]) == 0,
            severity="high",
            observed=len(static_summary["legacy_flow_outside_allowlist"]),
            threshold=0,
            detail="Não permitir novos legacy_flow=True fora da allowlist de compatibilidade transitória.",
        )
    )
    checks.append(
        ReadinessCheck(
            name="frontend_compat_expansion_frozen",
            ok=len(static_summary["frontend_compat_outside_allowlist"]) == 0,
            severity="high",
            observed=len(static_summary["frontend_compat_outside_allowlist"]),
            threshold=0,
            detail="Não permitir novas superfícies de redirect compat fora da allowlist transitória.",
        )
    )
    checks.append(
        ReadinessCheck(
            name="training_legacy_permission_expansion_frozen",
            ok=len(static_summary["training_legacy_permission_outside_allowlist"]) == 0,
            severity="high",
            observed=len(static_summary["training_legacy_permission_outside_allowlist"]),
            threshold=0,
            detail="Não permitir expansão de treinamentos_legacy:write fora dos adapters transitórios autorizados.",
        )
    )
    checks.append(
        ReadinessCheck(
            name="role_required_residual_usage",
            ok=len(static_summary["role_required_files_outside_auth"]) == 0,
            severity="high",
            observed=len(static_summary["role_required_files_outside_auth"]),
            threshold=0,
            detail="Não manter role_required como autoridade paralela fora do bridge em auth.py.",
        )
    )

    if not db_metrics.get("db_available"):
        checks.append(
            ReadinessCheck(
                name="database_metrics_available",
                ok=False,
                severity="high",
                observed=str(db_metrics.get("db_error") or "db_unavailable"),
                threshold="db_available",
                detail="Métricas de uso real do legado exigem DATABASE_URL e acesso ao banco.",
            )
        )
    else:
        checks.extend(
            [
                ReadinessCheck(
                    name="legacy_writes_window",
                    ok=int(db_metrics.get("legacy_write_success_window") or 0) <= int(max_legacy_writes),
                    severity="high",
                    observed=int(db_metrics.get("legacy_write_success_window") or 0),
                    threshold=int(max_legacy_writes),
                    detail="Exigir zero (ou limite explícito) de writes legados bem-sucedidos na janela observável.",
                ),
                ReadinessCheck(
                    name="training_classic_create_window",
                    ok=int(db_metrics.get("training_classic_create_window") or 0) <= int(max_training_classic_creates),
                    severity="high",
                    observed=int(db_metrics.get("training_classic_create_window") or 0),
                    threshold=int(max_training_classic_creates),
                    detail="Fluxo clássico deve reduzir para compatibilidade residual controlada antes do corte.",
                ),
                ReadinessCheck(
                    name="pilotos_autonomo_migracao_residual",
                    ok=int(db_metrics.get("pilotos_autonomo_migracao_total") or 0) <= int(max_autonomo_migracao),
                    severity="medium",
                    observed=int(db_metrics.get("pilotos_autonomo_migracao_total") or 0),
                    threshold=int(max_autonomo_migracao),
                    detail="Autônomo de migração em M1 deve ter trilha explícita e horizonte de encerramento.",
                ),
            ]
        )

    if require_read_only_mode:
        checks.append(
            ReadinessCheck(
                name="legacy_mode_read_only_or_disabled",
                ok=legacy_mode in {"read_only", "disabled"},
                severity="high",
                observed=legacy_mode,
                threshold="read_only|disabled",
                detail="Antes do cutover final, legado deve operar no mínimo em modo read_only.",
            )
        )

    checks.append(
        ReadinessCheck(
            name="authz_role_matrix_enforced",
            ok=bool(authz_matrix_enforced),
            severity="medium",
            observed=bool(authz_matrix_enforced),
            threshold=True,
            detail="M5 deve operar com AUTHZ_ENFORCE_ROLE_MATRIX ativo no ciclo final de descomissionamento.",
        )
    )

    failed_high = [check for check in checks if not check.ok and check.severity == "high"]
    failed_any = [check for check in checks if not check.ok]
    ready = len(failed_high) == 0

    return {
        "ready": ready,
        "window_hours": int(window_hours),
        "legacy_mode": legacy_mode,
        "checks": [
            {
                "name": item.name,
                "ok": item.ok,
                "severity": item.severity,
                "observed": item.observed,
                "threshold": item.threshold,
                "detail": item.detail,
            }
            for item in checks
        ],
        "failed_high": [item.name for item in failed_high],
        "failed_any": [item.name for item in failed_any],
        "static_summary": static_summary,
        "db_metrics": db_metrics,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Valida prontidão para descomissionamento seguro do legado.")
    parser.add_argument("--window-hours", type=int, default=168, help="Janela observável em horas (padrão: 168h).")
    parser.add_argument("--max-legacy-writes", type=int, default=0, help="Máximo de writes legados permitidos na janela.")
    parser.add_argument(
        "--max-training-classic-creates",
        type=int,
        default=0,
        help="Máximo de criações clássicas de treinamento permitidas na janela.",
    )
    parser.add_argument(
        "--max-autonomo-migracao",
        type=int,
        default=0,
        help="Máximo de pilotos em autonomo_migracao aceito para corte final.",
    )
    parser.add_argument(
        "--require-read-only-mode",
        action="store_true",
        help="Exige LEGACY_FLOW_WRITE_MODE em read_only/disabled para aprovar prontidão.",
    )
    parser.add_argument("--json", action="store_true", help="Emite relatório em JSON.")
    args = parser.parse_args()

    report = evaluate_readiness(
        window_hours=max(1, int(args.window_hours)),
        max_legacy_writes=max(0, int(args.max_legacy_writes)),
        max_training_classic_creates=max(0, int(args.max_training_classic_creates)),
        max_autonomo_migracao=max(0, int(args.max_autonomo_migracao)),
        require_read_only_mode=bool(args.require_read_only_mode),
    )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Legacy readiness: {'PASS' if report['ready'] else 'FAIL'}")
        print(f"- janela_observacao_horas: {report['window_hours']}")
        print(f"- legacy_mode: {report['legacy_mode']}")
        for item in report["checks"]:
            marker = "OK" if item["ok"] else "FAIL"
            print(
                f"  [{marker}] {item['name']} | observed={item['observed']} threshold={item['threshold']} severity={item['severity']}"
            )
        if report["failed_any"]:
            print("Falhas:", ", ".join(report["failed_any"]))

    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
