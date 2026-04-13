from __future__ import annotations

from flask import request
from flask_login import current_user

from ....application.relatorios import (
    ProdutividadeConferenciaValidationError,
    get_competencia_produtividade_state,
    get_habilitacoes_report_data,
    get_produtividade_report_data,
    set_produtividade_conferencia,
    transition_competencia_produtividade_state,
)
from ....auth import AuthorizationRequirement, action_required_from_request, permission_required
from ....blueprints.relatorios import relatorios_bp
from ....core.http_utils import error_payload
from ....core.utils import json_response_with_etag
from ....db import get_db
from ....service_layers.competencia_lifecycle import CompetenciaLifecycleError


def _json_payload() -> dict:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return {}
    return payload


def _serialize_competencia(row: dict) -> dict:
    payload = dict(row)
    for key, value in list(payload.items()):
        if hasattr(value, "isoformat"):
            payload[key] = value.isoformat()
    return payload


def _conferencia_requirement_from_payload() -> AuthorizationRequirement:
    payload = _json_payload()
    action = str(payload.get("action") or "").strip().lower()
    if action == "unmark":
        return AuthorizationRequirement(
            domain="m4_produtividade_competencia",
            action="review_unmark",
            permission_keys=("produtividade_conferencia:unmark",),
            require_justification=True,
            exception=True,
        )
    return AuthorizationRequirement(
        domain="m4_produtividade_competencia",
        action="review_mark",
        permission_keys=("produtividade_conferencia:mark",),
    )


def _competencia_transition_requirement_from_payload() -> AuthorizationRequirement:
    payload = _json_payload()
    action = str(payload.get("action") or "").strip().lower()
    if action == "reabrir":
        return AuthorizationRequirement(
            domain="m4_produtividade_competencia",
            action="competencia_reopen",
            permission_keys=("competencias:reopen",),
            require_justification=True,
            exception=True,
        )
    if action == "fechar":
        return AuthorizationRequirement(
            domain="m4_produtividade_competencia",
            action="competencia_close",
            permission_keys=("competencias:close",),
        )
    return AuthorizationRequirement(
        domain="m4_produtividade_competencia",
        action="governance_manage",
        permission_keys=("competencias:review",),
    )


@relatorios_bp.route("/api/v1/relatorios/habilitacoes", methods=["GET"])
@permission_required("relatorio_habilitacoes:view")
def api_relatorios_habilitacoes():
    payload = get_habilitacoes_report_data(
        get_db(),
        nome=request.args.get("nome", "").strip(),
        base=request.args.get("base", "").strip(),
        status=request.args.get("status", "").strip(),
        tipo=request.args.get("tipo", "").strip(),
        ordenacao=request.args.get("ordenacao", "").strip(),
    )
    return json_response_with_etag(
        {
            "success": True,
            "status": 200,
            "code": "relatorio_habilitacoes_ok",
            "report": payload,
        },
        max_age=20,
    )


@relatorios_bp.route("/api/v1/relatorios/produtividade", methods=["GET"])
@permission_required("relatorio_produtividade:view")
def api_relatorios_produtividade():
    payload = get_produtividade_report_data(
        get_db(),
        competencia=request.args.get("competencia", "").strip(),
        nome=request.args.get("nome", "").strip(),
        base=request.args.get("base", "").strip(),
        funcao=request.args.get("funcao", "").strip(),
        categoria=request.args.get("categoria", "").strip(),
        ordenacao=request.args.get("ordenacao", "valor_final").strip(),
    )
    return json_response_with_etag(
        {
            "success": True,
            "status": 200,
            "code": "relatorio_produtividade_ok",
            "report": payload,
        },
        max_age=20,
    )


@relatorios_bp.route("/api/v1/relatorios/produtividade/conferencias", methods=["POST"])
@action_required_from_request(_conferencia_requirement_from_payload)
def api_relatorios_produtividade_conferencias():
    payload = _json_payload()
    try:
        tripulante_id = int(payload.get("tripulante_id") or 0)
        if tripulante_id <= 0:
            raise ProdutividadeConferenciaValidationError("Tripulante inválido para conferência.", code="tripulante_not_found")
        result = set_produtividade_conferencia(
            get_db(),
            tripulante_id=tripulante_id,
            competencia=str(payload.get("competencia") or ""),
            action=str(payload.get("action") or ""),
            user_id=int(current_user.id),
        )
    except ValueError:
        return error_payload("Tripulante inválido para conferência.", status=400, code="tripulante_not_found")
    except ProdutividadeConferenciaValidationError as exc:
        return error_payload(str(exc), status=exc.status, code=exc.code)
    return {
        "success": True,
        "status": 200,
        "code": "produtividade_conferencia_saved",
        "operation": result["operation"],
        "message": result["message"],
        "conferencia": result["conferencia"],
    }, 200


@relatorios_bp.route("/api/v1/relatorios/produtividade/competencias/<competencia>", methods=["GET"])
@permission_required("competencias:view", "relatorio_produtividade:view")
def api_relatorios_produtividade_competencia_get(competencia: str):
    result = get_competencia_produtividade_state(get_db(), competencia=competencia)
    return {
        "success": True,
        "status": 200,
        "code": "produtividade_competencia_state_ok",
        "competencia": _serialize_competencia(result["competencia"]),
    }, 200


@relatorios_bp.route("/api/v1/relatorios/produtividade/competencias/<competencia>/transicoes", methods=["POST"])
@action_required_from_request(_competencia_transition_requirement_from_payload)
def api_relatorios_produtividade_competencia_transition(competencia: str):
    payload = _json_payload()
    action = str(payload.get("action") or "").strip().lower()
    justificativa = str(payload.get("justificativa") or "").strip() or None
    try:
        result = transition_competencia_produtividade_state(
            get_db(),
            competencia=competencia,
            action=action,
            user_id=int(current_user.id),
            actor_profile=str(getattr(current_user, "perfil", "") or ""),
            justificativa=justificativa,
        )
    except CompetenciaLifecycleError as exc:
        return error_payload(str(exc), status=exc.status, code=exc.code)

    return {
        "success": True,
        "status": 200,
        "code": "produtividade_competencia_transition_ok",
        "action": result["acao"],
        "previous": _serialize_competencia(result["anterior"]),
        "competencia": _serialize_competencia(result["competencia"]),
    }, 200
