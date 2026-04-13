from __future__ import annotations

import json
import os
import inspect
from dataclasses import dataclass
from functools import wraps
from typing import Callable

from flask import abort, current_app, has_request_context, redirect, request, url_for
from flask_login import current_user
from werkzeug.routing import BuildError

from .core.command_observability import (
    attach_command_entity,
    begin_command_context,
    finalize_command_success_if_needed,
    record_authorization_denied,
    record_exception_attempt,
    record_rule_rejected,
    record_technical_failure,
)
from .core.http_utils import (
    error_payload,
    expects_binary_asset_response,
    expects_json_response,
    safe_next_url,
)

MODULE_PERMISSION_GROUPS = [
    {
        "key": "dashboards",
        "label": "Dashboards",
        "items": [
            ("dashboard:view", "Visão geral"),
            ("tv_vencimentos:view", "Painel TV vencimentos"),
            ("tv_produtividade:view", "Painel TV produtividade"),
        ],
    },
    {
        "key": "operacoes",
        "label": "Operações",
        "items": [
            ("operacoes:view", "Acesso ao módulo Operações"),
            ("missoes:view", "Missões"),
            ("missoes:create", "Criar missões"),
            ("missoes:edit", "Editar missões"),
            ("missoes:delete", "Excluir missões"),
            ("pernoites:view", "Pernoites"),
            ("pernoites:create", "Criar pernoites"),
            ("pernoites:edit", "Editar pernoites"),
            ("pernoites:delete", "Excluir pernoites"),
            ("bases:view", "Gestão de Bases"),
            ("bases:manage", "Operar mutações de Piloto/Base"),
        ],
    },
    {
        "key": "relatorios",
        "label": "Relatórios",
        "items": [
            ("relatorios:view", "Acesso ao módulo Relatórios"),
            ("relatorio_habilitacoes:view", "Consolidado de habilitações"),
            ("relatorio_individual:view", "Relatório individual"),
            ("relatorio_produtividade:view", "Relatórios de produtividade"),
            ("produtividade_conferencia:mark", "Marcar conferência de produtividade"),
            ("produtividade_conferencia:unmark", "Desmarcar conferência de produtividade"),
            ("competencias:view", "Visualizar estado da competência"),
            ("competencias:review", "Iniciar revisão de competência"),
            ("competencias:close", "Fechar competência"),
            ("competencias:reopen", "Reabrir competência"),
            ("produtividade_adicionais:view", "Adicionais excepcionais"),
            ("produtividade_adicionais:create", "Criar adicionais excepcionais"),
            ("produtividade_adicionais:edit", "Editar adicionais excepcionais"),
            ("produtividade_adicionais:delete", "Excluir adicionais excepcionais"),
        ],
    },
    {
        "key": "cadastros",
        "label": "Cadastros",
        "items": [
            ("cadastros:view", "Acesso ao módulo Cadastros"),
            ("tripulantes:view", "Tripulantes"),
            ("tripulantes:create", "Criar tripulantes"),
            ("tripulantes:edit", "Editar tripulantes"),
            ("tripulantes:delete", "Excluir tripulantes"),
            ("treinamentos:view", "Treinamentos"),
            ("treinamentos:create", "Criar treinamentos"),
            ("treinamentos:edit", "Editar treinamentos"),
            ("treinamentos:delete", "Excluir treinamentos"),
            ("treinamentos_legacy:write", "Operar fluxo legado de treinamento (transitório)"),
            ("treinamentos_anexos:view", "Visualizar anexos PDF de treinamentos"),
            ("treinamentos_anexos:create", "Enviar anexos PDF de treinamentos"),
            ("treinamentos_anexos:delete", "Excluir anexos PDF de treinamentos"),
            ("tripulantes_file:view", "Visualizar documentos File de tripulantes"),
            ("tripulantes_file:create", "Enviar documentos PDF na aba File"),
            ("tripulantes_file:delete", "Remover documentos PDF na aba File"),
            ("tripulantes_file:replace", "Substituir documentos PDF na aba File"),
            ("equipamentos:view", "Equipamentos"),
            ("equipamentos:create", "Criar equipamentos"),
            ("equipamentos:edit", "Editar equipamentos"),
            ("equipamentos:delete", "Excluir equipamentos"),
            ("tipos_treinamento:view", "Tipos de treinamento"),
            ("tipos_treinamento:create", "Criar tipos de treinamento"),
            ("tipos_treinamento:edit", "Editar tipos de treinamento"),
            ("tipos_treinamento:delete", "Excluir tipos de treinamento"),
        ],
    },
    {
        "key": "usuarios",
        "label": "Usuários e permissões",
        "items": [
            ("usuarios:view", "Usuários"),
            ("usuarios:manage", "Editar permissões de usuários"),
            ("monitoramento:view", "Monitoramento do sistema"),
            ("backups:view", "Backups"),
            ("backups:run", "Executar backup manual"),
            ("auditoria:view", "Auditoria"),
            ("tech_ops:manage", "Operações técnicas sensíveis"),
            ("notificacoes:view", "Destinatários de e-mail"),
            ("notificacoes:edit", "Editar destinatários de e-mail"),
        ],
    },
]

ALL_PERMISSION_KEYS = {
    item_key
    for group in MODULE_PERMISSION_GROUPS
    for item_key, _label in group["items"]
}

AUTHZ_ACTION_CATALOG = (
    "view",
    "create",
    "edit",
    "inactivate",
    "delete_hard",
    "review_mark",
    "review_unmark",
    "exception_execute",
    "governance_manage",
    "catalog_manage",
    "competencia_close",
    "competencia_reopen",
    "manual_operate",
    "audit_read",
    "tech_ops_manage",
)

AUTHZ_DOMAIN_KEYS = {
    "m1_pessoas_operacionais",
    "m2_treinamento_habilitacao",
    "m3_operacoes_missao_pernoite",
    "m4_produtividade_competencia",
    "m5_governanca_acesso_compliance",
    "m6_projecoes_operacionais",
}


