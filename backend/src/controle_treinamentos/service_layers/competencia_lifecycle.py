from __future__ import annotations

from datetime import date
from typing import Iterable

from ..audit import record_audit_event
from ..core.command_observability import (
    record_business_success,
    record_rule_rejected,
    record_state_blocked,
)
from ..services import parse_date
from .produtividade import parse_competencia

COMPETENCIA_ESTADOS = ("aberta", "em_revisao", "fechada", "reaberta")

_TRANSITION_RULES: dict[str, dict[str, object]] = {
    "iniciar_revisao": {"from": {"aberta", "reaberta"}, "to": "em_revisao"},
    "fechar": {"from": {"aberta", "em_revisao", "reaberta"}, "to": "fechada"},
    "reabrir": {"from": {"fechada"}, "to": "reaberta"},
}


class CompetenciaLifecycleError(RuntimeError):
    def __init__(self, message: str, *, code: str = "competencia_lifecycle_error", status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def competencia_from_date(value: str | date | None) -> str | None:
    parsed = parse_date(value)
    if parsed is None:
        return None
    return f"{parsed.year:04d}-{parsed.month:02d}"


def competencias_from_date_interval(start_value: str | date | None, end_value: str | date | None) -> list[str]:
    start = parse_date(start_value)
    if start is None:
        return []

    end = parse_date(end_value) or start
    if end < start:
        end = start

    cursor = date(start.year, start.month, 1)
    limit = date(end.year, end.month, 1)
    competencias: list[str] = []
    while cursor <= limit:
        competencias.append(f"{cursor.year:04d}-{cursor.month:02d}")
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return competencias


def competencias_from_training_dates(
    *,
    data_realizacao: str | date | None,
    data_vencimento: str | date | None = None,
) -> list[str]:
    competencia_realizacao = competencia_from_date(data_realizacao)
    if competencia_realizacao:
        return [competencia_realizacao]
    competencia_vencimento = competencia_from_date(data_vencimento)
    return [competencia_vencimento] if competencia_vencimento else []


def _fetch_competencia_row(db, *, competencia: str) -> dict | None:
    row = db.execute(
        """
        SELECT
            id,
            competencia,
            estado,
            motivo_transicao,
            revisao_iniciada_em,
            revisao_iniciada_por,
            fechada_em,
            fechada_por,
            reaberta_em,
            reaberta_por,
            criada_em,
            atualizada_em
        FROM produtividade_competencias
        WHERE competencia = %s
        """,
        (competencia,),
    ).fetchone()
    return dict(row) if row else None


def ensure_competencia_row(db, *, competencia: str) -> dict:
    normalized_competencia = parse_competencia(competencia)
    db.execute(
        """
        INSERT INTO produtividade_competencias (
            competencia,
            estado,
            criada_em,
            atualizada_em
        )
        VALUES (%s, 'aberta', NOW(), NOW())
        ON CONFLICT (competencia) DO NOTHING
        """,
        (normalized_competencia,),
    )
    row = _fetch_competencia_row(db, competencia=normalized_competencia)
    if not row:  # pragma: no cover - defensive guard for unexpected DB inconsistencies
        raise CompetenciaLifecycleError(
            "Não foi possível carregar a competência solicitada.",
            code="competencia_not_found",
            status=404,
        )
    return row


def get_competencia_state(db, *, competencia: str) -> dict:
    return ensure_competencia_row(db, competencia=competencia)


def assert_competencias_mutable(
    db,
    *,
    competencias: Iterable[str],
    command_label: str,
    allow_in_review: bool = False,
) -> dict[str, dict]:
    normalized_competencias = sorted(
        {
            parse_competencia(str(item))
            for item in competencias
            if str(item or "").strip()
        }
    )
    states: dict[str, dict] = {}
    for competencia in normalized_competencias:
        state = ensure_competencia_row(db, competencia=competencia)
        states[competencia] = state
        if state["estado"] == "fechada":
            record_state_blocked(
                code="competencia_fechada_mutation_blocked",
                message=f"Competência {competencia} fechada. A operação '{command_label}' está bloqueada.",
                context={
                    "command_label": command_label,
                    "competencia": competencia,
                    "estado_atual": state["estado"],
                },
            )
            raise CompetenciaLifecycleError(
                f"Competência {competencia} fechada. A operação '{command_label}' está bloqueada.",
                code="competencia_fechada_mutation_blocked",
                status=409,
            )
        if state["estado"] == "em_revisao" and not allow_in_review:
            record_state_blocked(
                code="competencia_em_revisao_requires_governance",
                message=f"Competência {competencia} em revisão. A operação '{command_label}' exige governança adicional.",
                context={
                    "command_label": command_label,
                    "competencia": competencia,
                    "estado_atual": state["estado"],
                },
            )
            raise CompetenciaLifecycleError(
                f"Competência {competencia} em revisão. A operação '{command_label}' exige governança adicional.",
                code="competencia_em_revisao_requires_governance",
                status=409,
            )
    return states


def competencias_locked_for_tripulante(db, *, tripulante_id: int) -> list[str]:
    rows = db.execute(
        """
        WITH competencias_tripulante AS (
            SELECT TO_CHAR(m.data_inicio, 'YYYY-MM') AS competencia
            FROM missoes_operacionais m
            JOIN missao_tripulantes mt ON mt.missao_id = m.id
            WHERE mt.tripulante_id = %s

            UNION

            SELECT TO_CHAR(p.data_pernoite, 'YYYY-MM') AS competencia
            FROM pernoites_operacionais p
            WHERE p.tripulante_id = %s

            UNION

            SELECT TRIM(a.competencia) AS competencia
            FROM produtividade_adicionais_excepcionais a
            WHERE a.tripulante_id = %s
              AND TRIM(COALESCE(a.competencia, '')) <> ''

            UNION

            SELECT TRIM(c.competencia) AS competencia
            FROM produtividade_conferencias c
            WHERE c.tripulante_id = %s
              AND TRIM(COALESCE(c.competencia, '')) <> ''
        )
        SELECT DISTINCT pc.competencia
        FROM competencias_tripulante ct
        JOIN produtividade_competencias pc ON pc.competencia = ct.competencia
        WHERE pc.estado IN ('em_revisao', 'fechada')
        ORDER BY pc.competencia
        """,
        (int(tripulante_id), int(tripulante_id), int(tripulante_id), int(tripulante_id)),
    ).fetchall()

    competencias: set[str] = set()
    for row in rows:
        raw = str(row.get("competencia") or "").strip()
        if not raw:
            continue
        try:
            competencias.add(parse_competencia(raw))
        except ValueError:
            continue
    return sorted(competencias)


def assert_tripulante_mutation_allowed(
    db,
    *,
    tripulante_id: int,
    command_label: str,
    allow_in_review: bool = False,
) -> dict[str, dict]:
    competencias_bloqueadas = competencias_locked_for_tripulante(db, tripulante_id=tripulante_id)
    if not competencias_bloqueadas:
        return {}
    return assert_competencias_mutable(
        db,
        competencias=competencias_bloqueadas,
        command_label=command_label,
        allow_in_review=allow_in_review,
    )


def transition_competencia_state(
    db,
    *,
    competencia: str,
    action: str,
    user_id: int,
    actor_profile: str | None,
    justificativa: str | None = None,
) -> dict:
    normalized_competencia = parse_competencia(competencia)
    normalized_action = (action or "").strip().lower()
    rule = _TRANSITION_RULES.get(normalized_action)
    if not rule:
        record_rule_rejected(
            code="competencia_transition_invalid_action",
            message="Ação de transição inválida para competência.",
            context={"acao_recebida": normalized_action, "competencia": normalized_competencia},
        )
        raise CompetenciaLifecycleError(
            "Ação de transição inválida para competência.",
            code="competencia_transition_invalid_action",
            status=400,
        )

    if normalized_action in {"fechar", "reabrir"} and (actor_profile or "").strip().lower() != "gestora":
        record_rule_rejected(
            code="competencia_governance_required",
            message="Apenas perfil de governança pode fechar ou reabrir competência.",
            context={"acao": normalized_action, "perfil_ator": (actor_profile or "").strip().lower()},
        )
        raise CompetenciaLifecycleError(
            "Apenas perfil de governança pode fechar ou reabrir competência.",
            code="competencia_governance_required",
            status=403,
        )

    normalized_justificativa = (justificativa or "").strip() or None
    if normalized_action == "reabrir" and not normalized_justificativa:
        record_rule_rejected(
            code="competencia_reopen_requires_reason",
            message="Reabertura exige justificativa obrigatória.",
            context={"acao": normalized_action, "competencia": normalized_competencia},
        )
        raise CompetenciaLifecycleError(
            "Reabertura exige justificativa obrigatória.",
            code="competencia_reopen_requires_reason",
            status=400,
        )

    previous = ensure_competencia_row(db, competencia=normalized_competencia)
    previous_state = previous["estado"]
    allowed_from = set(rule["from"])
    if previous_state not in allowed_from:
        record_rule_rejected(
            code="competencia_invalid_transition",
            message=f"Transição inválida: {previous_state} -> {rule['to']}.",
            context={
                "competencia": normalized_competencia,
                "estado_anterior": previous_state,
                "estado_alvo": str(rule["to"]),
                "acao": normalized_action,
            },
        )
        raise CompetenciaLifecycleError(
            f"Transição inválida: {previous_state} -> {rule['to']}.",
            code="competencia_invalid_transition",
            status=409,
        )

    target_state = str(rule["to"])
    db.execute(
        """
        UPDATE produtividade_competencias
        SET
            estado = %s,
            motivo_transicao = %s,
            revisao_iniciada_em = CASE
                WHEN %s = 'iniciar_revisao' THEN NOW()
                ELSE revisao_iniciada_em
            END,
            revisao_iniciada_por = CASE
                WHEN %s = 'iniciar_revisao' THEN %s
                ELSE revisao_iniciada_por
            END,
            fechada_em = CASE
                WHEN %s = 'fechar' THEN NOW()
                ELSE fechada_em
            END,
            fechada_por = CASE
                WHEN %s = 'fechar' THEN %s
                ELSE fechada_por
            END,
            reaberta_em = CASE
                WHEN %s = 'reabrir' THEN NOW()
                ELSE reaberta_em
            END,
            reaberta_por = CASE
                WHEN %s = 'reabrir' THEN %s
                ELSE reaberta_por
            END,
            atualizada_em = NOW()
        WHERE competencia = %s
        """,
        (
            target_state,
            normalized_justificativa,
            normalized_action,
            normalized_action,
            int(user_id),
            normalized_action,
            normalized_action,
            int(user_id),
            normalized_action,
            normalized_action,
            int(user_id),
            normalized_competencia,
        ),
    )

    current = _fetch_competencia_row(db, competencia=normalized_competencia)
    if not current:  # pragma: no cover - defensive guard
        raise CompetenciaLifecycleError(
            "Não foi possível atualizar a competência solicitada.",
            code="competencia_not_found",
            status=404,
        )

    observacao = f"competencia={normalized_competencia}"
    if normalized_justificativa:
        observacao = f"{observacao}; justificativa={normalized_justificativa}"
    record_audit_event(
        db,
        entidade="competencia_produtividade",
        entidade_id=int(current["id"]),
        acao=normalized_action,
        realizado_por=int(user_id),
        payload_anterior=previous,
        payload_novo=current,
        observacao=observacao,
    )
    record_business_success(
        entidade="competencia_produtividade",
        entidade_id=int(current["id"]),
        acao=normalized_action,
        payload_anterior=previous,
        payload_novo=current,
        observacao=observacao,
    )
    return {
        "acao": normalized_action,
        "anterior": previous,
        "competencia": current,
    }
