from __future__ import annotations

import base64
import binascii
import re
from flask import Response, abort, flash, redirect, render_template, request, url_for
from flask_login import login_required

from ...application.tripulantes import (
    TripulanteConflictError,
    TripulanteNotFoundError,
    TripulanteValidationError,
    create_tripulante_command,
    edit_tripulante_command,
)
from ...auth import action_required, permission_required
from ...constants import TRIPULANTE_CATEGORIA_OPTIONS, TRIPULANTE_FUNCAO_OPTIONS, TRIPULANTE_STATUS_OPTIONS
from ...core.frontend_routes import frontend_compat_enabled, redirect_to_frontend
from ...core.http_utils import (
    resolve_pagination_state,
    sanitize_photo_base64,
)
from ...core.utils import format_competencia_label
from ...db import fetch_unique_bases, get_db
from ...infra.media_storage import read_media_bytes
from ...repositories.queries import (
    fetch_base_options,
    fetch_upcoming_training_items_by_tripulante,
)
from ...service_layers.domain_validation import (
    tripulante_status_filter_values,
)
from ...service_layers.form_builders import (
    build_tripulante_form_state,
)
from ...services import whatsapp_tripulante_link
from . import cadastros_bp

_PHOTO_DATA_URI_RE = re.compile(r"^data:image/(png|jpe?g|webp);base64,", re.IGNORECASE)


def _decode_photo_data_uri(raw_value: str):
    foto_base64 = (raw_value or "").strip()
    match = _PHOTO_DATA_URI_RE.match(foto_base64)
    if not match:
        return None
    image_format = match.group(1).lower()
    mime_type = "image/jpeg" if image_format in {"jpg", "jpeg"} else f"image/{image_format}"
    try:
        raw = base64.b64decode(foto_base64.split(",", 1)[1], validate=True)
    except (ValueError, binascii.Error):
        return None
    return raw, mime_type


def _build_tripulante_photo_response(row):
    payload_bytes = read_media_bytes(
        row.get("foto_storage_ref"),
        fallback_bytes=None,
    )
    if payload_bytes:
        mime_type = (row.get("foto_mime_type") or "").strip() or "image/jpeg"
        response = Response(payload_bytes, mimetype=mime_type)
        response.headers["Cache-Control"] = "private, max-age=300"
        return response

    if not row.get("foto_base64"):
        return None
    decoded = _decode_photo_data_uri(row["foto_base64"])
    if not decoded:
        return None
    raw, mime_type = decoded
    response = Response(raw, mimetype=mime_type)
    response.headers["Cache-Control"] = "private, max-age=300"
    return response


def _merge_tripulante_photo_state(row):
    if not row:
        return None
    payload = dict(row)
    payload["possui_foto"] = bool(
        str(payload.get("foto_base64") or "").strip() or str(payload.get("foto_storage_ref") or "").strip()
    )
    return payload


def _load_tripulante_for_form(db, tripulante_id: int):
    row = db.execute(
        "SELECT * FROM tripulantes WHERE id = %s",
        (tripulante_id,),
    ).fetchone()
    return _merge_tripulante_photo_state(row)


def _build_tripulante_payload_from_form(form, *, current_photo=None) -> dict:
    normalized_photo = sanitize_photo_base64(form, current_value=current_photo)
    payload = {
        "nome": (form.get("nome", "") or "").strip(),
        "cpf": (form.get("cpf", "") or "").strip(),
        "licenca_anac": (form.get("licenca_anac", "") or "").strip(),
        "email": (form.get("email", "") or "").strip(),
        "telefone": (form.get("telefone", "") or "").strip(),
        "base": (form.get("base", "") or "").strip(),
        "status": (form.get("status", "") or "").strip(),
        "funcao_operacional": (form.get("funcao_operacional", "") or "").strip(),
        "categoria_operacional": (form.get("categoria_operacional", "") or "").strip(),
        "observacoes": (form.get("observacoes", "") or "").strip(),
        "ativo": bool(form.get("ativo")),
        "sdea_ativo": bool(form.get("sdea_ativo")),
        "instrutor_ativo": bool(form.get("instrutor_ativo")),
        "checador_ativo": bool(form.get("checador_ativo")),
        "elegivel_adicional_excepcional": bool(form.get("elegivel_adicional_excepcional")),
        "remove_foto": "1" if form.get("remove_foto", "").strip() == "1" else "0",
    }
    if normalized_photo:
        payload["foto_base64"] = normalized_photo
    return payload