@dataclass(frozen=True)
class AuthorizationRequirement:
    domain: str
    action: str
    permission_keys: tuple[str, ...]
    require_justification: bool = False
    justification_fields: tuple[str, ...] = ("justificativa", "motivo", "observacao")
    exception: bool = False
    legacy_flow: bool = False


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    status: int
    code: str
    message: str
    requirement: AuthorizationRequirement | None = None


DEFAULT_OPERATOR_PERMISSIONS = {
    "dashboard:view",
    "tv_vencimentos:view",
    "tv_produtividade:view",
    "operacoes:view",
    "missoes:view",
    "missoes:create",
    "missoes:edit",
    "missoes:delete",
    "pernoites:view",
    "pernoites:create",
    "pernoites:edit",
    "pernoites:delete",
    "bases:view",
    "relatorios:view",
    "relatorio_habilitacoes:view",
    "relatorio_individual:view",
    "relatorio_produtividade:view",
    "produtividade_conferencia:mark",
    "produtividade_conferencia:unmark",
    "competencias:view",
    "competencias:review",
    "produtividade_adicionais:view",
    "produtividade_adicionais:create",
    "produtividade_adicionais:edit",
    "produtividade_adicionais:delete",
    "cadastros:view",
    "tripulantes:view",
    "tripulantes:create",
    "tripulantes:edit",
    "tripulantes:delete",
    "treinamentos:view",
    "treinamentos:create",
    "treinamentos:edit",
    "treinamentos:delete",
    "treinamentos_legacy:write",
    "treinamentos_anexos:view",
    "treinamentos_anexos:create",
    "treinamentos_anexos:delete",
    "tripulantes_file:view",
    "tripulantes_file:create",
    "tripulantes_file:delete",
    "tripulantes_file:replace",
    "equipamentos:view",
    "equipamentos:create",
    "equipamentos:edit",
    "equipamentos:delete",
    "tipos_treinamento:view",
    "tipos_treinamento:create",
    "tipos_treinamento:edit",
    "tipos_treinamento:delete",
    "monitoramento:view",
}

