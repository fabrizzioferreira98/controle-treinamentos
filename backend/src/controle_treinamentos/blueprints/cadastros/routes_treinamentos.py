from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta

from flask import Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ...application.treinamentos import (
    TreinamentoAttachmentNotFoundError,
    TreinamentoConflictError,
    TreinamentoNotFoundError,
    delete_treinamento,
    delete_treinamento_attachment,
    get_treinamento_attachment,
    save_treinamento,
    upload_treinamento_attachment,
)
from ...application.tripulantes import TripulanteValidationError
from ...auth import action_required, permission_required
from ...core.frontend_routes import frontend_compat_enabled, redirect_to_frontend
from ...core.http_utils import (
    resolve_pagination_state,
    safe_pdf_filename,
)
from ...db import get_db
from ...reports import build_habilitacoes_consolidado_pdf
from ...repositories.dashboard_cache import (
    build_habilitacoes_consolidadas_context,
    fetch_cached_rows,
    get_panel_cache,
    set_panel_cache,
)
from ...repositories.queries import fetch_training_page
from ...repositories.treinamentos import fetch_treinamento_detail
from ...service_layers.form_builders import build_treinamento_form_state
from ...service_layers.form_options import get_training_form_options
from ...services import business_today
from . import cadastros_bp


def _render_training_form_legacy(treinamento=None, *, options: dict):
    training_data = dict(treinamento) if treinamento else None
    if training_data is not None:
        training_data.setdefault("due_date_mode", "manual" if training_data.get("data_vencimento") else "auto")
    attachments = options.get("attachments", [])
    return render_template(
        "treinamentos_form.html",
        treinamento=training_data,
        attachments=attachments,
        attachment_max_mb=8,
        tripulantes=options.get("tripulantes", []),
        equipamentos=options.get("equipamentos", []),
        tipos=options.get("tipos", []),
    )


def _legacy_file_payload() -> dict:
    file_storage = request.files.get("arquivo_pdf")
    if file_storage is not None:
        return {
            "filename": getattr(file_storage, "filename", "") or "",
            "arquivo_bytes": file_storage.read(),
        }
    return {}


