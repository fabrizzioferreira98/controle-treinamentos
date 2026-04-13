from __future__ import annotations

import json
import re
import time
from typing import Any
from uuid import uuid4

from flask import current_app, g, has_request_context, request
from flask_login import current_user


class _NoopMetric:
    def labels(self, *args, **kwargs):
        return self

    def inc(self, *args, **kwargs):
        return None


try:
    from prometheus_client import Counter, REGISTRY
except ImportError:
    class _MockMetric:
        def __init__(self, *args, **kwargs):
            pass

        def labels(self, *args, **kwargs):
            return self

        def inc(self, *args, **kwargs):
            pass

    Counter = _MockMetric  # type: ignore[assignment]
    REGISTRY = None  # type: ignore[assignment]

from ..audit import normalize_audit_payload

COMMAND_EVENT_RESULTS = {
    "sucesso",
    "negado_autorizacao",
    "bloqueado_estado",
    "recusado_regra",
    "falha_tecnica",
    "tentativa_excecao",
}

def _build_command_events_counter():
    try:
        return Counter(
            "domain_command_events_total",
            "Eventos de comando sensível por domínio/ação/resultado.",
            ["domain", "action", "result", "channel"],
        )
    except ValueError:
        if REGISTRY is not None:
            existing = getattr(REGISTRY, "_names_to_collectors", {}).get("domain_command_events_total")
            if existing is not None:
                return existing
        return _NoopMetric()


COMMAND_EVENTS_TOTAL = _build_command_events_counter()

_ENTITY_DOMAIN_HINTS: dict[str, str] = {
    "tripulante": "m1_pessoas_operacionais",
    "piloto": "m1_pessoas_operacionais",
    "base": "m1_pessoas_operacionais",
    "tipo_treinamento": "m2_treinamento_habilitacao",
    "segmento_teorico": "m2_treinamento_habilitacao",
    "horas_voo_aeronave": "m2_treinamento_habilitacao",
    "treinamento": "m2_treinamento_habilitacao",
    "treinamento_anexo_pdf": "m2_treinamento_habilitacao",
    "missao_operacional": "m3_operacoes_missao_pernoite",
    "pernoite_operacional": "m3_operacoes_missao_pernoite",
    "produtividade_conferencia": "m4_produtividade_competencia",
    "produtividade_adicional_excepcional": "m4_produtividade_competencia",
    "competencia_produtividade": "m4_produtividade_competencia",
    "usuario": "m5_governanca_acesso_compliance",
    "notificacao_email": "m5_governanca_acesso_compliance",
}

_MUTATING_HTTP_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _truncate_text(value: str, *, limit: int = 500) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    return f"{text[:limit]}...[truncated]"


def _normalize_metric_label(value: str | None, *, fallback: str) -> str:
    lowered = str(value or "").strip().lower()
    if not lowered:
        return fallback
    lowered = re.sub(r"[^a-z0-9_]+", "_", lowered).strip("_")
    return lowered[:80] or fallback


def _safe_bool(value: Any) -> bool:
    return bool(value)


def _safe_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_json_payload(value: Any):
    if value is None:
        return None
    return normalize_audit_payload(value)


def _safe_actor_user_id() -> int | None:
    try:
        if current_user.is_authenticated:
            return _safe_int(getattr(current_user, "id", None))
    except Exception:
        return None
    return None


def _safe_actor_profile() -> str | None:
    try:
        if current_user.is_authenticated:
            perfil = str(getattr(current_user, "perfil", "") or "").strip().lower()
            return perfil or None
    except Exception:
        return None
    return None


def _channel_from_request() -> str:
    if not has_request_context():
        return "background"
    path = (request.path or "").strip().lower()
    if path.startswith("/api/"):
        return "api"
    if request.method in _MUTATING_HTTP_METHODS:
        return "ssr_write"
    return "ssr_read"


def _guess_domain_from_entity(entidade: str | None) -> str | None:
    key = str(entidade or "").strip().lower()
    if not key:
        return None
    return _ENTITY_DOMAIN_HINTS.get(key)


def _safe_request_context() -> dict[str, Any]:
    if not has_request_context():
        return {}
    return {
        "method": request.method,
        "path": request.path,
        "endpoint": request.endpoint,
        "remote_addr": request.remote_addr,
    }


def _current_command_context() -> dict[str, Any]:
    if not has_request_context():
        return {}
    stored = getattr(g, "command_observability", None)
    if isinstance(stored, dict):
        return stored
    return {}


def _set_command_context(context: dict[str, Any]) -> None:
    if has_request_context():
        g.command_observability = context