ENDPOINT_PERMISSION_MAP = {
    "dashboard.home": "dashboard:view",
    # Dashboards
    "dashboard.dashboard": "dashboard:view",
    "dashboard.painel_tv": "tv_vencimentos:view",
    "dashboard.painel_tv_dados": "tv_vencimentos:view",
    "dashboard.api_dashboard_summary": "dashboard:view",
    "dashboard.api_dashboard_calendar": "dashboard:view",
    "dashboard.api_dashboard_critical_trainings": "dashboard:view",
    "dashboard.api_tv_vencimentos": "tv_vencimentos:view",
    "dashboard.api_tv_produtividade": "tv_produtividade:view",
    "relatorios.produtividade_painel_tv": "tv_produtividade:view",
    "relatorios.produtividade_painel_tv_dados": "tv_produtividade:view",
    # Operações
    "operacoes.missoes_list": "missoes:view",
    "operacoes.missoes_new": "missoes:create",
    "operacoes.missoes_edit": "missoes:edit",
    "operacoes.missoes_delete": "missoes:delete",
    "operacoes.pernoites_list": "pernoites:view",
    "operacoes.pernoites_new": "pernoites:create",
    "operacoes.pernoites_edit": "pernoites:edit",
    "operacoes.pernoites_delete": "pernoites:delete",
    "bases.index": "bases:view",
    "bases.api_dados": "bases:view",
    "bases.pilot_photo": "bases:view",
    "bases.adicionar_piloto": "bases:manage",
    "bases.alterar_status": "bases:manage",
    "bases.mover_piloto": "bases:manage",
    "bases.historico_piloto": "bases:view",
    # Relatórios
    "cadastros.treinamentos_consolidado": "relatorio_habilitacoes:view",
    "cadastros.treinamentos_consolidado_export_csv": "relatorio_habilitacoes:view",
    "cadastros.treinamentos_consolidado_export_pdf": "relatorio_habilitacoes:view",
    "cadastros.treinamentos_consolidado_relatorio": "relatorio_habilitacoes:view",
    "cadastros.tripulante_report": "relatorio_individual:view",
    "cadastros.tripulante_report_export_pdf": "relatorio_individual:view",
    "relatorios.produtividade_consolidado": "relatorio_produtividade:view",
    "relatorios.produtividade_consolidado_export_pdf": "relatorio_produtividade:view",
    "relatorios.produtividade_conferencia_set": (
        "produtividade_conferencia:mark",
        "produtividade_conferencia:unmark",
    ),
    "relatorios.api_relatorios_habilitacoes": "relatorio_habilitacoes:view",
    "relatorios.api_relatorios_produtividade": "relatorio_produtividade:view",
    "relatorios.api_relatorios_produtividade_conferencias": (
        "produtividade_conferencia:mark",
        "produtividade_conferencia:unmark",
    ),
    "relatorios.api_relatorios_produtividade_competencia_get": ("competencias:view", "relatorio_produtividade:view"),
    "relatorios.api_relatorios_produtividade_competencia_transition": (
        "competencias:review",
        "competencias:close",
        "competencias:reopen",
    ),
    "cadastros.produtividade_tripulante": "relatorio_produtividade:view",
    "cadastros.produtividade_tripulante_export_pdf": "relatorio_produtividade:view",
    "relatorios.produtividade_adicionais_list": "produtividade_adicionais:view",
    "relatorios.produtividade_adicionais_new": "produtividade_adicionais:create",
    "relatorios.produtividade_adicionais_edit": "produtividade_adicionais:edit",
    "relatorios.produtividade_adicionais_delete": "produtividade_adicionais:delete",
    # Cadastros
    "cadastros.tripulantes_list": ("tripulantes:view", "relatorio_individual:view"),
    "cadastros.tripulante_foto": ("tripulantes:view", "relatorio_individual:view"),
    "cadastros.api_tripulantes_list": ("tripulantes:view", "relatorio_individual:view"),
    "cadastros.api_tripulantes_options": ("tripulantes:view", "relatorio_individual:view"),
    "cadastros.api_tripulante_get": ("tripulantes:view", "relatorio_individual:view"),
    "cadastros.api_tripulante_create": "tripulantes:create",
    "cadastros.api_tripulante_update": "tripulantes:edit",
    "cadastros.api_tripulante_delete": "tripulantes:delete",
    "cadastros.api_tripulante_inactivate": "tripulantes:delete",
    "cadastros.api_tripulante_reactivate": "tripulantes:edit",
    "cadastros.api_tripulante_delete_hard": "tripulantes:delete",
    "cadastros.api_tripulante_photo_get": ("tripulantes:view", "relatorio_individual:view"),
    "cadastros.api_tripulante_photo_post": "tripulantes:edit",
    "cadastros.api_tripulante_photo_delete": "tripulantes:edit",
    "cadastros.api_tripulante_files_list": "tripulantes_file:view",
    "cadastros.api_tripulante_files_upload": "tripulantes_file:create",
    "cadastros.api_tripulante_file_get": "tripulantes_file:view",
    "cadastros.api_tripulante_file_delete": "tripulantes_file:delete",
    "cadastros.api_treinamentos_list": "treinamentos:view",
    "cadastros.api_treinamentos_options": "treinamentos:view",
    "cadastros.api_treinamento_get": "treinamentos:view",
    "cadastros.api_treinamento_create": "treinamentos:create",
    "cadastros.api_treinamento_update": "treinamentos:edit",
    "cadastros.api_treinamento_delete": "treinamentos:delete",
    "cadastros.api_treinamento_attachments_list": "treinamentos_anexos:view",
    "cadastros.api_treinamento_attachments_upload": "treinamentos_anexos:create",
    "cadastros.api_treinamento_attachment_get": "treinamentos_anexos:view",
    "cadastros.api_treinamento_attachment_delete": "treinamentos_anexos:delete",
    "cadastros.tripulantes_new": "tripulantes:create",
    "cadastros.tripulantes_edit": "tripulantes:edit",
    "cadastros.tripulantes_delete": "tripulantes:delete",
    "cadastros.tripulante_file_tab": "tripulantes_file:view",
    "cadastros.tripulante_file_upload": "tripulantes_file:create",
    "cadastros.tripulante_file_get": "tripulantes_file:view",
    "cadastros.tripulante_file_get_by_source": "tripulantes_file:view",
    "cadastros.tripulante_file_delete": "tripulantes_file:delete",
    "cadastros.tripulante_file_replace": "tripulantes_file:replace",
    "cadastros.treinamentos_list": "treinamentos:view",
    "cadastros.treinamentos_new": "treinamentos:create",
    "cadastros.treinamentos_edit": "treinamentos:edit",
    "cadastros.treinamentos_delete": "treinamentos:delete",
    "cadastros.treinamentos_anexo_upload": "treinamentos_anexos:create",
    "cadastros.treinamentos_anexo_get": "treinamentos_anexos:view",
    "cadastros.treinamentos_anexo_delete": "treinamentos_anexos:delete",
    "cadastros.equipamentos_list": "equipamentos:view",
    "cadastros.equipamentos_new": "equipamentos:create",
    "cadastros.equipamentos_edit": "equipamentos:edit",
    "cadastros.equipamentos_delete": "equipamentos:delete",
    "cadastros.tipos_list": "tipos_treinamento:view",
    "cadastros.tipos_new": "tipos_treinamento:create",
    "cadastros.tipos_edit": "tipos_treinamento:edit",
    "cadastros.tipos_delete": "tipos_treinamento:delete",
    "cadastros.api_training_master_options": "tipos_treinamento:view",
    "cadastros.api_training_master_types_list": "tipos_treinamento:view",
    "cadastros.api_training_master_type_get": "tipos_treinamento:view",
    "cadastros.api_training_master_type_create": "tipos_treinamento:create",
    "cadastros.api_training_master_type_update": "tipos_treinamento:edit",
    "cadastros.api_training_master_type_delete": "tipos_treinamento:delete",
    "cadastros.api_training_master_segments_list": "tipos_treinamento:view",
    "cadastros.api_training_master_segment_get": "tipos_treinamento:view",
    "cadastros.api_training_master_segment_create": "tipos_treinamento:create",
    "cadastros.api_training_master_segment_update": "tipos_treinamento:edit",
    "cadastros.api_training_master_segment_delete": "tipos_treinamento:delete",
    "cadastros.api_training_master_hours_list": "tipos_treinamento:view",
    "cadastros.api_training_master_hour_get": "tipos_treinamento:view",
    "cadastros.api_training_master_hour_create": "tipos_treinamento:create",
    "cadastros.api_training_master_hour_update": "tipos_treinamento:edit",
    "cadastros.api_training_master_hour_delete": "tipos_treinamento:delete",
    "cadastros.api_training_program_tripulantes_options": "treinamentos:view",
    "cadastros.api_training_program_template": "treinamentos:view",
    "cadastros.api_training_program_records_list": "treinamentos:view",
    "cadastros.api_training_program_record_get": "treinamentos:view",
    "cadastros.api_training_program_batch_create": "treinamentos:create",
    "cadastros.api_training_program_record_update": "treinamentos:edit",
    "cadastros.api_training_program_record_delete": "treinamentos:delete",
    # Usuários
    "admin.usuarios_list": "usuarios:view",
    "admin.usuarios_new": "usuarios:manage",
    "admin.usuarios_edit": "usuarios:manage",
    "admin.monitoramento_sistema": "monitoramento:view",
    "admin.manual_usuario_pdf": "monitoramento:view",
    "admin.notificacoes_list": "notificacoes:view",
    "admin.notificacoes_new": "notificacoes:edit",
    "admin.notificacoes_edit": "notificacoes:edit",
    "admin.notificacoes_manual_send": "notificacoes:edit",
    "admin.backups_list": "backups:view",
    "admin.backups_run": ("backups:run", "tech_ops:manage"),
    "admin.auditoria_list": "auditoria:view",
    "admin.auditoria_export_pdf": "auditoria:view",
    "admin.jobs_requeue": "tech_ops:manage",
    "admin.jobs_status": "tech_ops:manage",
}

PUBLIC_ENDPOINTS = {
    "static",
    "dashboard.home",
    "auth.login",
    "auth.logout",
    "auth.api_session_state",
    "auth.api_session_login",
    "auth.api_session_logout",
    "auth.api_me",
    "auth.api_capabilities",
    "internal_metrics",
    "healthz",
}