@cadastros_bp.route("/treinamentos")
@login_required
def treinamentos_list():
    if frontend_compat_enabled():
        return redirect_to_frontend(
            "#/treinamentos",
            query={
                "tripulante": request.args.get("tripulante", "").strip(),
                "equipamento": request.args.get("equipamento", "").strip(),
                "tipo": request.args.get("tipo", "").strip(),
                "status": request.args.get("status", "").strip(),
                "periodo": request.args.get("periodo", "").strip(),
            },
        )
    db = get_db()
    tripulante = request.args.get("tripulante", "").strip()
    equipamento = request.args.get("equipamento", "").strip()
    tipo = request.args.get("tipo", "").strip()
    status = request.args.get("status", "").strip()
    periodo = request.args.get("periodo", "").strip()

    clauses = []
    params = []
    if tripulante:
        if not tripulante.isdigit():
            flash("Filtro de tripulante inválido.", "error")
            tripulante = ""
        else:
            clauses.append("c.id = %s")
            params.append(int(tripulante))
    if equipamento:
        if not equipamento.isdigit():
            flash("Filtro de equipamento inválido.", "error")
            equipamento = ""
        else:
            clauses.append("e.id = %s")
            params.append(int(equipamento))
    if tipo:
        if not tipo.isdigit():
            flash("Filtro de tipo inválido.", "error")
            tipo = ""
        else:
            clauses.append("tt.id = %s")
            params.append(int(tipo))
    today = business_today()
    if periodo == "7":
        clauses.append("t.data_vencimento IS NOT NULL AND t.data_vencimento BETWEEN %s AND %s")
        params.extend([today, today + timedelta(days=7)])
    elif periodo == "30":
        clauses.append("t.data_vencimento IS NOT NULL AND t.data_vencimento BETWEEN %s AND %s")
        params.extend([today, today + timedelta(days=30)])
    elif periodo == "60":
        clauses.append("t.data_vencimento IS NOT NULL AND t.data_vencimento BETWEEN %s AND %s")
        params.extend([today, today + timedelta(days=60)])
    elif periodo == "90":
        clauses.append("t.data_vencimento IS NOT NULL AND t.data_vencimento BETWEEN %s AND %s")
        params.extend([today, today + timedelta(days=90)])
    elif periodo == "expired":
        clauses.append("t.data_vencimento IS NOT NULL AND t.data_vencimento < %s")
        params.append(today)
    if status in {"vencido", "a vencer", "regular", "sem informação"}:
        if status == "sem informação":
            clauses.append("t.data_vencimento IS NULL")
        elif status == "vencido":
            clauses.append("t.data_vencimento < %s")
            params.append(today)
        elif status == "a vencer":
            clauses.append("t.data_vencimento >= %s AND t.data_vencimento <= %s")
            params.extend([today, today + timedelta(days=30)])
        elif status == "regular":
            clauses.append("t.data_vencimento > %s")
            params.append(today + timedelta(days=30))

    where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    resumo_row = db.execute(
        f"""
        SELECT
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE t.data_vencimento IS NULL) AS sem_informacao,
            COUNT(*) FILTER (WHERE t.data_vencimento < %s) AS vencido,
            COUNT(*) FILTER (
                WHERE t.data_vencimento >= %s
                  AND t.data_vencimento <= %s
            ) AS a_vencer,
            COUNT(*) FILTER (WHERE t.data_vencimento > %s) AS regular
        FROM treinamentos t
        JOIN tripulantes c ON c.id = t.tripulante_id
        LEFT JOIN equipamentos e ON e.id = t.equipamento_id
        JOIN tipos_treinamento tt ON tt.id = t.tipo_treinamento_id
        {where_clause}
        """,
        (today, today, today + timedelta(days=30), today + timedelta(days=30), *tuple(params)),
    ).fetchone()

    total = resumo_row["total"]
    paging = resolve_pagination_state(
        total,
        endpoint="cadastros.treinamentos_list",
        tripulante=tripulante,
        equipamento=equipamento,
        tipo=tipo,
        status=status,
        periodo=periodo,
    )
    db = get_db()
    treinamentos = fetch_training_page(db,
        where_clause,
        tuple(params),
        limit=paging["per_page"],
        offset=paging["offset"],
    )

    resumo = {
        "total": resumo_row["total"],
        "vencido": resumo_row["vencido"],
        "a vencer": resumo_row["a_vencer"],
        "regular": resumo_row["regular"],
        "sem informação": resumo_row["sem_informacao"],
    }
    return render_template(
        "treinamentos_list.html",
        treinamentos=treinamentos,
        resumo=resumo,
        filtros={
            "tripulante": tripulante,
            "equipamento": equipamento,
            "tipo": tipo,
            "status": status,
            "periodo": periodo,
        },
        tripulantes=fetch_cached_rows(
            db,
            cache_key="options:tripulantes:id_nome",
            query="SELECT id, nome FROM tripulantes ORDER BY nome",
        ),
        equipamentos=fetch_cached_rows(
            db,
            cache_key="options:equipamentos:id_nome",
            query="SELECT id, nome FROM equipamentos ORDER BY nome",
        ),
        tipos=fetch_cached_rows(
            db,
            cache_key="options:tipos_treinamento:id_nome",
            query="SELECT id, nome FROM tipos_treinamento ORDER BY nome",
        ),
        pagination=paging["pagination"],
    )


@cadastros_bp.route("/treinamentos/consolidado")
@login_required
def treinamentos_consolidado():
    if frontend_compat_enabled():
        return redirect_to_frontend(
            "#/relatorios/habilitacoes",
            query={
                "nome": request.args.get("nome", "").strip(),
                "base": request.args.get("base", "").strip(),
                "status": request.args.get("status", "").strip(),
                "tipo": request.args.get("tipo", "").strip(),
                "ordenacao": request.args.get("ordenacao", "").strip(),
            },
        )
    db = get_db()
    nome = request.args.get("nome", "").strip()
    base = request.args.get("base", "").strip()
    status = request.args.get("status", "").strip()
    tipo = request.args.get("tipo", "").strip()
    ordenacao = request.args.get("ordenacao", "").strip()

    cache_key = (
        f"habilitacoes:consolidado:{nome.lower()}:{base.lower()}:"
        f"{status.lower()}:{tipo.lower()}:{ordenacao.lower()}"
    )
    context = get_panel_cache(cache_key)
    if context is None:
        context = build_habilitacoes_consolidadas_context(
            db,
            nome=nome,
            base=base,
            status=status,
            tipo=tipo,
            ordenacao=ordenacao,
        )
        set_panel_cache(cache_key, context)
    context["emitted_at"] = datetime.now().strftime("%d/%m/%Y %H:%M")
    return render_template("treinamentos_consolidado.html", **context)