@cadastros_bp.route("/tripulantes")
@login_required
def tripulantes_list():
    if frontend_compat_enabled():
        return redirect_to_frontend(
            "#/tripulantes",
            query={
                "nome": request.args.get("nome", "").strip(),
                "status": request.args.get("status", "").strip(),
                "base": request.args.get("base", "").strip(),
                "funcao": request.args.get("funcao", "").strip(),
                "categoria": request.args.get("categoria", "").strip(),
                "ativo": request.args.get("ativo", "").strip(),
            },
        )
    db = get_db()
    nome = request.args.get("nome", "").strip()
    status = request.args.get("status", "").strip()
    base = request.args.get("base", "").strip()
    funcao = request.args.get("funcao", "").strip()
    categoria = request.args.get("categoria", "").strip()
    ativo = request.args.get("ativo", "").strip()

    clauses = []
    params = []
    if nome:
        clauses.append("nome LIKE %s")
        params.append(f"%{nome}%")
    if status:
        status_values = tripulante_status_filter_values(status)
        if len(status_values) == 1:
            clauses.append("status = %s")
            params.append(status_values[0])
        elif len(status_values) > 1:
            clauses.append("status = ANY(%s)")
            params.append(list(status_values))
        else:
            clauses.append("status = %s")
            params.append(status)
    if base:
        clauses.append("base = %s")
        params.append(base)
    if funcao in TRIPULANTE_FUNCAO_OPTIONS:
        clauses.append("funcao_operacional = %s")
        params.append(funcao)
    if categoria in TRIPULANTE_CATEGORIA_OPTIONS:
        clauses.append("categoria_operacional = %s")
        params.append(categoria)
    if ativo in {"1", "0"}:
        clauses.append("ativo = %s")
        params.append(int(ativo))

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total = db.execute(
        f"SELECT COUNT(*) AS total FROM tripulantes {where}",
        params,
    ).fetchone()["total"]
    paging = resolve_pagination_state(
        total,
        endpoint="cadastros.tripulantes_list",
        nome=nome,
        status=status,
        base=base,
        funcao=funcao,
        categoria=categoria,
        ativo=ativo,
    )
    tripulantes = db.execute(
        f"""
        SELECT
            id,
            nome,
            cpf,
            licenca_anac,
            email,
            telefone,
            base,
            status,
            ativo,
            funcao_operacional,
            categoria_operacional,
            sdea_ativo,
            instrutor_ativo,
            checador_ativo,
            elegivel_adicional_excepcional,
            COALESCE(
                (
                    (foto_base64 IS NOT NULL AND TRIM(foto_base64) <> '')
                    OR (foto_storage_ref IS NOT NULL AND TRIM(foto_storage_ref) <> '')
                ),
                FALSE
            ) AS possui_foto
        FROM tripulantes
        {where}
        ORDER BY nome
        LIMIT %s OFFSET %s
        """,
        (*params, paging["per_page"], paging["offset"]),
    ).fetchall()
    db = get_db()
    upcoming_by_tripulante = fetch_upcoming_training_items_by_tripulante(db, [row["id"] for row in tripulantes])
    tripulantes_view = []
    for row in tripulantes:
        item = dict(row)
        item["whatsapp_url"] = whatsapp_tripulante_link(
            row["nome"],
            row["telefone"],
            upcoming_by_tripulante.get(row["id"], []),
        )
        tripulantes_view.append(item)
    bases = fetch_unique_bases(db)
    return render_template(
        "tripulantes_list.html",
        tripulantes=tripulantes_view,
        filtros={"nome": nome, "status": status, "base": base, "funcao": funcao, "categoria": categoria, "ativo": ativo},
        bases=[row["nome"] for row in bases],
        statuses=TRIPULANTE_STATUS_OPTIONS,
        funcoes=TRIPULANTE_FUNCAO_OPTIONS,
        categorias=TRIPULANTE_CATEGORIA_OPTIONS,
        pagination=paging["pagination"],
    )