DEFAULT_LANDING_ENDPOINT = "dashboard.dashboard"
LANDING_ENDPOINT_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("dashboard.dashboard", "dashboard:view"),
    ("cadastros.tripulantes_list", "tripulantes:view"),
    ("cadastros.tripulantes_list", "relatorio_individual:view"),
    ("cadastros.treinamentos_list", "treinamentos:view"),
    ("cadastros.equipamentos_list", "equipamentos:view"),
    ("cadastros.tipos_list", "tipos_treinamento:view"),
    ("operacoes.missoes_list", "missoes:view"),
    ("operacoes.pernoites_list", "pernoites:view"),
    ("bases.index", "bases:view"),
    ("relatorios.habilitacoes_consolidado", "relatorio_habilitacoes:view"),
    ("admin.usuarios_list", "usuarios:view"),
)

ROLE_BRIDGE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "gestora": ("usuarios:manage",),
}

CANONICAL_AUTHORIZATION_MATRIX: dict[str, dict[str, set[str]]] = {
    "operador": {
        "m1_pessoas_operacionais": {"view", "create", "edit", "inactivate"},
        "m2_treinamento_habilitacao": {"view", "create", "edit", "catalog_manage"},
        "m3_operacoes_missao_pernoite": {"view", "create", "edit"},
        "m4_produtividade_competencia": {"view", "review_mark", "review_unmark", "exception_execute"},
        "m5_governanca_acesso_compliance": {"view"},
        "m6_projecoes_operacionais": {"view"},
    },
    "revisor": {
        "m1_pessoas_operacionais": {"view"},
        "m2_treinamento_habilitacao": {"view"},
        "m3_operacoes_missao_pernoite": {"view"},
        "m4_produtividade_competencia": {
            "view",
            "review_mark",
            "review_unmark",
            "competencia_close",
        },
        "m5_governanca_acesso_compliance": {"view", "audit_read"},
        "m6_projecoes_operacionais": {"view"},
    },
    "gestora": {
        "m1_pessoas_operacionais": {"view", "create", "edit", "inactivate", "delete_hard", "manual_operate"},
        "m2_treinamento_habilitacao": {"view", "create", "edit", "delete_hard", "catalog_manage"},
        "m3_operacoes_missao_pernoite": {"view", "create", "edit", "delete_hard", "exception_execute"},
        "m4_produtividade_competencia": {
            "view",
            "review_mark",
            "review_unmark",
            "exception_execute",
            "competencia_close",
            "competencia_reopen",
        },
        "m5_governanca_acesso_compliance": {"view", "governance_manage", "audit_read", "tech_ops_manage"},
        "m6_projecoes_operacionais": {"view"},
    },
    "admin": {
        "m1_pessoas_operacionais": {"view"},
        "m2_treinamento_habilitacao": {"view"},
        "m3_operacoes_missao_pernoite": {"view"},
        "m4_produtividade_competencia": {"view", "audit_read"},
        "m5_governanca_acesso_compliance": {"view", "governance_manage", "audit_read", "tech_ops_manage"},
        "m6_projecoes_operacionais": {"view"},
    },
}

_PERMISSION_ACTION_HINTS: dict[str, str] = {
    "view": "view",
    "create": "create",
    "edit": "edit",
    "delete": "delete_hard",
    "manage": "governance_manage",
}

_PERMISSION_DOMAIN_HINTS: dict[str, str] = {
    "tripulantes": "m1_pessoas_operacionais",
    "tripulantes_file": "m1_pessoas_operacionais",
    "bases": "m1_pessoas_operacionais",
    "pilotos": "m1_pessoas_operacionais",
    "treinamentos": "m2_treinamento_habilitacao",
    "treinamentos_anexos": "m2_treinamento_habilitacao",
    "treinamentos_legacy": "m2_treinamento_habilitacao",
    "tipos_treinamento": "m2_treinamento_habilitacao",
    "equipamentos": "m2_treinamento_habilitacao",
    "missoes": "m3_operacoes_missao_pernoite",
    "pernoites": "m3_operacoes_missao_pernoite",
    "produtividade_conferencia": "m4_produtividade_competencia",
    "produtividade_adicionais": "m4_produtividade_competencia",
    "competencias": "m4_produtividade_competencia",
    "usuarios": "m5_governanca_acesso_compliance",
    "notificacoes": "m5_governanca_acesso_compliance",
    "backups": "m5_governanca_acesso_compliance",
    "monitoramento": "m5_governanca_acesso_compliance",
    "auditoria": "m5_governanca_acesso_compliance",
    "tech_ops": "m5_governanca_acesso_compliance",
    "dashboard": "m6_projecoes_operacionais",
    "relatorios": "m6_projecoes_operacionais",
    "relatorio_habilitacoes": "m6_projecoes_operacionais",
    "relatorio_individual": "m6_projecoes_operacionais",
    "relatorio_produtividade": "m6_projecoes_operacionais",
    "tv_vencimentos": "m6_projecoes_operacionais",
    "tv_produtividade": "m6_projecoes_operacionais",
}

_ACTION_PRIORITY: tuple[str, ...] = (
    "delete_hard",
    "inactivate",
    "competencia_reopen",
    "competencia_close",
    "exception_execute",
    "review_unmark",
    "review_mark",
    "catalog_manage",
    "governance_manage",
    "tech_ops_manage",
    "manual_operate",
    "edit",
    "create",
    "audit_read",
    "view",
)

_LEGACY_FLOW_MODES = {"enabled", "observe", "read_only", "disabled"}
_LEGACY_MUTATING_ACTIONS = {
    "create",
    "edit",
    "inactivate",
    "delete_hard",
    "review_mark",
    "review_unmark",
    "exception_execute",
    "governance_manage",
    "catalog_manage",
    "competencia_close",
    "competencia_reopen",
    "manual_operate",
    "tech_ops_manage",
}


