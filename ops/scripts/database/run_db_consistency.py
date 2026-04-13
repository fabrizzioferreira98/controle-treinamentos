from __future__ import annotations

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


import argparse
import json
from collections import defaultdict
from dataclasses import dataclass

from backend.src.controle_treinamentos import create_app
from backend.src.controle_treinamentos.db import execute_script, get_db, schema_consistency_report


@dataclass
class QueryCheck:
    name: str
    module: str
    classification: str
    query: str


DATA_CHECKS = [
    QueryCheck(
        name="tripulantes_incompletos",
        module="M1",
        classification="backfill",
        query="""
            SELECT COUNT(*) AS total
            FROM tripulantes
            WHERE TRIM(COALESCE(nome, '')) = ''
               OR TRIM(COALESCE(cpf, '')) = ''
               OR TRIM(COALESCE(licenca_anac, '')) = ''
               OR TRIM(COALESCE(base, '')) = ''
        """,
    ),
    QueryCheck(
        name="tripulantes_status_nao_canonico",
        module="M1",
        classification="constraint",
        query="""
            SELECT COUNT(*) AS total
            FROM tripulantes
            WHERE LOWER(TRIM(COALESCE(status, ''))) NOT IN (
                'ativo', 'folga', 'ferias', 'férias', 'atestado', 'afastado', 'treinamento'
            )
        """,
    ),
    QueryCheck(
        name="pilotos_status_nao_canonico",
        module="M1",
        classification="constraint",
        query="""
            SELECT COUNT(*) AS total
            FROM pilotos
            WHERE LOWER(TRIM(COALESCE(status, ''))) NOT IN (
                'ativo', 'folga', 'ferias', 'férias', 'atestado', 'afastado', 'treinamento'
            )
        """,
    ),
    QueryCheck(
        name="pilotos_origem_vinculo_invalida",
        module="M1",
        classification="constraint",
        query="""
            SELECT COUNT(*) AS total
            FROM pilotos
            WHERE TRIM(COALESCE(origem_vinculo, '')) NOT IN ('vinculado_tripulante', 'autonomo_migracao')
        """,
    ),
    QueryCheck(
        name="pilotos_vinculo_inconsistente",
        module="M1",
        classification="constraint",
        query="""
            SELECT COUNT(*) AS total
            FROM pilotos
            WHERE (origem_vinculo = 'vinculado_tripulante' AND tripulante_id IS NULL)
               OR (origem_vinculo = 'autonomo_migracao' AND tripulante_id IS NOT NULL)
        """,
    ),
    QueryCheck(
        name="tipos_periodicidade_negativa",
        module="M2",
        classification="constraint",
        query="SELECT COUNT(*) AS total FROM tipos_treinamento WHERE periodicidade_meses < 0",
    ),
    QueryCheck(
        name="segmentos_periodicidade_negativa",
        module="M2",
        classification="constraint",
        query="SELECT COUNT(*) AS total FROM segmentos_teoricos WHERE periodicidade_meses < 0",
    ),
    QueryCheck(
        name="treinamentos_origem_modelo_invalida",
        module="M2",
        classification="constraint",
        query="""
            SELECT COUNT(*) AS total
            FROM treinamentos
            WHERE TRIM(COALESCE(origem_modelo, '')) NOT IN ('segmentado', 'classico_compat')
        """,
    ),
    QueryCheck(
        name="treinamentos_segmentados_sem_segmento",
        module="M2",
        classification="cutover",
        query="""
            SELECT COUNT(*) AS total
            FROM treinamentos
            WHERE origem_modelo = 'segmentado'
              AND segmento_teorico_id IS NULL
        """,
    ),
    QueryCheck(
        name="treinamentos_classico_com_segmento",
        module="M2",
        classification="cleanup",
        query="""
            SELECT COUNT(*) AS total
            FROM treinamentos
            WHERE origem_modelo = 'classico_compat'
              AND segmento_teorico_id IS NOT NULL
        """,
    ),
    QueryCheck(
        name="tipos_periodicidade_divergente_de_segmentos_ativos",
        module="M2",
        classification="backfill",
        query="""
            WITH periodicidade_segmentada AS (
                SELECT
                    tipo_treinamento_id,
                    COALESCE(MAX(periodicidade_meses), 0) AS periodicidade_meses
                FROM segmentos_teoricos
                WHERE ativo = 1
                GROUP BY tipo_treinamento_id
            )
            SELECT COUNT(*) AS total
            FROM tipos_treinamento tt
            JOIN periodicidade_segmentada ps ON ps.tipo_treinamento_id = tt.id
            WHERE COALESCE(tt.periodicidade_meses, -1) <> ps.periodicidade_meses
        """,
    ),
    QueryCheck(
        name="treinamentos_validade_inconsistente",
        module="M2",
        classification="backfill",
        query="""
            WITH periodicidade_ref AS (
                SELECT
                    t.id,
                    CASE
                        WHEN t.segmento_teorico_id IS NOT NULL THEN COALESCE(st.periodicidade_meses, 0)
                        ELSE COALESCE(tt.periodicidade_meses, 0)
                    END AS periodicidade_meses_ref
                FROM treinamentos t
                LEFT JOIN tipos_treinamento tt ON tt.id = t.tipo_treinamento_id
                LEFT JOIN segmentos_teoricos st ON st.id = t.segmento_teorico_id
            )
            SELECT COUNT(*) AS total
            FROM treinamentos t
            JOIN periodicidade_ref pr ON pr.id = t.id
            WHERE (pr.periodicidade_meses_ref = 0 AND t.data_vencimento IS NOT NULL)
               OR (
                   pr.periodicidade_meses_ref > 0
                   AND t.data_realizacao IS NOT NULL
                   AND t.data_vencimento IS NULL
               )
        """,
    ),
    QueryCheck(
        name="missoes_sem_tripulante",
        module="M3",
        classification="backfill",
        query="""
            SELECT COUNT(*) AS total
            FROM missoes_operacionais m
            LEFT JOIN missao_tripulantes mt ON mt.missao_id = m.id
            WHERE mt.id IS NULL
        """,
    ),
    QueryCheck(
        name="pernoites_quantidade_invalida",
        module="M3",
        classification="constraint",
        query="SELECT COUNT(*) AS total FROM pernoites_operacionais WHERE quantidade <= 0",
    ),
    QueryCheck(
        name="pernoites_origem_invalida",
        module="M3",
        classification="constraint",
        query="""
            SELECT COUNT(*) AS total
            FROM pernoites_operacionais
            WHERE TRIM(COALESCE(origem, '')) NOT IN ('auto_missao', 'manual')
        """,
    ),
    QueryCheck(
        name="pernoites_estado_invalido",
        module="M3",
        classification="constraint",
        query="""
            SELECT COUNT(*) AS total
            FROM pernoites_operacionais
            WHERE TRIM(COALESCE(estado, '')) NOT IN ('ativo', 'substituido', 'cancelado')
        """,
    ),
    QueryCheck(
        name="pernoites_manual_ativo_sem_justificativa",
        module="M3",
        classification="cutover",
        query="""
            SELECT COUNT(*) AS total
            FROM pernoites_operacionais
            WHERE origem = 'manual'
              AND estado = 'ativo'
              AND TRIM(COALESCE(justificativa, '')) = ''
        """,
    ),
    QueryCheck(
        name="pernoites_ativos_duplicados_no_escopo",
        module="M3",
        classification="cutover",
        query="""
            SELECT COUNT(*) AS total
            FROM (
                SELECT
                    tripulante_id,
                    COALESCE(missao_id, -1) AS missao_scope,
                    data_pernoite,
                    tipo_pernoite
                FROM pernoites_operacionais
                WHERE estado = 'ativo'
                GROUP BY tripulante_id, COALESCE(missao_id, -1), data_pernoite, tipo_pernoite
                HAVING COUNT(*) > 1
            ) duplicados
        """,
    ),
    QueryCheck(
        name="competencias_estado_invalido",
        module="M4",
        classification="constraint",
        query="""
            SELECT COUNT(*) AS total
            FROM produtividade_competencias
            WHERE TRIM(COALESCE(estado, '')) NOT IN ('aberta', 'em_revisao', 'fechada', 'reaberta')
        """,
    ),
    QueryCheck(
        name="competencias_referenciadas_ausentes",
        module="M4",
        classification="backfill",
        query="""
            WITH referencias AS (
                SELECT TO_CHAR(data_inicio, 'YYYY-MM') AS competencia
                FROM missoes_operacionais
                WHERE data_inicio IS NOT NULL
                UNION
                SELECT TO_CHAR(data_pernoite, 'YYYY-MM') AS competencia
                FROM pernoites_operacionais
                WHERE data_pernoite IS NOT NULL
                  AND estado = 'ativo'
                UNION
                SELECT competencia
                FROM produtividade_adicionais_excepcionais
                WHERE TRIM(COALESCE(competencia, '')) <> ''
                UNION
                SELECT competencia
                FROM produtividade_conferencias
                WHERE TRIM(COALESCE(competencia, '')) <> ''
            )
            SELECT COUNT(*) AS total
            FROM referencias r
            LEFT JOIN produtividade_competencias pc ON pc.competencia = r.competencia
            WHERE TRIM(COALESCE(r.competencia, '')) <> ''
              AND pc.id IS NULL
        """,
    ),
    QueryCheck(
        name="adicionais_excepcionais_ativos_duplicados",
        module="M4",
        classification="constraint",
        query="""
            SELECT COUNT(*) AS total
            FROM (
                SELECT tripulante_id, competencia
                FROM produtividade_adicionais_excepcionais
                WHERE ativo = TRUE
                GROUP BY tripulante_id, competencia
                HAVING COUNT(*) > 1
            ) duplicados
        """,
    ),
]