@cadastros_bp.route("/tripulantes/<int:tripulante_id>/foto")
@permission_required("tripulantes:view")
def tripulante_foto(tripulante_id):
    db = get_db()
    row = db.execute(
        "SELECT foto_base64, foto_storage_ref, foto_mime_type FROM tripulantes WHERE id = %s",
        (tripulante_id,),
    ).fetchone()
    if not row:
        abort(404)
    response = _build_tripulante_photo_response(row)
    if not response:
        abort(404)
    return response


@cadastros_bp.route("/tripulantes/novo", methods=["GET", "POST"])
@permission_required("tripulantes:create")
@action_required(
    domain="m1_pessoas_operacionais",
    action="create",
    permission_keys=("tripulantes:create",),
)
def tripulantes_new():
    if request.method == "GET" and frontend_compat_enabled():
        return redirect_to_frontend("#/tripulantes/new")
    db = get_db()
    if request.method == "POST":
        tripulante_state = build_tripulante_form_state(request.form)
        try:
            payload = _build_tripulante_payload_from_form(
                request.form,
                current_photo=None,
            )
            create_tripulante_command(payload)
            flash("Tripulante cadastrado com sucesso.", "success")
        except (TripulanteValidationError, TripulanteConflictError) as exc:
            flash(str(exc), "error")
            return render_template(
                "tripulantes_form.html",
                tripulante=tripulante_state,
                tripulante_foto_url="",
                bases_options=fetch_base_options(db, tripulante_state.get("base")),
                status_options=TRIPULANTE_STATUS_OPTIONS,
                funcoes_options=TRIPULANTE_FUNCAO_OPTIONS,
                categorias_options=TRIPULANTE_CATEGORIA_OPTIONS,
            ), exc.status if hasattr(exc, "status") else 400
        return redirect(url_for("cadastros.tripulantes_list"))
    return render_template(
        "tripulantes_form.html",
        tripulante=None,
        tripulante_foto_url="",
        bases_options=fetch_base_options(db),
        status_options=TRIPULANTE_STATUS_OPTIONS,
        funcoes_options=TRIPULANTE_FUNCAO_OPTIONS,
        categorias_options=TRIPULANTE_CATEGORIA_OPTIONS,
    )


@cadastros_bp.route("/tripulantes/<int:tripulante_id>/editar", methods=["GET", "POST"])
@permission_required("tripulantes:edit")
@action_required(
    domain="m1_pessoas_operacionais",
    action="edit",
    permission_keys=("tripulantes:edit",),
)
def tripulantes_edit(tripulante_id):
    if request.method == "GET" and frontend_compat_enabled():
        return redirect_to_frontend(f"#/tripulantes/{tripulante_id}")
    db = get_db()
    tripulante = _load_tripulante_for_form(db, tripulante_id)
    if not tripulante:
        abort(404)
    if request.method == "POST":
        tripulante_state = build_tripulante_form_state(request.form)
        try:
            payload = _build_tripulante_payload_from_form(
                request.form,
                current_photo=None,
            )
            edit_tripulante_command(tripulante_id=tripulante_id, payload=payload)
            flash("Tripulante atualizado com sucesso.", "success")
        except (TripulanteValidationError, TripulanteConflictError, TripulanteNotFoundError) as exc:
            flash(str(exc), "error")
            return render_template(
                "tripulantes_form.html",
                tripulante=tripulante_state,
                tripulante_foto_url=url_for("cadastros.tripulante_foto", tripulante_id=tripulante_id) if tripulante.get("possui_foto") else "",
                bases_options=fetch_base_options(db, tripulante_state.get("base")),
                status_options=TRIPULANTE_STATUS_OPTIONS,
                funcoes_options=TRIPULANTE_FUNCAO_OPTIONS,
                categorias_options=TRIPULANTE_CATEGORIA_OPTIONS,
            ), exc.status if hasattr(exc, "status") else 400
        return redirect(url_for("cadastros.tripulantes_list"))
    return render_template(
        "tripulantes_form.html",
        tripulante=tripulante,
        tripulante_foto_url=url_for("cadastros.tripulante_foto", tripulante_id=tripulante_id) if tripulante.get("possui_foto") else "",
        bases_options=fetch_base_options(db, tripulante.get("base")),
        status_options=TRIPULANTE_STATUS_OPTIONS,
        funcoes_options=TRIPULANTE_FUNCAO_OPTIONS,
        categorias_options=TRIPULANTE_CATEGORIA_OPTIONS,
    )
