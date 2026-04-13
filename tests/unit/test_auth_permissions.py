import pytest

import backend.src.controle_treinamentos.auth as auth_module
from backend.src.controle_treinamentos import create_app
from backend.src.controle_treinamentos.auth import (
    ENDPOINT_PERMISSION_MAP,
    AuthorizationRequirement,
    evaluate_authorization_requirement,
    granted_canonical_actions_for_user,
    is_endpoint_permitted,
    normalize_permissions,
    resolve_landing_endpoint_for_user,
    resolve_landing_url_for_user,
)


class StubUser:
    def __init__(self, *, authenticated: bool, allowed=None, perfil: str = "operador"):
        self.is_authenticated = authenticated
        self._allowed = allowed or set()
        self.perfil = perfil

    def has_permission(self, key: str) -> bool:
        return key in self._allowed


class StubAnonymous:
    is_authenticated = False


class _PermissionSnapshotUser:
    def __init__(self, granted_permissions):
        self.granted_permissions = set(granted_permissions)


def test_normalize_permissions_applies_dependencies():
    selected = normalize_permissions(["usuarios:manage"], perfil="operador")
    assert "usuarios:manage" in selected
    assert "usuarios:view" in selected


def test_normalize_permissions_tripulante_file_dependencies():
    selected = normalize_permissions(["tripulantes_file:replace"], perfil="operador")
    assert "tripulantes_file:replace" in selected
    assert "tripulantes_file:create" in selected
    assert "tripulantes_file:view" in selected
    assert "tripulantes:edit" in selected


def test_normalize_permissions_new_domain_dependencies():
    selected = normalize_permissions(
        [
            "bases:manage",
            "produtividade_conferencia:unmark",
            "competencias:close",
            "treinamentos_legacy:write",
        ],
        perfil="operador",
    )
    assert "bases:view" in selected
    assert "produtividade_conferencia:mark" in selected
    assert "relatorio_produtividade:view" in selected
    assert "competencias:view" in selected
    assert "treinamentos:create" in selected


def test_normalize_permissions_defaults_for_operator_when_empty():
    selected = normalize_permissions([], perfil="operador")
    assert "dashboard:view" in selected
    assert "tripulantes:view" in selected


def test_normalize_permissions_backups_requires_tech_ops():
    selected = normalize_permissions(["backups:run"], perfil="operador")
    assert "backups:view" in selected
    assert "tech_ops:manage" in selected


def test_granted_canonical_actions_maps_permissions():
    user = _PermissionSnapshotUser(
        {
            "tripulantes:view",
            "tripulantes:create",
            "produtividade_conferencia:unmark",
            "competencias:close",
            "auditoria:view",
            "tech_ops:manage",
        }
    )
    actions = granted_canonical_actions_for_user(user)
    assert "view" in actions
    assert "create" in actions
    assert "review_unmark" in actions
    assert "exception_execute" in actions
    assert "competencia_close" in actions
    assert "audit_read" in actions
    assert "tech_ops_manage" in actions


@pytest.mark.parametrize("raw_value", ["null", "1", "true"])
def test_normalize_permissions_handles_non_iterable_json_values(raw_value):
    selected = normalize_permissions(raw_value, perfil="operador")
    assert "dashboard:view" in selected
    assert "tripulantes:view" in selected


def test_gestora_receives_all_permissions():
    selected = normalize_permissions([], perfil="gestora")
    assert "usuarios:manage" in selected
    assert "backups:run" in selected


def test_export_pdf_endpoint_is_protected():
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.treinamentos_consolidado_export_pdf") == "relatorio_habilitacoes:view"
    assert ENDPOINT_PERMISSION_MAP.get("relatorios.produtividade_consolidado_export_pdf") == "relatorio_produtividade:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.produtividade_tripulante_export_pdf") == "relatorio_produtividade:view"
    assert ENDPOINT_PERMISSION_MAP.get("relatorios.produtividade_conferencia_set") == (
        "produtividade_conferencia:mark",
        "produtividade_conferencia:unmark",
    )
    assert ENDPOINT_PERMISSION_MAP.get("bases.adicionar_piloto") == "bases:manage"
    assert ENDPOINT_PERMISSION_MAP.get("bases.alterar_status") == "bases:manage"
    assert ENDPOINT_PERMISSION_MAP.get("bases.mover_piloto") == "bases:manage"
    assert ENDPOINT_PERMISSION_MAP.get("admin.monitoramento_sistema") == "monitoramento:view"
    assert ENDPOINT_PERMISSION_MAP.get("admin.manual_usuario_pdf") == "monitoramento:view"
    assert ENDPOINT_PERMISSION_MAP.get("admin.backups_run") == ("backups:run", "tech_ops:manage")
    assert ENDPOINT_PERMISSION_MAP.get("admin.jobs_requeue") == "tech_ops:manage"
    assert ENDPOINT_PERMISSION_MAP.get("admin.jobs_status") == "tech_ops:manage"
    assert ENDPOINT_PERMISSION_MAP.get("bases.pilot_photo") == "bases:view"