def _safe_count(db, query: str) -> tuple[int | None, str | None]:
    try:
        row = db.execute(query).fetchone()
        if row is None:
            return 0, None
        if hasattr(row, "keys"):
            value = row["total"] if "total" in row.keys() else row[next(iter(row.keys()))]
        else:
            value = row[0]
        return int(value or 0), None
    except Exception as exc:  # pragma: no cover - variates by DB state
        return None, str(exc)


def collect_data_consistency_report(db) -> dict:
    checks = []
    total_issues = 0
    total_errors = 0
    module_summary: dict[str, dict[str, int]] = defaultdict(lambda: {"issues": 0, "errors": 0, "checks": 0})
    for item in DATA_CHECKS:
        total, error = _safe_count(db, item.query)
        module_summary[item.module]["checks"] += 1
        if error:
            total_errors += 1
            total_issues += 1
            module_summary[item.module]["issues"] += 1
            module_summary[item.module]["errors"] += 1
        elif total is not None:
            issue_count = int(total)
            total_issues += issue_count
            module_summary[item.module]["issues"] += issue_count
        checks.append(
            {
                "name": item.name,
                "module": item.module,
                "classification": item.classification,
                "total": total,
                "error": error,
            }
        )
    return {
        "total_issues": total_issues,
        "total_errors": total_errors,
        "checks": checks,
        "issues_by_module": dict(module_summary),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Valida e repara consistência estrutural do banco de dados.")
    parser.add_argument("--repair", action="store_true", help="Executa migrações/seed antes da validação.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Imprime saída em JSON.")
    args = parser.parse_args()

    app = create_app()

    try:
        with app.app_context():
            db = get_db()
            if args.repair:
                execute_script()
            schema_report = schema_consistency_report(db)
            data_report = collect_data_consistency_report(db)
    except Exception as exc:
        message = f"Falha ao validar consistência do banco: {exc}"
        if args.as_json:
            print(json.dumps({"ok": False, "error": message}, ensure_ascii=False, indent=2))
        else:
            print(message)
        return 1

    result = {
        "ok": bool(schema_report["is_consistent"] and data_report["total_issues"] == 0),
        "schema": schema_report,
        "data": data_report,
    }

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("=== Consistência do Banco ===")
        print(f"Schema consistente: {'sim' if schema_report['is_consistent'] else 'não'}")
        print(f"Tabelas faltantes: {schema_report['missing_tables'] or 'nenhuma'}")
        print(f"Colunas faltantes: {schema_report['missing_columns'] or 'nenhuma'}")
        print(f"Inconsistências de dados: {data_report['total_issues']}")
        print(f"Erros de execução de checks: {data_report['total_errors']}")
        for check in data_report["checks"]:
            if check["error"]:
                print(
                    f"- [{check['module']}/{check['classification']}] "
                    f"{check['name']}: indisponível ({check['error']})"
                )
            else:
                print(
                    f"- [{check['module']}/{check['classification']}] "
                    f"{check['name']}: {check['total']}"
                )
        if data_report["issues_by_module"]:
            print("Resumo por módulo:")
            for module_name in sorted(data_report["issues_by_module"].keys()):
                module_data = data_report["issues_by_module"][module_name]
                print(
                    f"- {module_name}: issues={module_data['issues']} "
                    f"errors={module_data['errors']} checks={module_data['checks']}"
                )

    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
