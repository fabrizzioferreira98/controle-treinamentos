from __future__ import annotations

import re

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import login_required

from ...application.training_program import (
    TrainingProgramConflictError,
    TrainingProgramNotFoundError,
    TrainingProgramValidationError,
    delete_training_master_type,
    save_training_master_type,
)
from ...auth import permission_required
from ...core.audit_utils import audit_event
from ...core.http_utils import get_required_text, resolve_pagination_state
from ...db import get_db
from ...repositories.dashboard_cache import clear_catalog_options_cache
from ...service_layers.form_builders import build_equipamento_form_state, build_tipo_form_state
from . import cadastros_bp


@cadastros_bp.route("/equipamentos")
@login_required
def equipamentos_list():
    db = get_db()
    total = db.execute("SELECT COUNT(*) AS total FROM equipamentos").fetchone()["total"]
    paging = resolve_pagination_state(total, endpoint="cadastros.equipamentos_list")
    equipamentos = db.execute(
        "SELECT * FROM equipamentos ORDER BY nome LIMIT %s OFFSET %s",
        (paging["per_page"], paging["offset"]),
    ).fetchall()
    return render_template(
        "equipamentos_list.html",
        equipamentos=equipamentos,
        pagination=paging["pagination"],
    )


@cadastros_bp.route("/equipamentos/novo", methods=["GET", "POST"])
@permission_required("equipamentos:create")
def equipamentos_new():
    db = get_db()
    if request.method == "POST":
        equipamento_state = build_equipamento_form_state(request.form)
        try:
            nome = get_required_text(request.form, "nome", "Nome")
            tipo = get_required_text(request.form, "tipo", "Tipo")
            created = db.execute(
                "INSERT INTO equipamentos (nome, tipo, ativo) VALUES (%s, %s, %s) RETURNING id",
                (
                    nome,
                    tipo,
                    1 if request.form.get("ativo") else 0,
                ),
            ).fetchone()
            audit_event(db, "equipamento", created["id"], "create", novo=equipamento_state)
            db.commit()
            clear_catalog_options_cache()
            flash("Equipamento cadastrado com sucesso.", "success")
        except ValueError as exc:
            flash(str(exc), "error")
            return render_template("equipamentos_form.html", equipamento=equipamento_state), 400
        return redirect(url_for("cadastros.equipamentos_list"))
    return render_template("equipamentos_form.html", equipamento=None)


@cadastros_bp.route("/equipamentos/<int:equipamento_id>/editar", methods=["GET", "POST"])
@permission_required("equipamentos:edit")
def equipamentos_edit(equipamento_id):
    db = get_db()
    equipamento = db.execute("SELECT * FROM equipamentos WHERE id = %s", (equipamento_id,)).fetchone()
    if not equipamento:
        abort(404)
    if request.method == "POST":
        equipamento_state = build_equipamento_form_state(request.form)
        try:
            nome = get_required_text(request.form, "nome", "Nome")
            tipo = get_required_text(request.form, "tipo", "Tipo")
            db.execute(
                "UPDATE equipamentos SET nome = %s, tipo = %s, ativo = %s WHERE id = %s",
                (
                    nome,
                    tipo,
                    1 if request.form.get("ativo") else 0,
                    equipamento_id,
                ),
            )
            audit_event(db, "equipamento", equipamento_id, "update", anterior=equipamento, novo=equipamento_state)
            db.commit()
            clear_catalog_options_cache()
            flash("Equipamento atualizado com sucesso.", "success")
        except ValueError as exc:
            flash(str(exc), "error")
            return render_template("equipamentos_form.html", equipamento=equipamento_state), 400
        return redirect(url_for("cadastros.equipamentos_list"))
    return render_template("equipamentos_form.html", equipamento=equipamento)


@cadastros_bp.route("/equipamentos/<int:equipamento_id>/excluir", methods=["POST"])
@permission_required("equipamentos:delete")
def equipamentos_delete(equipamento_id):
    db = get_db()
    equipamento = db.execute("SELECT id FROM equipamentos WHERE id = %s", (equipamento_id,)).fetchone()
    if not equipamento:
        abort(404)
    linked_training = db.execute(
        "SELECT id FROM treinamentos WHERE equipamento_id = %s LIMIT 1",
        (equipamento_id,),
    ).fetchone()
    if linked_training:
        flash("Não é possível excluir o equipamento porque existem treinamentos vinculados.", "error")
        return redirect(url_for("cadastros.equipamentos_list"))

    audit_event(db, "equipamento", equipamento_id, "delete", anterior=equipamento)
    db.execute("DELETE FROM equipamentos WHERE id = %s", (equipamento_id,))
    db.commit()
    clear_catalog_options_cache()
    flash("Equipamento excluído com sucesso.", "success")
    return redirect(url_for("cadastros.equipamentos_list"))