def _permission_to_canonical_actions(permission_key: str) -> set[str]:
    key = str(permission_key or "").strip().lower()
    if not key:
        return set()
    if key in {"produtividade_conferencia:mark"}:
        return {"review_mark"}
    if key in {"produtividade_conferencia:unmark"}:
        return {"review_unmark", "exception_execute"}
    if key in {"competencias:close"}:
        return {"competencia_close"}
    if key in {"competencias:reopen"}:
        return {"competencia_reopen", "exception_execute"}
    if key in {"competencias:review"}:
        return {"governance_manage"}
    if key in {"treinamentos_legacy:write"}:
        return {"manual_operate"}
    if key in {"auditoria:view"}:
        return {"audit_read"}
    if key in {"tech_ops:manage", "backups:run"}:
        return {"tech_ops_manage"}
    suffix = key.split(":", 1)[-1]
    mapped = _PERMISSION_ACTION_HINTS.get(suffix)
    return {mapped} if mapped else set()


def _permission_to_domain(permission_key: str) -> str | None:
    key = str(permission_key or "").strip().lower()
    if not key:
        return None
    prefix = key.split(":", 1)[0]
    return _PERMISSION_DOMAIN_HINTS.get(prefix)


def observability_scope_from_permissions(
    permission_keys: tuple[str, ...] | list[str] | set[str],
) -> tuple[str, str]:
    normalized = [str(item or "").strip() for item in permission_keys if str(item or "").strip()]
    if not normalized:
        return ("m5_governanca_acesso_compliance", "manual_operate")

    domains: list[str] = []
    actions: set[str] = set()
    for permission_key in normalized:
        domain = _permission_to_domain(permission_key)
        if domain:
            domains.append(domain)
        actions.update(_permission_to_canonical_actions(permission_key))

    resolved_domain = domains[0] if domains else "m5_governanca_acesso_compliance"
    resolved_action = "manual_operate"
    for candidate in _ACTION_PRIORITY:
        if candidate in actions:
            resolved_action = candidate
            break
    return (resolved_domain, resolved_action)


def _permission_gate_should_trace(permission_keys: tuple[str, ...] | list[str] | set[str]) -> bool:
    if has_request_context() and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        return True
    _domain, action = observability_scope_from_permissions(permission_keys)
    return action != "view"


def _entity_hint_from_kwargs(kwargs: dict) -> tuple[str | None, int | None]:
    for key, value in (kwargs or {}).items():
        if not str(key).endswith("_id"):
            continue
        entity_name = str(key)[:-3].strip().lower()
        try:
            entity_id = int(value)
        except (TypeError, ValueError):
            continue
        if entity_name:
            return (entity_name, entity_id)
    return (None, None)


def legacy_flow_write_mode() -> str:
    raw = str(os.getenv("LEGACY_FLOW_WRITE_MODE", "enabled") or "").strip().lower()
    if raw not in _LEGACY_FLOW_MODES:
        return "enabled"
    return raw


def _legacy_flow_targets_mutation(requirement: AuthorizationRequirement) -> bool:
    action = str(requirement.action or "").strip().lower()
    if action in _LEGACY_MUTATING_ACTIONS:
        return True
    if has_request_context() and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        return True
    return False


def _evaluate_legacy_flow_policy(requirement: AuthorizationRequirement) -> tuple[bool, int, str, str]:
    if not requirement.legacy_flow:
        return (True, 200, "legacy_flow_allowed", "")
    mode = legacy_flow_write_mode()
    if mode in {"enabled", "observe"}:
        return (True, 200, "legacy_flow_allowed", "")
    if mode == "disabled":
        return (
            False,
            410,
            "legacy_flow_disabled",
            "Fluxo legado desativado por política de descomissionamento.",
        )
    if mode == "read_only" and _legacy_flow_targets_mutation(requirement):
        return (
            False,
            409,
            "legacy_flow_read_only",
            "Fluxo legado em modo somente leitura. Utilize o writer canônico.",
        )
    return (True, 200, "legacy_flow_allowed", "")


def _policy_block_http_response(*, status: int, code: str, message: str):
    if expects_json_response():
        return error_payload(message, status=status, code=code)
    if expects_binary_asset_response():
        return "", status
    if status == 401:
        next_url = safe_next_url(
            request.full_path if request.method == "GET" else None,
            url_for("dashboard.dashboard"),
        )
        return redirect(url_for("auth.login", next=next_url))
    abort(status)


def granted_canonical_actions_for_user(user) -> set[str]:
    permissions = set(getattr(user, "granted_permissions", set()) or set())
    actions: set[str] = set()
    for permission_key in permissions:
        actions.update(_permission_to_canonical_actions(permission_key))
    return actions


def normalize_permissions(value, *, perfil: str = "operador") -> set[str]:
    if perfil == "gestora":
        return set(ALL_PERMISSION_KEYS)

    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return set(DEFAULT_OPERATOR_PERMISSIONS)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return set(DEFAULT_OPERATOR_PERMISSIONS)
    elif isinstance(value, (list, tuple, set)):
        parsed = list(value)
    else:
        return set(DEFAULT_OPERATOR_PERMISSIONS)

    if not isinstance(parsed, (list, tuple, set)):
        return set(DEFAULT_OPERATOR_PERMISSIONS)

    selected = {str(item) for item in parsed if str(item) in ALL_PERMISSION_KEYS}
    dependencies = {
        "usuarios:manage": {"usuarios:view"},
        "notificacoes:edit": {"notificacoes:view"},
        "backups:run": {"backups:view", "tech_ops:manage"},
        "bases:manage": {"bases:view"},
        "missoes:create": {"missoes:view"},
        "missoes:edit": {"missoes:view"},
        "missoes:delete": {"missoes:view"},
        "pernoites:create": {"pernoites:view"},
        "pernoites:edit": {"pernoites:view"},
        "pernoites:delete": {"pernoites:view"},
        "tripulantes:create": {"tripulantes:view"},
        "tripulantes:edit": {"tripulantes:view"},
        "tripulantes:delete": {"tripulantes:view"},
        "tripulantes_file:view": {"tripulantes:view"},
        "tripulantes_file:create": {"tripulantes_file:view", "tripulantes:edit"},
        "tripulantes_file:delete": {"tripulantes_file:view", "tripulantes:edit"},
        "tripulantes_file:replace": {"tripulantes_file:view", "tripulantes:edit", "tripulantes_file:create"},
        "treinamentos:create": {"treinamentos:view"},
        "treinamentos:edit": {"treinamentos:view"},
        "treinamentos:delete": {"treinamentos:view"},
        "treinamentos_legacy:write": {"treinamentos:view", "treinamentos:create", "treinamentos:edit"},
        "treinamentos_anexos:create": {"treinamentos_anexos:view", "treinamentos:edit"},
        "treinamentos_anexos:delete": {"treinamentos_anexos:view", "treinamentos:edit"},
        "equipamentos:create": {"equipamentos:view"},
        "equipamentos:edit": {"equipamentos:view"},
        "equipamentos:delete": {"equipamentos:view"},
        "tipos_treinamento:create": {"tipos_treinamento:view"},
        "tipos_treinamento:edit": {"tipos_treinamento:view"},
        "tipos_treinamento:delete": {"tipos_treinamento:view"},
        "competencias:review": {"competencias:view", "relatorio_produtividade:view"},
        "competencias:close": {"competencias:view", "relatorio_produtividade:view"},
        "competencias:reopen": {"competencias:view", "relatorio_produtividade:view"},
        "produtividade_conferencia:mark": {"relatorio_produtividade:view"},
        "produtividade_conferencia:unmark": {"relatorio_produtividade:view", "produtividade_conferencia:mark"},
        "tech_ops:manage": {"monitoramento:view"},
        "produtividade_adicionais:create": {"produtividade_adicionais:view"},
        "produtividade_adicionais:edit": {"produtividade_adicionais:view"},
        "produtividade_adicionais:delete": {"produtividade_adicionais:view"},
    }
    for key in list(selected):
        selected.update(dependencies.get(key, set()))
    return selected or set(DEFAULT_OPERATOR_PERMISSIONS)