def test_dashboard_api_endpoints_are_protected():
    assert ENDPOINT_PERMISSION_MAP.get("dashboard.api_dashboard_summary") == "dashboard:view"
    assert ENDPOINT_PERMISSION_MAP.get("dashboard.api_dashboard_calendar") == "dashboard:view"
    assert ENDPOINT_PERMISSION_MAP.get("dashboard.api_dashboard_critical_trainings") == "dashboard:view"
    assert ENDPOINT_PERMISSION_MAP.get("dashboard.api_tv_vencimentos") == "tv_vencimentos:view"
    assert ENDPOINT_PERMISSION_MAP.get("dashboard.api_tv_produtividade") == "tv_produtividade:view"


def test_relatorios_api_endpoints_are_protected():
    assert ENDPOINT_PERMISSION_MAP.get("relatorios.api_relatorios_habilitacoes") == "relatorio_habilitacoes:view"
    assert ENDPOINT_PERMISSION_MAP.get("relatorios.api_relatorios_produtividade") == "relatorio_produtividade:view"
    assert ENDPOINT_PERMISSION_MAP.get("relatorios.api_relatorios_produtividade_conferencias") == (
        "produtividade_conferencia:mark",
        "produtividade_conferencia:unmark",
    )
    assert ENDPOINT_PERMISSION_MAP.get("relatorios.api_relatorios_produtividade_competencia_get") == (
        "competencias:view",
        "relatorio_produtividade:view",
    )
    assert ENDPOINT_PERMISSION_MAP.get("relatorios.api_relatorios_produtividade_competencia_transition") == (
        "competencias:review",
        "competencias:close",
        "competencias:reopen",
    )


def test_tripulante_file_endpoints_are_protected():
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.tripulante_file_tab") == "tripulantes_file:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.tripulante_file_upload") == "tripulantes_file:create"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.tripulante_file_get") == "tripulantes_file:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.tripulante_file_get_by_source") == "tripulantes_file:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.tripulante_file_delete") == "tripulantes_file:delete"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.tripulante_file_replace") == "tripulantes_file:replace"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_files_list") == "tripulantes_file:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_files_upload") == "tripulantes_file:create"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_file_get") == "tripulantes_file:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_file_delete") == "tripulantes_file:delete"


def test_tripulante_photo_api_endpoints_are_protected():
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_photo_get") == ("tripulantes:view", "relatorio_individual:view")
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_photo_post") == "tripulantes:edit"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_photo_delete") == "tripulantes:edit"


def test_treinamentos_api_endpoints_are_protected():
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_treinamentos_list") == "treinamentos:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_treinamentos_options") == "treinamentos:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_treinamento_get") == "treinamentos:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_treinamento_create") == "treinamentos:create"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_treinamento_update") == "treinamentos:edit"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_treinamento_delete") == "treinamentos:delete"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_treinamento_attachments_list") == "treinamentos_anexos:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_treinamento_attachments_upload") == "treinamentos_anexos:create"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_treinamento_attachment_get") == "treinamentos_anexos:view"


def test_tripulante_lifecycle_endpoints_are_protected():
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_inactivate") == "tripulantes:delete"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_reactivate") == "tripulantes:edit"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_tripulante_delete_hard") == "tripulantes:delete"


def test_training_program_api_endpoints_are_protected():
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_training_master_options") == "tipos_treinamento:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_training_master_type_create") == "tipos_treinamento:create"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_training_master_segment_update") == "tipos_treinamento:edit"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_training_master_hour_delete") == "tipos_treinamento:delete"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_training_program_tripulantes_options") == "treinamentos:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_training_program_template") == "treinamentos:view"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_training_program_batch_create") == "treinamentos:create"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_training_program_record_update") == "treinamentos:edit"
    assert ENDPOINT_PERMISSION_MAP.get("cadastros.api_training_program_record_delete") == "treinamentos:delete"


def test_is_endpoint_permitted_returns_true_for_unmapped_endpoint():
    user = StubUser(authenticated=True, allowed=set())
    assert is_endpoint_permitted(user, "healthcheck") is True


def test_is_endpoint_permitted_blocks_unmapped_namespaced_endpoint():
    user = StubUser(authenticated=True, allowed={"dashboard:view"})
    assert is_endpoint_permitted(user, "admin.endpoint_novo_sem_mapeamento") is False


def test_is_endpoint_permitted_blocks_unauthenticated_user_for_mapped_endpoint():
    user = StubUser(authenticated=False, allowed=set())
    assert is_endpoint_permitted(user, "cadastros.tripulantes_list") is False


def test_is_endpoint_permitted_blocks_user_without_permission():
    user = StubUser(authenticated=True, allowed={"dashboard:view"})
    assert is_endpoint_permitted(user, "cadastros.tripulantes_list") is False


