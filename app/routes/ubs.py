import logging
import sqlite3

from flask import Blueprint, flash, redirect, render_template, request, url_for

from app.db import get_db
from app.security import admin_geral_required

bp = Blueprint('ubs', __name__)
logger = logging.getLogger(__name__)


def _validate_ubs_form(form) -> tuple[dict | None, dict, str | None]:
    nome_raw = (form.get('nome') or '').strip()
    nome = ' '.join(nome_raw.split()).upper()
    endereco = ' '.join((form.get('endereco') or '').split())
    ativo = 1 if (form.get('ativo', '1') in ('1', 'on', 'true', 'True')) else 0

    form_data = {
        'nome': nome_raw,
        'endereco': endereco,
        'ativo': ativo,
    }

    if len(nome) < 3:
        return None, form_data, 'Informe o nome da UBS com pelo menos 3 caracteres.'

    if len(endereco) < 5:
        return None, form_data, 'Informe o endereço completo da UBS (mínimo 5 caracteres).'

    return {'nome': nome, 'endereco': endereco, 'ativo': ativo}, form_data, None


@bp.route('/ubs')
@admin_geral_required
def listar_ubs_view():
    q = (request.args.get('q') or '').strip()
    where_sql = ''
    params: tuple = ()
    if q:
        like_q = f'%{q}%'
        where_sql = 'WHERE u.nome LIKE ? OR u.endereco LIKE ?'
        params = (like_q, like_q)

    unidades = []
    try:
        conn = get_db()
        unidades = conn.execute(
            f'''
            SELECT
                u.id,
                u.nome,
                u.endereco,
                u.ativo,
                (SELECT COUNT(*) FROM usuarios usr WHERE usr.ubs = u.nome) AS total_operadores,
                (SELECT COUNT(*) FROM pacientes pac WHERE pac.ubs = u.nome) AS total_pacientes,
                (SELECT COUNT(*) FROM producao prod WHERE prod.ubs = u.nome) AS total_producoes
            FROM ubs u
            {where_sql}
            ORDER BY u.nome
            ''',
            params,
        ).fetchall()
    except sqlite3.Error:
        logger.exception('Erro ao listar UBSs.')
        flash('Erro ao carregar as UBS cadastradas.', 'error')

    return render_template('ubs.html', unidades=unidades, filtros={'q': q})


@bp.route('/ubs/novo', methods=['GET'])
@admin_geral_required
def ubs_novo():
    return render_template('ubs_form.html', form_data={'ativo': 1}, modo_edicao=False)


@bp.route('/ubs/novo', methods=['POST'])
@admin_geral_required
def ubs_novo_post():
    cleaned, form_data, error = _validate_ubs_form(request.form)
    if error:
        flash(error, 'error')
        return render_template('ubs_form.html', form_data=form_data, modo_edicao=False)

    try:
        conn = get_db()
        existente = conn.execute(
            'SELECT id FROM ubs WHERE UPPER(nome) = UPPER(?) LIMIT 1',
            (cleaned['nome'],),
        ).fetchone()
        if existente:
            flash(f'Já existe uma UBS cadastrada com o nome "{cleaned["nome"]}".', 'error')
            return render_template('ubs_form.html', form_data=form_data, modo_edicao=False)

        conn.execute(
            'INSERT INTO ubs (nome, endereco, ativo) VALUES (?, ?, 1)',
            (cleaned['nome'], cleaned['endereco']),
        )
        conn.commit()
        flash(f'UBS "{cleaned["nome"]}" cadastrada com sucesso.', 'success')
        return redirect(url_for('ubs.listar_ubs_view'))
    except sqlite3.Error:
        logger.exception('Erro ao cadastrar UBS.')
        flash('Erro interno ao cadastrar UBS.', 'error')
        return render_template('ubs_form.html', form_data=form_data, modo_edicao=False)


@bp.route('/ubs/<int:ubs_id>/editar', methods=['GET'])
@admin_geral_required
def ubs_editar(ubs_id: int):
    try:
        conn = get_db()
        unidade = conn.execute(
            'SELECT id, nome, endereco, ativo FROM ubs WHERE id = ?',
            (ubs_id,),
        ).fetchone()
    except sqlite3.Error:
        logger.exception('Erro ao carregar UBS id=%s.', ubs_id)
        flash('Erro ao carregar dados da UBS.', 'error')
        return redirect(url_for('ubs.listar_ubs_view'))

    if not unidade:
        flash('UBS não encontrada.', 'error')
        return redirect(url_for('ubs.listar_ubs_view'))

    form_data = {
        'nome': unidade['nome'],
        'endereco': unidade['endereco'],
        'ativo': int(unidade['ativo']),
    }
    return render_template('ubs_form.html', form_data=form_data, modo_edicao=True, ubs_id=ubs_id)