def serialize_permissions(value, *, perfil: str = "operador") -> str:
    normalized = sorted(normalize_permissions(value, perfil=perfil))
    return json.dumps(normalized, ensure_ascii=True)


def user_has_any_permission(user, permission_keys: tuple[str, ...] | list[str] | set[str]) -> bool:
    keys = tuple(str(item) for item in permission_keys if str(item or "").strip())
    if not keys:
        return True
    if not hasattr(user, "has_permission"):
        return False
    return any(bool(user.has_permission(key)) for key in keys)


def _request_justification(fields: tuple[str, ...]) -> str:
    json_payload = request.get_json(silent=True) if has_request_context() else None
    for field in fields:
        if json_payload and isinstance(json_payload, dict):
            value = str(json_payload.get(field) or "").strip()
            if value:
                return value
        if has_request_context():
            value = str(request.form.get(field, "") or "").strip()
            if value:
                return value
            value = str(request.args.get(field, "") or "").strip()
            if value:
                return value
    return ""


def evaluate_authorization_requirement(user, requirement: AuthorizationRequirement) -> AuthorizationDecision:
    if requirement.domain not in AUTHZ_DOMAIN_KEYS:
        return AuthorizationDecision(
            allowed=False,
            status=500,
            code="authz_domain_invalid",
            message="Domínio de autorização não reconhecido.",
            requirement=requirement,
        )
    if requirement.action not in AUTHZ_ACTION_CATALOG:
        return AuthorizationDecision(
            allowed=False,
            status=500,
            code="authz_action_invalid",
            message="Ação de autorização não reconhecida.",
            requirement=requirement,
        )
    if not getattr(user, "is_authenticated", False):
        return AuthorizationDecision(
            allowed=False,
            status=401,
            code="auth_required",
            message="Autenticação obrigatória ou sessão expirada.",
            requirement=requirement,
        )
    actor_profile = str(getattr(user, "perfil", "") or "").strip().lower()
    role_scope = CANONICAL_AUTHORIZATION_MATRIX.get(actor_profile)
    if isinstance(role_scope, dict):
        allowed_actions_for_domain = role_scope.get(requirement.domain, set())
        if requirement.action not in allowed_actions_for_domain:
            enforce_role_matrix = bool(current_app.config.get("AUTHZ_ENFORCE_ROLE_MATRIX", False)) if has_request_context() else False
            shadow_log_enabled = bool(current_app.config.get("AUTHZ_ROLE_MATRIX_SHADOW_LOG", True)) if has_request_context() else False
            if enforce_role_matrix:
                return AuthorizationDecision(
                    allowed=False,
                    status=403,
                    code="authz_role_matrix_forbidden",
                    message="Ação não autorizada para o perfil informado.",
                    requirement=requirement,
                )
            if shadow_log_enabled:
                current_app.logger.warning(
                    "Shadow authz role-matrix mismatch. profile=%s domain=%s action=%s",
                    actor_profile,
                    requirement.domain,
                    requirement.action,
                )
    if not user_has_any_permission(user, requirement.permission_keys):
        return AuthorizationDecision(
            allowed=False,
            status=403,
            code="forbidden",
            message="Acesso negado para esta operação.",
            requirement=requirement,
        )
    if requirement.require_justification and not _request_justification(requirement.justification_fields):
        return AuthorizationDecision(
            allowed=False,
            status=400,
            code="authz_justification_required",
            message="Esta ação exige justificativa obrigatória.",
            requirement=requirement,
        )
    return AuthorizationDecision(
        allowed=True,
        status=200,
        code="authz_allowed",
        message="Acesso autorizado.",
        requirement=requirement,
    )


def _unauthorized_http_response(*, status: int, code: str, message: str):
    if expects_json_response():
        return error_payload(message, status=status, code=code)
    if expects_binary_asset_response():
        return "", status
    if status == 401:
        next_url = safe_next_url(
            request.full_path if request.method == "GET" else None,
            url_for("dashboard.dashboard"),
        )
        return redirect(url_for("auth.login", next=next_url))
    if status == 400:
        return error_payload(message, status=status, code=code)
    abort(status)