@cadastros_bp.route("/treinamentos/consolidado/relatorio")
@login_required
def treinamentos_consolidado_relatorio():
    db = get_db()
    nome = request.args.get("nome", "").strip()
    base = request.args.get("base", "").strip()
    status = request.args.get("status", "").strip()
    tipo = request.args.get("tipo", "").strip()
    ordenacao = request.args.get("ordenacao", "").strip()

    cache_key = (
        f"habilitacoes:consolidado:{nome.lower()}:{base.lower()}:"
        f"{status.lower()}:{tipo.lower()}:{ordenacao.lower()}"
    )
    context = get_panel_cache(cache_key)
    if context is None:
        context = build_habilitacoes_consolidadas_context(
            db,
            nome=nome,
            base=base,
            status=status,
            tipo=tipo,
            ordenacao=ordenacao,
        )
        set_panel_cache(cache_key, context)
    context["emitted_at"] = datetime.now().strftime("%d/%m/%Y %H:%M")
    context["filtros_aplicados"] = {
        "nome": nome or "-",
        "base": base or "-",
        "status": status or "-",
        "tipo": tipo or "-",
        "ordenacao": ordenacao or "criticidade",
    }
    return render_template("treinamentos_consolidado_relatorio.html", **context)


@cadastros_bp.route("/treinamentos/consolidado/export.pdf")
@login_required
def treinamentos_consolidado_export_pdf():
    db = get_db()
    nome = request.args.get("nome", "").strip()
    base = request.args.get("base", "").strip()
    status = request.args.get("status", "").strip()
    tipo = request.args.get("tipo", "").strip()
    ordenacao = request.args.get("ordenacao", "").strip()

    context = build_habilitacoes_consolidadas_context(
        db,
        nome=nome,
        base=base,
        status=status,
        tipo=tipo,
        ordenacao=ordenacao,
    )
    emitted_at = datetime.now().strftime("%d/%m/%Y %H:%M")
    pdf_bytes = build_habilitacoes_consolidado_pdf(
        summary=context["summary"],
        tripulantes_grouped=context["tripulantes_grouped"],
        filtros_aplicados={
            "nome": nome or "-",
            "base": base or "-",
            "status": status or "-",
            "tipo": tipo or "-",
        },
        emitted_at=emitted_at,
    )
    filename = safe_pdf_filename(
        f"consolidado_habilitacoes_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf",
        fallback="consolidado_habilitacoes.pdf",
    )
    response = Response(pdf_bytes, mimetype="application/pdf")
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    response.headers["Cache-Control"] = "no-store"
    return response


@cadastros_bp.route("/treinamentos/consolidado/export.csv")
@login_required
def treinamentos_consolidado_export_csv():
    db = get_db()
    nome = request.args.get("nome", "").strip()
    base = request.args.get("base", "").strip()
    status = request.args.get("status", "").strip()
    tipo = request.args.get("tipo", "").strip()
    ordenacao = request.args.get("ordenacao", "").strip()

    context = build_habilitacoes_consolidadas_context(
        db,
        nome=nome,
        base=base,
        status=status,
        tipo=tipo,
        ordenacao=ordenacao,
    )

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        [
            "Tripulante",
            "Base",
            "Funcao/Cargo",
            "Habilitacao",
            "Data de vencimento",
            "Dias restantes",
            "Status",
        ]
    )

    for group in context["tripulantes_grouped"]:
        for item in group["habilitacoes"]:
            if item.get("is_placeholder"):
                continue
            writer.writerow(
                [
                    group["tripulante_nome"],
                    group.get("base") or "-",
                    group.get("funcao_cargo") or "-",
                    item.get("habilitacao_nome") or "-",
                    item.get("data_vencimento") or "Sem vencimento informado",
                    item.get("days_remaining_label") or "Sem vencimento informado",
                    item.get("status_label") or "-",
                ]
            )

    filename = f"consolidado_habilitacoes_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    csv_content = output.getvalue()
    response = Response(f"\ufeff{csv_content}", content_type="text/csv; charset=utf-8")
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return response