def test_is_endpoint_permitted_allows_user_with_permission():
    user = StubUser(authenticated=True, allowed={"tripulantes:view"})
    assert is_endpoint_permitted(user, "cadastros.tripulantes_list") is True


def test_is_endpoint_permitted_allows_user_with_relatorio_individual_permission():
    user = StubUser(authenticated=True, allowed={"relatorio_individual:view"})
    assert is_endpoint_permitted(user, "cadastros.tripulantes_list") is True
    assert is_endpoint_permitted(user, "cadastros.api_tripulantes_list") is True
    assert is_endpoint_permitted(user, "cadastros.api_tripulantes_options") is True


def test_resolve_landing_endpoint_prefers_dashboard_when_available():
    user = StubUser(authenticated=True, allowed={"dashboard:view", "tripulantes:view"})
    assert resolve_landing_endpoint_for_user(user) == "dashboard.dashboard"


def test_resolve_landing_endpoint_falls_back_to_first_allowed_candidate():
    user = StubUser(authenticated=True, allowed={"tripulantes:view"})
    assert resolve_landing_endpoint_for_user(user) == "cadastros.tripulantes_list"


def test_resolve_landing_endpoint_defaults_for_anonymous():
    assert resolve_landing_endpoint_for_user(StubAnonymous()) == "dashboard.dashboard"


def test_resolve_landing_url_uses_endpoint_resolution():
    app = create_app()
    user = StubUser(authenticated=True, allowed={"tripulantes:view"})
    with app.test_request_context("/"):
        assert resolve_landing_url_for_user(user) == "/tripulantes"


def test_evaluate_authorization_requirement_applies_role_matrix_when_enabled():
    app = create_app()
    app.config["AUTHZ_ENFORCE_ROLE_MATRIX"] = True
    user = StubUser(
        authenticated=True,
        allowed={"competencias:close"},
        perfil="operador",
    )
    requirement = AuthorizationRequirement(
        domain="m4_produtividade_competencia",
        action="competencia_close",
        permission_keys=("competencias:close",),
    )
    with app.test_request_context("/api/v1/relatorios/produtividade/competencias/2026-04/transicoes", method="POST"):
        decision = evaluate_authorization_requirement(user, requirement)
    assert decision.allowed is False
    assert decision.code == "authz_role_matrix_forbidden"


def test_evaluate_authorization_requirement_allows_role_matrix_when_disabled():
    app = create_app()
    app.config["AUTHZ_ENFORCE_ROLE_MATRIX"] = False
    user = StubUser(
        authenticated=True,
        allowed={"competencias:close"},
        perfil="operador",
    )
    requirement = AuthorizationRequirement(
        domain="m4_produtividade_competencia",
        action="competencia_close",
        permission_keys=("competencias:close",),
    )
    with app.test_request_context("/api/v1/relatorios/produtividade/competencias/2026-04/transicoes", method="POST"):
        decision = evaluate_authorization_requirement(user, requirement)
    assert decision.allowed is True


def test_legacy_flow_policy_read_only_blocks_mutation(monkeypatch):
    app = create_app()
    monkeypatch.setenv("LEGACY_FLOW_WRITE_MODE", "read_only")
    requirement = AuthorizationRequirement(
        domain="m2_treinamento_habilitacao",
        action="create",
        permission_keys=("treinamentos_legacy:write",),
        legacy_flow=True,
    )

    with app.test_request_context("/api/v1/cadastros/treinamentos", method="POST"):
        allowed, status, code, _message = auth_module._evaluate_legacy_flow_policy(requirement)

    assert allowed is False
    assert status == 409
    assert code == "legacy_flow_read_only"


def test_legacy_flow_policy_read_only_keeps_read_surface(monkeypatch):
    app = create_app()
    monkeypatch.setenv("LEGACY_FLOW_WRITE_MODE", "read_only")
    requirement = AuthorizationRequirement(
        domain="m2_treinamento_habilitacao",
        action="view",
        permission_keys=("treinamentos:view",),
        legacy_flow=True,
    )

    with app.test_request_context("/treinamentos", method="GET"):
        allowed, status, code, _message = auth_module._evaluate_legacy_flow_policy(requirement)

    assert allowed is True
    assert status == 200
    assert code == "legacy_flow_allowed"


def test_legacy_flow_policy_disabled_blocks_even_get(monkeypatch):
    app = create_app()
    monkeypatch.setenv("LEGACY_FLOW_WRITE_MODE", "disabled")
    requirement = AuthorizationRequirement(
        domain="m2_treinamento_habilitacao",
        action="view",
        permission_keys=("treinamentos:view",),
        legacy_flow=True,
    )

    with app.test_request_context("/treinamentos", method="GET"):
        allowed, status, code, _message = auth_module._evaluate_legacy_flow_policy(requirement)

    assert allowed is False
    assert status == 410
    assert code == "legacy_flow_disabled"