def _invoke_view_with_supported_kwargs(view, *args, **kwargs):
    if not kwargs:
        return view(*args)
    try:
        return view(*args, **kwargs)
    except TypeError as exc:
        if "unexpected keyword argument" not in str(exc):
            raise
        try:
            signature = inspect.signature(view)
        except (TypeError, ValueError):
            raise
        if any(param.kind == inspect.Parameter.VAR_KEYWORD for param in signature.parameters.values()):
            raise
        allowed_param_names = {
            name
            for name, param in signature.parameters.items()
            if param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        }
        filtered_kwargs = {key: value for key, value in kwargs.items() if key in allowed_param_names}
        if len(filtered_kwargs) == len(kwargs):
            raise
        return view(*args, **filtered_kwargs)


def action_required(
    *,
    domain: str,
    action: str,
    permission_keys: tuple[str, ...] | list[str] | set[str],
    require_justification: bool = False,
    exception: bool = False,
    legacy_flow: bool = False,
):
    requirement = AuthorizationRequirement(
        domain=domain,
        action=action,
        permission_keys=tuple(permission_keys),
        require_justification=require_justification,
        exception=exception,
        legacy_flow=legacy_flow,
    )

    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            begin_command_context(
                domain=requirement.domain,
                action=requirement.action,
                exception=requirement.exception,
                legacy_flow=requirement.legacy_flow,
                permission_keys=requirement.permission_keys,
                context={
                    "authorization_source": "action_required",
                    "legacy_mode": legacy_flow_write_mode() if requirement.legacy_flow else None,
                },
            )
            entity_name, entity_id = _entity_hint_from_kwargs(kwargs)
            if entity_name and entity_id is not None:
                attach_command_entity(entidade=entity_name, entidade_id=entity_id)

            decision = evaluate_authorization_requirement(current_user, requirement)
            if not decision.allowed:
                justification = _request_justification(requirement.justification_fields)
                if requirement.exception:
                    record_exception_attempt(
                        code=decision.code,
                        message=decision.message,
                        justificativa=justification,
                        context={"authorization_status": decision.status},
                    )
                record_authorization_denied(
                    domain=requirement.domain,
                    action=requirement.action,
                    code=decision.code,
                    message=decision.message,
                    context={
                        "authorization_status": decision.status,
                        "require_justification": bool(requirement.require_justification),
                    },
                )
                return _unauthorized_http_response(
                    status=decision.status,
                    code=decision.code,
                    message=decision.message,
                )
            allowed_by_legacy, legacy_status, legacy_code, legacy_message = _evaluate_legacy_flow_policy(requirement)
            if not allowed_by_legacy:
                record_rule_rejected(
                    code=legacy_code,
                    message=legacy_message,
                    context={
                        "legacy_mode": legacy_flow_write_mode(),
                        "legacy_flow": True,
                        "authorization_status": decision.status,
                    },
                )
                return _policy_block_http_response(
                    status=legacy_status,
                    code=legacy_code,
                    message=legacy_message,
                )
            if requirement.exception:
                record_exception_attempt(
                    code="exception_attempt",
                    message="Tentativa de execução de comando excepcional.",
                    justificativa=_request_justification(requirement.justification_fields),
                    context={"authorization_status": decision.status},
                )

            try:
                response = current_app.make_response(_invoke_view_with_supported_kwargs(view, *args, **kwargs))
            except Exception as exc:
                record_technical_failure(
                    code="command_exception",
                    message=f"Falha técnica na execução do comando: {exc.__class__.__name__}",
                    context={"exception_type": exc.__class__.__name__},
                )
                raise
            finalize_command_success_if_needed(
                response_status=response.status_code,
                context={"http_status": int(response.status_code)},
            )
            return response

        wrapped_view._authz_decorated = True  # type: ignore[attr-defined]
        wrapped_view._authz_requirement = requirement  # type: ignore[attr-defined]
        return wrapped_view

    return decorator


def action_required_from_request(
    requirement_resolver: Callable[[], AuthorizationRequirement],
):
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            requirement = requirement_resolver()
            begin_command_context(
                domain=requirement.domain,
                action=requirement.action,
                exception=requirement.exception,
                legacy_flow=requirement.legacy_flow,
                permission_keys=requirement.permission_keys,
                context={
                    "authorization_source": "action_required_from_request",
                    "legacy_mode": legacy_flow_write_mode() if requirement.legacy_flow else None,
                },
            )
            entity_name, entity_id = _entity_hint_from_kwargs(kwargs)
            if entity_name and entity_id is not None:
                attach_command_entity(entidade=entity_name, entidade_id=entity_id)

            decision = evaluate_authorization_requirement(current_user, requirement)
            if not decision.allowed:
                justification = _request_justification(requirement.justification_fields)
                if requirement.exception:
                    record_exception_attempt(
                        code=decision.code,
                        message=decision.message,
                        justificativa=justification,
                        context={"authorization_status": decision.status},
                    )
                record_authorization_denied(
                    domain=requirement.domain,
                    action=requirement.action,
                    code=decision.code,
                    message=decision.message,
                    context={
                        "authorization_status": decision.status,
                        "require_justification": bool(requirement.require_justification),
                    },
                )
                return _unauthorized_http_response(
                    status=decision.status,
                    code=decision.code,
                    message=decision.message,
                )
            allowed_by_legacy, legacy_status, legacy_code, legacy_message = _evaluate_legacy_flow_policy(requirement)
            if not allowed_by_legacy:
                record_rule_rejected(
                    code=legacy_code,
                    message=legacy_message,
                    context={
                        "legacy_mode": legacy_flow_write_mode(),
                        "legacy_flow": True,
                        "authorization_status": decision.status,
                    },
                )
                return _policy_block_http_response(
                    status=legacy_status,
                    code=legacy_code,
                    message=legacy_message,
                )
            if requirement.exception:
                record_exception_attempt(
                    code="exception_attempt",
                    message="Tentativa de execução de comando excepcional.",
                    justificativa=_request_justification(requirement.justification_fields),
                    context={"authorization_status": decision.status},
                )

            try:
                response = current_app.make_response(_invoke_view_with_supported_kwargs(view, *args, **kwargs))
            except Exception as exc:
                record_technical_failure(
                    code="command_exception",
                    message=f"Falha técnica na execução do comando: {exc.__class__.__name__}",
                    context={"exception_type": exc.__class__.__name__},
                )
                raise
            finalize_command_success_if_needed(
                response_status=response.status_code,
                context={"http_status": int(response.status_code)},
            )
            return response

        wrapped_view._authz_decorated = True  # type: ignore[attr-defined]
        wrapped_view._authz_dynamic_requirement = requirement_resolver  # type: ignore[attr-defined]
        return wrapped_view

    return decorator