def begin_command_context(
    *,
    domain: str,
    action: str,
    exception: bool = False,
    legacy_flow: bool = False,
    permission_keys: tuple[str, ...] | list[str] | set[str] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    command_id = uuid4().hex
    request_id = getattr(g, "request_id", None) if has_request_context() else None
    payload_context = dict(_safe_request_context())
    if context:
        payload_context.update(context)
    if permission_keys:
        payload_context["permission_keys"] = [str(item) for item in permission_keys if str(item or "").strip()]
    state = {
        "command_id": command_id,
        "domain": str(domain or "").strip() or "unknown_domain",
        "action": str(action or "").strip() or "unknown_action",
        "exception": _safe_bool(exception),
        "legacy_flow": _safe_bool(legacy_flow),
        "request_id": request_id,
        "started_at_monotonic": time.monotonic(),
        "context": payload_context,
        "success_emitted": False,
        "technical_failure_emitted": False,
    }
    _set_command_context(state)
    return state


def attach_command_entity(*, entidade: str | None, entidade_id: int | None) -> None:
    context = _current_command_context()
    if not context:
        return
    if entidade:
        context["entidade"] = str(entidade).strip()
    if entidade_id is not None:
        context["entidade_id"] = _safe_int(entidade_id)
    _set_command_context(context)


def _persist_command_event(record: dict[str, Any]) -> None:
    try:
        from ..db import get_db
    except Exception:
        return
    try:
        db = get_db()
    except Exception:
        return

    savepoint_created = False
    try:
        db.execute("SAVEPOINT cmd_obs_sp")
        savepoint_created = True
    except Exception:
        savepoint_created = False

    try:
        db.execute(
            """
            INSERT INTO auditoria_comandos_sensiveis (
                comando_id,
                request_id,
                ator_usuario_id,
                ator_perfil,
                dominio,
                acao,
                entidade,
                entidade_id,
                resultado,
                codigo_resultado,
                mensagem_resultado,
                estado_anterior,
                estado_novo,
                justificativa,
                contexto,
                payload_anterior,
                payload_novo,
                canal,
                fluxo_legado,
                excecao
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, %s
            )
            """,
            (
                record.get("comando_id"),
                record.get("request_id"),
                record.get("ator_usuario_id"),
                record.get("ator_perfil"),
                record.get("dominio"),
                record.get("acao"),
                record.get("entidade"),
                record.get("entidade_id"),
                record.get("resultado"),
                record.get("codigo_resultado"),
                record.get("mensagem_resultado"),
                record.get("estado_anterior"),
                record.get("estado_novo"),
                record.get("justificativa"),
                json.dumps(record.get("contexto") or {}, ensure_ascii=False),
                json.dumps(record.get("payload_anterior"), ensure_ascii=False)
                if record.get("payload_anterior") is not None
                else None,
                json.dumps(record.get("payload_novo"), ensure_ascii=False)
                if record.get("payload_novo") is not None
                else None,
                record.get("canal"),
                bool(record.get("fluxo_legado")),
                bool(record.get("excecao")),
            ),
        )
        if savepoint_created:
            db.execute("RELEASE SAVEPOINT cmd_obs_sp")
    except Exception:
        if savepoint_created:
            try:
                db.execute("ROLLBACK TO SAVEPOINT cmd_obs_sp")
            except Exception:
                pass


def emit_command_event(
    *,
    result: str,
    domain: str | None = None,
    action: str | None = None,
    code: str | None = None,
    message: str | None = None,
    entidade: str | None = None,
    entidade_id: int | None = None,
    estado_anterior: str | None = None,
    estado_novo: str | None = None,
    justificativa: str | None = None,
    payload_anterior: Any = None,
    payload_novo: Any = None,
    context: dict[str, Any] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    normalized_result = str(result or "").strip().lower() or "falha_tecnica"
    if normalized_result not in COMMAND_EVENT_RESULTS:
        normalized_result = "falha_tecnica"

    command_context = _current_command_context()
    resolved_domain = (
        str(domain or "").strip()
        or str(command_context.get("domain") or "").strip()
        or _guess_domain_from_entity(entidade)
        or "unknown_domain"
    )
    resolved_action = str(action or "").strip() or str(command_context.get("action") or "").strip() or "unknown_action"
    resolved_entity = str(entidade or "").strip() or str(command_context.get("entidade") or "").strip() or None
    resolved_entity_id = _safe_int(entidade_id if entidade_id is not None else command_context.get("entidade_id"))
    resolved_context = dict(command_context.get("context") or {})
    resolved_context.update(_safe_request_context())
    if context:
        resolved_context.update(context)

    request_id = command_context.get("request_id")
    if not request_id and has_request_context():
        request_id = getattr(g, "request_id", None)

    record = {
        "comando_id": str(command_context.get("command_id") or uuid4().hex),
        "request_id": request_id,
        "ator_usuario_id": _safe_actor_user_id(),
        "ator_perfil": _safe_actor_profile(),
        "dominio": resolved_domain,
        "acao": resolved_action,
        "entidade": resolved_entity,
        "entidade_id": resolved_entity_id,
        "resultado": normalized_result,
        "codigo_resultado": str(code or "").strip() or None,
        "mensagem_resultado": _truncate_text(str(message or "").strip()) or None,
        "estado_anterior": _truncate_text(str(estado_anterior or "").strip(), limit=120) or None,
        "estado_novo": _truncate_text(str(estado_novo or "").strip(), limit=120) or None,
        "justificativa": _truncate_text(str(justificativa or "").strip(), limit=600) or None,
        "contexto": _safe_json_payload(resolved_context) or {},
        "payload_anterior": _safe_json_payload(payload_anterior),
        "payload_novo": _safe_json_payload(payload_novo),
        "canal": _channel_from_request(),
        "fluxo_legado": bool(command_context.get("legacy_flow")),
        "excecao": bool(command_context.get("exception")),
    }

    COMMAND_EVENTS_TOTAL.labels(
        _normalize_metric_label(record["dominio"], fallback="unknown_domain"),
        _normalize_metric_label(record["acao"], fallback="unknown_action"),
        _normalize_metric_label(record["resultado"], fallback="unknown_result"),
        _normalize_metric_label(record["canal"], fallback="unknown_channel"),
    ).inc()

    try:
        current_app.logger.info(
            json.dumps(
                {
                    "event": "domain_command_event",
                    "comando_id": record["comando_id"],
                    "request_id": record["request_id"],
                    "domain": record["dominio"],
                    "action": record["acao"],
                    "entity": record["entidade"],
                    "entity_id": record["entidade_id"],
                    "result": record["resultado"],
                    "code": record["codigo_resultado"],
                    "channel": record["canal"],
                    "user_id": record["ator_usuario_id"],
                    "user_profile": record["ator_perfil"],
                },
                ensure_ascii=False,
            )
        )
    except Exception:
        pass

    if persist:
        _persist_command_event(record)
    return record


def record_authorization_denied(
    *,
    domain: str,
    action: str,
    code: str,
    message: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return emit_command_event(
        result="negado_autorizacao",
        domain=domain,
        action=action,
        code=code,
        message=message,
        context=context,
    )


def record_state_blocked(
    *,
    code: str,
    message: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return emit_command_event(
        result="bloqueado_estado",
        code=code,
        message=message,
        context=context,
    )


def record_rule_rejected(
    *,
    code: str,
    message: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return emit_command_event(
        result="recusado_regra",
        code=code,
        message=message,
        context=context,
    )


def record_technical_failure(
    *,
    code: str,
    message: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    current = _current_command_context()
    if current:
        if current.get("technical_failure_emitted"):
            return {}
        current["technical_failure_emitted"] = True
        _set_command_context(current)
    return emit_command_event(
        result="falha_tecnica",
        code=code,
        message=message,
        context=context,
    )


def record_exception_attempt(
    *,
    code: str,
    message: str,
    justificativa: str | None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return emit_command_event(
        result="tentativa_excecao",
        code=code,
        message=message,
        justificativa=justificativa,
        context=context,
    )


def record_business_success(
    *,
    entidade: str,
    entidade_id: int | None,
    acao: str,
    payload_anterior: Any = None,
    payload_novo: Any = None,
    observacao: str | None = None,
) -> dict[str, Any]:
    attach_command_entity(entidade=entidade, entidade_id=entidade_id)
    current = _current_command_context()
    if current:
        current["success_emitted"] = True
        _set_command_context(current)
    return emit_command_event(
        result="sucesso",
        action=acao or None,
        entidade=entidade,
        entidade_id=entidade_id,
        payload_anterior=payload_anterior,
        payload_novo=payload_novo,
        context={"observacao": _truncate_text(str(observacao or "").strip(), limit=300) or None},
    )


def finalize_command_success_if_needed(
    *,
    response_status: int | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    current = _current_command_context()
    if not current:
        return {}
    status = int(response_status or 200)
    if status >= 400:
        return {}
    if current.get("success_emitted"):
        return {}
    current["success_emitted"] = True
    _set_command_context(current)
    return emit_command_event(
        result="sucesso",
        context=context,
    )