@cadastros_bp.route("/tipos-treinamento")
@login_required
def tipos_list():
    db = get_db()
    total = db.execute("SELECT COUNT(*) AS total FROM tipos_treinamento").fetchone()["total"]
    paging = resolve_pagination_state(total, endpoint="cadastros.tipos_list")
    tipos = db.execute(
        "SELECT * FROM tipos_treinamento ORDER BY nome LIMIT %s OFFSET %s",
        (paging["per_page"], paging["offset"]),
    ).fetchall()
    return render_template(
        "tipos_list.html",
        tipos=tipos,
        pagination=paging["pagination"],
    )


@cadastros_bp.route("/tipos-treinamento/novo", methods=["GET", "POST"])
@permission_required("tipos_treinamento:create")
def tipos_new():
    if request.method == "POST":
        tipo_state = build_tipo_form_state(request.form)
        try:
            nome = get_required_text(request.form, "nome", "Nome")
            raw_codigo = request.form.get("codigo", "")
            codigo = str(raw_codigo).strip().upper()
            if not codigo:
                codigo = re.sub(r"[^A-Z0-9]+", "_", nome.upper()).strip("_")[:80] or "TIPO"
            payload = {
                "nome": nome,
                "codigo": codigo,
                "descricao": request.form.get("descricao", ""),
                "status": "Ativo" if request.form.get("ativo") else "Inativo",
                "exige_aeronave": "Sim" if request.form.get("exige_equipamento") else "Nao",
            }
            result = save_training_master_type(payload)
            tipo_state["codigo"] = codigo
            tipo_state["descricao"] = payload["descricao"]
            flash("Tipo de treinamento cadastrado com sucesso.", "success")
            if int(result["tipo"].get("periodicidade_meses") or 0) == 0:
                flash("Periodicidade definida pelo catálogo segmentado (sem segmentos ativos no momento).", "info")
        except TrainingProgramNotFoundError:
            abort(404)
        except (TrainingProgramValidationError, TrainingProgramConflictError) as exc:
            flash(str(exc), "error")
            return render_template("tipos_form.html", tipo=tipo_state), getattr(exc, "status", 400)
        return redirect(url_for("cadastros.tipos_list"))
    return render_template("tipos_form.html", tipo=None)


@cadastros_bp.route("/tipos-treinamento/<int:tipo_id>/editar", methods=["GET", "POST"])
@permission_required("tipos_treinamento:edit")
def tipos_edit(tipo_id):
    db = get_db()
    tipo = db.execute("SELECT * FROM tipos_treinamento WHERE id = %s", (tipo_id,)).fetchone()
    if not tipo:
        abort(404)
    if request.method == "POST":
        tipo_state = build_tipo_form_state(request.form)
        try:
            nome = get_required_text(request.form, "nome", "Nome")
            raw_codigo = request.form.get("codigo", "")
            codigo = str(raw_codigo).strip().upper()
            if not codigo:
                codigo = str(tipo.get("codigo") or "").strip().upper()
            if not codigo:
                codigo = re.sub(r"[^A-Z0-9]+", "_", nome.upper()).strip("_")[:80] or f"TIPO_{tipo_id}"
            payload = {
                "nome": nome,
                "codigo": codigo,
                "descricao": request.form.get("descricao", tipo.get("descricao", "")),
                "status": "Ativo" if request.form.get("ativo") else "Inativo",
                "exige_aeronave": "Sim" if request.form.get("exige_equipamento") else "Nao",
            }
            result = save_training_master_type(payload, tipo_treinamento_id=tipo_id)
            tipo_state["codigo"] = codigo
            tipo_state["descricao"] = payload["descricao"]
            flash("Tipo de treinamento atualizado com sucesso.", "success")
            if int(result["tipo"].get("periodicidade_meses") or 0) == 0:
                flash("Periodicidade definida pelo catálogo segmentado (sem segmentos ativos no momento).", "info")
        except TrainingProgramNotFoundError:
            abort(404)
        except (TrainingProgramValidationError, TrainingProgramConflictError) as exc:
            flash(str(exc), "error")
            return render_template("tipos_form.html", tipo=tipo_state), getattr(exc, "status", 400)
        return redirect(url_for("cadastros.tipos_list"))
    return render_template("tipos_form.html", tipo=tipo)


@cadastros_bp.route("/tipos-treinamento/<int:tipo_id>/excluir", methods=["POST"])
@permission_required("tipos_treinamento:delete")
def tipos_delete(tipo_id):
    try:
        delete_training_master_type(tipo_treinamento_id=tipo_id)
        flash("Tipo de treinamento excluído com sucesso.", "success")
    except TrainingProgramNotFoundError:
        abort(404)
    except TrainingProgramConflictError as exc:
        flash(str(exc), "error")
    return redirect(url_for("cadastros.tipos_list"))