def resolve_landing_endpoint_for_user(user) -> str:
    if not getattr(user, "is_authenticated", False):
        return DEFAULT_LANDING_ENDPOINT
    if getattr(user, "perfil", "") == "gestora":
        return DEFAULT_LANDING_ENDPOINT
    if not hasattr(user, "has_permission"):
        return DEFAULT_LANDING_ENDPOINT
    for endpoint, permission_key in LANDING_ENDPOINT_CANDIDATES:
        try:
            if user.has_permission(permission_key):
                return endpoint
        except Exception:
            continue
    return DEFAULT_LANDING_ENDPOINT


def resolve_landing_url_for_user(user) -> str:
    if not has_request_context():
        return "/dashboard"
    endpoint = resolve_landing_endpoint_for_user(user)
    try:
        return url_for(endpoint)
    except BuildError:
        return url_for("dashboard.dashboard")


def endpoint_required_permission(endpoint: str | None):
    if not endpoint:
        return None
    if endpoint in PUBLIC_ENDPOINTS:
        return None
    if "." not in endpoint:
        return None
    return ENDPOINT_PERMISSION_MAP.get(endpoint)


def endpoint_has_explicit_authorization(endpoint: str | None) -> bool:
    if not endpoint or not has_request_context():
        return False
    view = current_app.view_functions.get(endpoint)
    return bool(view and getattr(view, "_authz_decorated", False))


def _evaluate_view_declared_authorization(user, endpoint: str) -> bool | None:
    if not has_request_context():
        return None
    view = current_app.view_functions.get(endpoint)
    if not view or not getattr(view, "_authz_decorated", False):
        return None
    requirement = getattr(view, "_authz_requirement", None)
    if isinstance(requirement, AuthorizationRequirement):
        return evaluate_authorization_requirement(user, requirement).allowed
    dynamic_requirement = getattr(view, "_authz_dynamic_requirement", None)
    if callable(dynamic_requirement):
        try:
            resolved = dynamic_requirement()
        except Exception:
            return False
        if isinstance(resolved, AuthorizationRequirement):
            return evaluate_authorization_requirement(user, resolved).allowed
    permission_keys = getattr(view, "_authz_permission_keys", None)
    if isinstance(permission_keys, (tuple, list, set)):
        return user_has_any_permission(user, tuple(permission_keys))
    return None


def is_endpoint_permitted(user, endpoint: str | None) -> bool:
    if not endpoint:
        return True
    if endpoint in PUBLIC_ENDPOINTS:
        return True
    if "." not in endpoint:
        return True
    resolved_from_view = _evaluate_view_declared_authorization(user, endpoint)
    if resolved_from_view is not None:
        return bool(resolved_from_view)
    permission_key = endpoint_required_permission(endpoint)
    if not permission_key:
        return False
    if not getattr(user, "is_authenticated", False):
        return False
    if not hasattr(user, "has_permission"):
        return False
    if isinstance(permission_key, (tuple, list, set)):
        return any(user.has_permission(item) for item in permission_key)
    return bool(user.has_permission(permission_key))


def role_required(*roles):
    bridged_permissions: set[str] = set()
    for role in roles:
        bridged_permissions.update(ROLE_BRIDGE_PERMISSIONS.get(str(role), ()))
    if bridged_permissions:
        return permission_required(*sorted(bridged_permissions))

    # Compatibilidade defensiva para papéis legados não mapeados.
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            if not current_user.is_authenticated:
                return _unauthorized_http_response(
                    status=401,
                    code="auth_required",
                    message="Autenticação obrigatória ou sessão expirada.",
                )
            if getattr(current_user, "perfil", "") not in roles:
                abort(403)
            return view(*args, **kwargs)

        wrapped_view._authz_decorated = True  # type: ignore[attr-defined]
        return wrapped_view

    return decorator


def permission_required(*permission_keys: str):
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            should_trace = _permission_gate_should_trace(permission_keys)
            trace_domain, trace_action = observability_scope_from_permissions(permission_keys)
            if should_trace:
                begin_command_context(
                    domain=trace_domain,
                    action=trace_action,
                    exception=False,
                    legacy_flow=True,
                    permission_keys=permission_keys,
                    context={"authorization_source": "permission_required"},
                )
                entity_name, entity_id = _entity_hint_from_kwargs(kwargs)
                if entity_name and entity_id is not None:
                    attach_command_entity(entidade=entity_name, entidade_id=entity_id)

            if not current_user.is_authenticated:
                if should_trace:
                    record_authorization_denied(
                        domain=trace_domain,
                        action=trace_action,
                        code="auth_required",
                        message="Autenticação obrigatória ou sessão expirada.",
                        context={"authorization_status": 401},
                    )
                return _unauthorized_http_response(
                    status=401,
                    code="auth_required",
                    message="Autenticação obrigatória ou sessão expirada.",
                )
            allowed = user_has_any_permission(current_user, permission_keys)
            if not allowed:
                if should_trace:
                    record_authorization_denied(
                        domain=trace_domain,
                        action=trace_action,
                        code="forbidden",
                        message="Acesso negado para esta operação.",
                        context={"authorization_status": 403},
                    )
                return _unauthorized_http_response(
                    status=403,
                    code="forbidden",
                    message="Acesso negado para esta operação.",
                )
            try:
                response = current_app.make_response(view(*args, **kwargs))
            except Exception as exc:
                if should_trace:
                    record_technical_failure(
                        code="command_exception",
                        message=f"Falha técnica na execução do comando: {exc.__class__.__name__}",
                        context={"exception_type": exc.__class__.__name__},
                    )
                raise
            if should_trace:
                finalize_command_success_if_needed(
                    response_status=response.status_code,
                    context={"http_status": int(response.status_code)},
                )
            return response

        wrapped_view._authz_decorated = True  # type: ignore[attr-defined]
        wrapped_view._authz_permission_keys = tuple(permission_keys)  # type: ignore[attr-defined]
        return wrapped_view

    return decorator
