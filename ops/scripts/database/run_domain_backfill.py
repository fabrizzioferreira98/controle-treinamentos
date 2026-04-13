from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from backend.src.controle_treinamentos import create_app
from backend.src.controle_treinamentos.db import execute_script, get_db


@dataclass(frozen=True)
class BackfillStep:
    name: str
    module: str
    classification: str
    objective: str
    dry_run_query: str
    apply_query: str
    requires_observation_window: bool = False


BACKFILL_STEPS: list[BackfillStep] = [
    BackfillStep(
        name="m1_pilotos_origem_vinculo_normalize",
        module="M1",
        classification="backfill",
        objective="Normalizar pilotos como vinculados ao Tripulante ou autônomos de migração.",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM pilotos
            WHERE origem_vinculo IS NULL
               OR TRIM(origem_vinculo) = ''
               OR origem_vinculo NOT IN ('vinculado_tripulante', 'autonomo_migracao')
               OR (origem_vinculo = 'vinculado_tripulante' AND tripulante_id IS NULL)
               OR (origem_vinculo = 'autonomo_migracao' AND tripulante_id IS NOT NULL)
        """,
        apply_query="""
            UPDATE pilotos
            SET origem_vinculo = CASE
                WHEN tripulante_id IS NULL THEN 'autonomo_migracao'
                ELSE 'vinculado_tripulante'
            END
            WHERE origem_vinculo IS NULL
               OR TRIM(origem_vinculo) = ''
               OR origem_vinculo NOT IN ('vinculado_tripulante', 'autonomo_migracao')
               OR (origem_vinculo = 'vinculado_tripulante' AND tripulante_id IS NULL)
               OR (origem_vinculo = 'autonomo_migracao' AND tripulante_id IS NOT NULL)
        """,
    ),
    BackfillStep(
        name="m2_treinamentos_origem_modelo_normalize",
        module="M2",
        classification="backfill",
        objective="Garantir origem_modelo consistente com a presença de segmento no treinamento.",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM treinamentos
            WHERE origem_modelo IS DISTINCT FROM CASE
                WHEN segmento_teorico_id IS NOT NULL THEN 'segmentado'
                ELSE 'classico_compat'
            END
        """,
        apply_query="""
            UPDATE treinamentos
            SET origem_modelo = CASE
                WHEN segmento_teorico_id IS NOT NULL THEN 'segmentado'
                ELSE 'classico_compat'
            END
            WHERE origem_modelo IS DISTINCT FROM CASE
                WHEN segmento_teorico_id IS NOT NULL THEN 'segmentado'
                ELSE 'classico_compat'
            END
        """,
    ),
    BackfillStep(
        name="m2_tipos_periodicidade_non_negative",
        module="M2",
        classification="backfill",
        objective="Normalizar periodicidade de tipo de treinamento para valores não negativos.",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM tipos_treinamento
            WHERE periodicidade_meses IS NULL OR periodicidade_meses < 0
        """,
        apply_query="""
            UPDATE tipos_treinamento
            SET periodicidade_meses = 0
            WHERE periodicidade_meses IS NULL OR periodicidade_meses < 0
        """,
    ),
    BackfillStep(
        name="m2_segmentos_periodicidade_non_negative",
        module="M2",
        classification="backfill",
        objective="Normalizar periodicidade dos segmentos teóricos para valores não negativos.",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM segmentos_teoricos
            WHERE periodicidade_meses IS NULL OR periodicidade_meses < 0
        """,
        apply_query="""
            UPDATE segmentos_teoricos
            SET periodicidade_meses = 0
            WHERE periodicidade_meses IS NULL OR periodicidade_meses < 0
        """,
    ),
    BackfillStep(
        name="m2_tipos_periodicidade_sync_from_segmentos",
        module="M2",
        classification="backfill",
        objective="Sincronizar periodicidade do catálogo raiz com o máximo de segmentos ativos por tipo.",
        dry_run_query="""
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
        apply_query="""
            WITH periodicidade_segmentada AS (
                SELECT
                    tipo_treinamento_id,
                    COALESCE(MAX(periodicidade_meses), 0) AS periodicidade_meses
                FROM segmentos_teoricos
                WHERE ativo = 1
                GROUP BY tipo_treinamento_id
            )
            UPDATE tipos_treinamento tt
            SET periodicidade_meses = ps.periodicidade_meses
            FROM periodicidade_segmentada ps
            WHERE tt.id = ps.tipo_treinamento_id
              AND COALESCE(tt.periodicidade_meses, -1) <> ps.periodicidade_meses
        """,
    ),
    BackfillStep(
        name="m2_treinamentos_sem_validade_clear_due_date",
        module="M2",
        classification="backfill",
        objective="Remover vencimento em treinamentos segmentados sem validade (periodicidade = 0).",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM treinamentos t
            JOIN segmentos_teoricos st ON st.id = t.segmento_teorico_id
            WHERE t.origem_modelo = 'segmentado'
              AND COALESCE(st.periodicidade_meses, 0) = 0
              AND t.data_vencimento IS NOT NULL
        """,
        apply_query="""
            UPDATE treinamentos t
            SET data_vencimento = NULL
            FROM segmentos_teoricos st
            WHERE t.segmento_teorico_id = st.id
              AND t.origem_modelo = 'segmentado'
              AND COALESCE(st.periodicidade_meses, 0) = 0
              AND t.data_vencimento IS NOT NULL
        """,
    ),
    BackfillStep(
        name="m2_treinamentos_segmentados_backfill_due_date",
        module="M2",
        classification="backfill",
        objective="Preencher vencimento ausente em treinamentos segmentados com periodicidade positiva.",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM treinamentos t
            JOIN segmentos_teoricos st ON st.id = t.segmento_teorico_id
            WHERE t.origem_modelo = 'segmentado'
              AND COALESCE(st.periodicidade_meses, 0) > 0
              AND t.data_realizacao IS NOT NULL
              AND t.data_vencimento IS NULL
        """,
        apply_query="""
            UPDATE treinamentos t
            SET data_vencimento = (
                t.data_realizacao + make_interval(months => COALESCE(st.periodicidade_meses, 0))
            )::date
            FROM segmentos_teoricos st
            WHERE t.segmento_teorico_id = st.id
              AND t.origem_modelo = 'segmentado'
              AND COALESCE(st.periodicidade_meses, 0) > 0
              AND t.data_realizacao IS NOT NULL
              AND t.data_vencimento IS NULL
        """,
        requires_observation_window=True,
    ),
    BackfillStep(
        name="m3_pernoites_origem_backfill",
        module="M3",
        classification="backfill",
        objective="Formalizar origem de pernoite (auto_missao/manual) a partir da semântica legada.",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM pernoites_operacionais
            WHERE origem IS NULL
               OR TRIM(origem) = ''
               OR origem NOT IN ('auto_missao', 'manual')
        """,
        apply_query="""
            UPDATE pernoites_operacionais
            SET origem = CASE
                WHEN COALESCE(TRIM(observacoes), '') LIKE '[AUTO-MISSAO]%' THEN 'auto_missao'
                ELSE 'manual'
            END
            WHERE origem IS NULL
               OR TRIM(origem) = ''
               OR origem NOT IN ('auto_missao', 'manual')
        """,
    ),
    BackfillStep(
        name="m3_pernoites_estado_backfill",
        module="M3",
        classification="backfill",
        objective="Normalizar estado de pernoite para ativo/substituido/cancelado.",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM pernoites_operacionais
            WHERE estado IS NULL
               OR TRIM(estado) = ''
               OR estado NOT IN ('ativo', 'substituido', 'cancelado')
        """,
        apply_query="""
            UPDATE pernoites_operacionais
            SET estado = 'ativo'
            WHERE estado IS NULL
               OR TRIM(estado) = ''
               OR estado NOT IN ('ativo', 'substituido', 'cancelado')
        """,
    ),
    BackfillStep(
        name="m3_pernoites_manual_justificativa_backfill",
        module="M3",
        classification="backfill",
        objective="Preencher justificativa mínima para pernoites manuais ativos legados.",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM pernoites_operacionais
            WHERE origem = 'manual'
              AND estado = 'ativo'
              AND TRIM(COALESCE(justificativa, '')) = ''
        """,
        apply_query="""
            UPDATE pernoites_operacionais
            SET justificativa = 'Backfill estrutural: justificativa ausente em registro legado.'
            WHERE origem = 'manual'
              AND estado = 'ativo'
              AND TRIM(COALESCE(justificativa, '')) = ''
        """,
        requires_observation_window=True,
    ),
    BackfillStep(
        name="m3_pernoites_dedupe_precedencia_manual",
        module="M3",
        classification="backfill",
        objective="Deduplicar pernoites ativos aplicando precedência manual > auto por escopo operacional.",
        dry_run_query="""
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
        apply_query="""
            WITH ranked AS (
                SELECT
                    id,
                    ROW_NUMBER() OVER (
                        PARTITION BY tripulante_id, COALESCE(missao_id, -1), data_pernoite, tipo_pernoite
                        ORDER BY CASE WHEN origem = 'manual' THEN 0 ELSE 1 END, id DESC
                    ) AS rn
                FROM pernoites_operacionais
                WHERE estado = 'ativo'
            )
            UPDATE pernoites_operacionais p
            SET estado = 'substituido',
                justificativa = COALESCE(
                    NULLIF(TRIM(p.justificativa), ''),
                    'Backfill estrutural: substituído por precedência manual/auto.'
                )
            FROM ranked r
            WHERE p.id = r.id
              AND r.rn > 1
        """,
        requires_observation_window=True,
    ),
    BackfillStep(
        name="m4_competencias_estado_normalize",
        module="M4",
        classification="backfill",
        objective="Normalizar estados inválidos para aberta em competências legadas.",
        dry_run_query="""
            SELECT COUNT(*) AS total
            FROM produtividade_competencias
            WHERE estado IS NULL
               OR TRIM(estado) = ''
               OR estado NOT IN ('aberta', 'em_revisao', 'fechada', 'reaberta')
        """,
        apply_query="""
            UPDATE produtividade_competencias
            SET estado = 'aberta'
            WHERE estado IS NULL
               OR TRIM(estado) = ''
               OR estado NOT IN ('aberta', 'em_revisao', 'fechada', 'reaberta')
        """,
    ),
    BackfillStep(
        name="m4_competencias_seed_missing",
        module="M4",
        classification="backfill",
        objective="Semear competências faltantes a partir de eventos operacionais e financeiros.",
        dry_run_query="""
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
        apply_query="""
            INSERT INTO produtividade_competencias (competencia, estado, criada_em, atualizada_em)
            SELECT competencia, 'aberta', NOW(), NOW()
            FROM (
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
            ) base
            WHERE TRIM(COALESCE(competencia, '')) <> ''
            ON CONFLICT (competencia) DO NOTHING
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
    except Exception as exc:  # pragma: no cover - depends on DB state
        return None, str(exc)


def _safe_apply(db, query: str) -> tuple[int | None, str | None]:
    try:
        cursor = db.execute(query)
        affected = int(cursor.rowcount or 0)
        db.commit()
        return affected, None
    except Exception as exc:  # pragma: no cover - depends on DB state
        db.conn.rollback()
        return None, str(exc)


def run_domain_backfill(db, *, apply: bool) -> dict:
    steps_result = []
    pending_total = 0
    applied_total = 0
    errors_total = 0

    for step in BACKFILL_STEPS:
        if apply:
            affected, error = _safe_apply(db, step.apply_query)
            if error:
                errors_total += 1
            elif affected is not None:
                applied_total += affected
            steps_result.append(
                {
                    "name": step.name,
                    "module": step.module,
                    "classification": step.classification,
                    "objective": step.objective,
                    "mode": "apply",
                    "affected": affected,
                    "error": error,
                    "requires_observation_window": step.requires_observation_window,
                }
            )
            continue

        pending, error = _safe_count(db, step.dry_run_query)
        if error:
            errors_total += 1
        elif pending is not None:
            pending_total += pending
        steps_result.append(
            {
                "name": step.name,
                "module": step.module,
                "classification": step.classification,
                "objective": step.objective,
                "mode": "dry_run",
                "pending": pending,
                "error": error,
                "requires_observation_window": step.requires_observation_window,
            }
        )

    return {
        "mode": "apply" if apply else "dry_run",
        "steps": steps_result,
        "pending_total": pending_total,
        "applied_total": applied_total,
        "errors_total": errors_total,
        "ok": errors_total == 0 and (apply or pending_total == 0),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Executa backfill estrutural idempotente para o domínio canônico.")
    parser.add_argument("--repair", action="store_true", help="Executa migração/seed antes do backfill.")
    parser.add_argument("--apply", action="store_true", help="Aplica as etapas. Sem esta flag, executa apenas dry-run.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Imprime saída em JSON.")
    args = parser.parse_args()

    app = create_app()
    try:
        with app.app_context():
            db = get_db()
            if args.repair:
                execute_script()
            result = run_domain_backfill(db, apply=bool(args.apply))
    except Exception as exc:
        message = f"Falha ao executar backfill estrutural: {exc}"
        if args.as_json:
            print(json.dumps({"ok": False, "error": message}, ensure_ascii=False, indent=2))
        else:
            print(message)
        return 1

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("=== Backfill Estrutural de Domínio ===")
        print(f"Modo: {'apply' if args.apply else 'dry-run'}")
        print(f"Erros: {result['errors_total']}")
        if args.apply:
            print(f"Registros afetados: {result['applied_total']}")
        else:
            print(f"Pendências encontradas: {result['pending_total']}")
        for item in result["steps"]:
            prefix = f"[{item['module']}/{item['classification']}] {item['name']}"
            if item["error"]:
                print(f"- {prefix}: erro ({item['error']})")
                continue
            if args.apply:
                print(f"- {prefix}: applied={item['affected']}")
            else:
                print(f"- {prefix}: pending={item['pending']}")
            if item["requires_observation_window"]:
                print("  janela_observacao: recomendada antes de constraints/cutover final")

    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