@cadastros_bp.route("/treinamentos/novo", methods=["GET", "POST"])
@login_required
@permission_required("treinamentos:create")
@action_required(
    domain="m2_treinamento_habilitacao",
    action="manual_operate",
    permission_keys=("treinamentos_legacy:write",),
    legacy_flow=True,
)
def treinamentos_new():
    if request.method == "GET" and frontend_compat_enabled():
        return redirect_to_frontend("#/treinamentos/new")
    if request.method == "POST":
        treinamento_state = build_treinamento_form_state(request.form)
        try:
            result = save_treinamento(dict(request.form))
            training = result.get("treinamento") or {}
            treinamento_state["data_vencimento"] = training.get("data_vencimento")
            treinamento_state["due_date_mode"] = "manual" if training.get("data_vencimento") else "auto"
            flash("Treinamento cadastrado com sucesso.", "success")
        except TreinamentoConflictError as exc:
            flash(str(exc), "error")
            db = get_db()
            opts = get_training_form_options(
                db,
                selected_equipment_id=treinamento_state.get("equipamento_id"),
                selected_tipo_id=treinamento_state.get("tipo_treinamento_id"),
            )
            return _render_training_form_legacy(treinamento=treinamento_state, options=opts), exc.status
        except TripulanteValidationError as exc:
            flash(str(exc), "error")
            db = get_db()
            opts = get_training_form_options(
                db,
                selected_equipment_id=treinamento_state.get("equipamento_id"),
                selected_tipo_id=treinamento_state.get("tipo_treinamento_id"),
            )
            return _render_training_form_legacy(treinamento=treinamento_state, options=opts), getattr(exc, "status", 400)
        return redirect(url_for("cadastros.treinamentos_list"))

    db = get_db()
    opts = get_training_form_options(db)
    return _render_training_form_legacy(treinamento=None, options=opts)


@cadastros_bp.route("/treinamentos/<int:treinamento_id>/editar", methods=["GET", "POST"])
@login_required
@permission_required("treinamentos:edit")
@action_required(
    domain="m2_treinamento_habilitacao",
    action="manual_operate",
    permission_keys=("treinamentos_legacy:write",),
    legacy_flow=True,
)
def treinamentos_edit(treinamento_id):
    if request.method == "GET" and frontend_compat_enabled():
        return redirect_to_frontend(f"#/treinamentos/{treinamento_id}")
    db = get_db()
    treinamento = fetch_treinamento_detail(db, treinamento_id=treinamento_id)
    if not treinamento:
        abort(404)
    if request.method == "POST":
        treinamento_state = build_treinamento_form_state(request.form)
        try:
            result = save_treinamento(dict(request.form), treinamento_id=treinamento_id)
            training = result.get("treinamento") or {}
            treinamento_state["data_vencimento"] = training.get("data_vencimento")
            treinamento_state["due_date_mode"] = "manual" if training.get("data_vencimento") else "auto"
            flash("Treinamento atualizado com sucesso.", "success")
        except TreinamentoNotFoundError:
            abort(404)
        except TreinamentoConflictError as exc:
            flash(str(exc), "error")
            db = get_db()
            opts = get_training_form_options(
                db,
                treinamento_id=treinamento_id,
                selected_equipment_id=treinamento_state.get("equipamento_id"),
                selected_tipo_id=treinamento_state.get("tipo_treinamento_id"),
            )
            return _render_training_form_legacy(treinamento=treinamento_state, options=opts), exc.status
        except TripulanteValidationError as exc:
            flash(str(exc), "error")
            db = get_db()
            opts = get_training_form_options(
                db,
                treinamento_id=treinamento_id,
                selected_equipment_id=treinamento_state.get("equipamento_id"),
                selected_tipo_id=treinamento_state.get("tipo_treinamento_id"),
            )
            return _render_training_form_legacy(treinamento=treinamento_state, options=opts), getattr(exc, "status", 400)
        return redirect(url_for("cadastros.treinamentos_list"))

    db = get_db()
    opts = get_training_form_options(db, treinamento_id=treinamento_id, selected_equipment_id=treinamento.get("equipamento_id"), selected_tipo_id=treinamento.get("tipo_treinamento_id"))
    return _render_training_form_legacy(treinamento=treinamento, options=opts)