@bp.route('/ubs/<int:ubs_id>/editar', methods=['POST'])
@admin_geral_required
def ubs_editar_post(ubs_id: int):
    cleaned, form_data, error = _validate_ubs_form(request.form)
    if error:
        flash(error, 'error')
        return render_template('ubs_form.html', form_data=form_data, modo_edicao=True, ubs_id=ubs_id)

    try:
        conn = get_db()
        atual = conn.execute(
            'SELECT id, nome FROM ubs WHERE id = ?',
            (ubs_id,),
        ).fetchone()
        if not atual:
            flash('UBS não encontrada.', 'error')
            return redirect(url_for('ubs.listar_ubs_view'))

        conflito = conn.execute(
            'SELECT id FROM ubs WHERE UPPER(nome) = UPPER(?) AND id != ? LIMIT 1',
            (cleaned['nome'], ubs_id),
        ).fetchone()
        if conflito:
            flash(f'Já existe outra UBS cadastrada com o nome "{cleaned["nome"]}".', 'error')
            return render_template('ubs_form.html', form_data=form_data, modo_edicao=True, ubs_id=ubs_id)

        nome_antigo = atual['nome']
        conn.execute(
            'UPDATE ubs SET nome = ?, endereco = ?, ativo = ? WHERE id = ?',
            (cleaned['nome'], cleaned['endereco'], cleaned['ativo'], ubs_id),
        )
        if nome_antigo != cleaned['nome']:
            conn.execute('UPDATE usuarios SET ubs = ? WHERE ubs = ?', (cleaned['nome'], nome_antigo))
            conn.execute('UPDATE pacientes SET ubs = ? WHERE ubs = ?', (cleaned['nome'], nome_antigo))
            conn.execute('UPDATE producao SET ubs = ? WHERE ubs = ?', (cleaned['nome'], nome_antigo))

        conn.commit()
        flash('UBS atualizada com sucesso.', 'success')
        return redirect(url_for('ubs.listar_ubs_view'))
    except sqlite3.Error:
        logger.exception('Erro ao atualizar UBS id=%s.', ubs_id)
        flash('Erro interno ao atualizar UBS.', 'error')
        return render_template('ubs_form.html', form_data=form_data, modo_edicao=True, ubs_id=ubs_id)


@bp.route('/ubs/<int:ubs_id>/status', methods=['POST'])
@admin_geral_required
def ubs_alternar_status(ubs_id: int):
    try:
        conn = get_db()
        unidade = conn.execute(
            'SELECT id, nome, ativo FROM ubs WHERE id = ?',
            (ubs_id,),
        ).fetchone()
        if not unidade:
            flash('UBS não encontrada.', 'error')
            return redirect(url_for('ubs.listar_ubs_view'))

        novo_ativo = 0 if unidade['ativo'] else 1
        conn.execute('UPDATE ubs SET ativo = ? WHERE id = ?', (novo_ativo, ubs_id))
        conn.commit()
        estado = 'ativada' if novo_ativo else 'inativada'
        flash(f'UBS "{unidade["nome"]}" {estado} com sucesso.', 'success')
    except sqlite3.Error:
        logger.exception('Erro ao alterar status da UBS id=%s.', ubs_id)
        flash('Erro ao alterar status da UBS.', 'error')

    return redirect(url_for('ubs.listar_ubs_view'))


@bp.route('/ubs/<int:ubs_id>/excluir', methods=['POST'])
@admin_geral_required
def ubs_excluir(ubs_id: int):
    try:
        conn = get_db()
        unidade = conn.execute('SELECT id, nome FROM ubs WHERE id = ?', (ubs_id,)).fetchone()
        if not unidade:
            flash('UBS não encontrada.', 'error')
            return redirect(url_for('ubs.listar_ubs_view'))

        nome = unidade['nome']
        vinculos = (
            conn.execute('SELECT COUNT(*) FROM usuarios WHERE ubs = ?', (nome,)).fetchone()[0]
            + conn.execute('SELECT COUNT(*) FROM pacientes WHERE ubs = ?', (nome,)).fetchone()[0]
            + conn.execute('SELECT COUNT(*) FROM producao WHERE ubs = ?', (nome,)).fetchone()[0]
        )
        if vinculos > 0:
            flash(
                'Não é possível excluir UBS com usuários, pacientes ou produções vinculados. '
                'Utilize a opção Inativar.',
                'warning',
            )
            return redirect(url_for('ubs.listar_ubs_view'))

        conn.execute('DELETE FROM ubs WHERE id = ?', (ubs_id,))
        conn.commit()
        flash(f'UBS "{nome}" excluída com sucesso.', 'success')
    except sqlite3.Error:
        logger.exception('Erro ao excluir UBS id=%s.', ubs_id)
        flash('Erro ao excluir UBS.', 'error')

    return redirect(url_for('ubs.listar_ubs_view'))