@cadastros_bp.route("/treinamentos/<int:treinamento_id>/excluir", methods=["POST"])
@permission_required("treinamentos:delete")
@action_required(
    domain="m2_treinamento_habilitacao",
    action="manual_operate",
    permission_keys=("treinamentos_legacy:write",),
    legacy_flow=True,
)
def treinamentos_delete(treinamento_id):
    try:
        delete_treinamento(treinamento_id=treinamento_id)
        flash("Treinamento excluído com sucesso.", "success")
    except TreinamentoNotFoundError:
        abort(404)
    except TreinamentoConflictError as exc:
        flash(str(exc), "error")
    return redirect(url_for("cadastros.treinamentos_list"))


@cadastros_bp.route("/treinamentos/<int:treinamento_id>/anexos/upload", methods=["POST"])
@permission_required("treinamentos_anexos:create")
@action_required(
    domain="m2_treinamento_habilitacao",
    action="manual_operate",
    permission_keys=("treinamentos_legacy:write",),
    legacy_flow=True,
)
def treinamentos_anexo_upload(treinamento_id):
    try:
        upload_treinamento_attachment(
            _legacy_file_payload(),
            treinamento_id=treinamento_id,
            enviado_por=int(current_user.id),
        )
        flash("PDF anexado com sucesso.", "success")
    except TreinamentoNotFoundError:
        abort(404)
    except TreinamentoConflictError as exc:
        flash(str(exc), "error")
    except TripulanteValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("cadastros.treinamentos_edit", treinamento_id=treinamento_id))


@cadastros_bp.route("/treinamentos/<int:treinamento_id>/anexos/<int:anexo_id>")
@permission_required("treinamentos_anexos:view")
def treinamentos_anexo_get(treinamento_id, anexo_id):
    try:
        row = get_treinamento_attachment(treinamento_id=treinamento_id, anexo_id=anexo_id)
    except TreinamentoAttachmentNotFoundError:
        abort(404)

    safe_name = safe_pdf_filename(row["nome_original"], fallback=f"treinamento_{treinamento_id}_anexo.pdf")
    disposition = "attachment" if request.args.get("download", "").strip() == "1" else "inline"
    response = Response(row["payload_bytes"], mimetype=row["mime_type"] or "application/pdf")
    response.headers["Content-Disposition"] = f"{disposition}; filename={safe_name}"
    response.headers["Cache-Control"] = "private, no-store"
    return response


@cadastros_bp.route("/treinamentos/<int:treinamento_id>/anexos/<int:anexo_id>/excluir", methods=["POST"])
@permission_required("treinamentos_anexos:delete")
@action_required(
    domain="m2_treinamento_habilitacao",
    action="manual_operate",
    permission_keys=("treinamentos_legacy:write",),
    legacy_flow=True,
)
def treinamentos_anexo_delete(treinamento_id, anexo_id):
    try:
        delete_treinamento_attachment(treinamento_id=treinamento_id, anexo_id=anexo_id)
        flash("Anexo removido com sucesso.", "success")
    except TreinamentoNotFoundError:
        abort(404)
    except TreinamentoAttachmentNotFoundError:
        abort(404)
    except TreinamentoConflictError as exc:
        flash(str(exc), "error")
    return redirect(url_for("cadastros.treinamentos_edit", treinamento_id=treinamento_id))
