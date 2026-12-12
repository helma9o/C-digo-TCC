import logging
import sqlite3

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from app.db import get_db
from app.security import ubs_admin_required
from app.validators import (
    formatar_cartao_sus,
    formatar_cpf,
    normalize_digits,
    validar_cartao_sus,
    validar_cpf,
)

ALLOWED_PATIENT_STATUSES = {'Ativo', 'Inativo', 'Em tratamento'}

bp = Blueprint('pacientes', __name__)
logger = logging.getLogger(__name__)


def _validate_patient_form(form) -> tuple[dict | None, dict, str | None]:
    """Valida e normaliza os campos do formulário de paciente."""
    nome = (form.get('nome') or '').strip()
    cpf = (form.get('cpf') or '').strip()
    cartao_sus = (form.get('cartao_sus') or '').strip()
    data_nascimento = (form.get('data_nascimento') or '').strip() or None
    status = (form.get('status') or 'Ativo').strip()

    form_data = {
        'nome': nome,
        'cpf': cpf,
        'cartao_sus': cartao_sus,
        'data_nascimento': data_nascimento or '',
        'status': status,
    }

    if not nome or not cpf or not cartao_sus:
        return None, form_data, 'Nome, CPF e Cartão SUS são obrigatórios.'

    if status not in ALLOWED_PATIENT_STATUSES:
        return None, form_data, 'Status selecionado é inválido.'

    cpf_limpo = normalize_digits(cpf)
    sus_limpo = normalize_digits(cartao_sus)

    if not validar_cpf(cpf_limpo):
        return None, form_data, 'CPF inválido. Verifique os dígitos e tente novamente.'

    if not validar_cartao_sus(sus_limpo):
        return None, form_data, 'Cartão SUS inválido. Verifique os 15 dígitos (padrão oficial CNS) e tente novamente.'

    cleaned = {
        'nome': nome,
        'cpf': cpf_limpo,
        'cartao_sus': sus_limpo,
        'data_nascimento': data_nascimento,
        'status': status,
    }
    return cleaned, form_data, None


@bp.route('/paciente/novo', methods=['GET'])
@ubs_admin_required
def paciente_novo():
    return render_template('cadastrar_paciente.html', form_data={}, modo_edicao=False)


@bp.route('/paciente/novo', methods=['POST'])
@ubs_admin_required
def paciente_novo_post():
    user_ubs = session['user_ubs']
    cleaned, form_data, error = _validate_patient_form(request.form)
    if error:
        flash(error, 'error')
        return render_template('cadastrar_paciente.html', form_data=form_data, modo_edicao=False)

    try:
        conn = get_db()
        cursor = conn.cursor()

        cursor.execute(
            'SELECT id, nome FROM pacientes WHERE cpf = ? OR cartao_sus = ? LIMIT 1',
            (cleaned['cpf'], cleaned['cartao_sus']),
        )
        existente = cursor.fetchone()
        if existente:
            flash(
                f'Já existe um paciente cadastrado com este CPF ou Cartão SUS ({existente["nome"]}).',
                'error',
            )
            return render_template('cadastrar_paciente.html', form_data=form_data, modo_edicao=False)

        cursor.execute(
            '''
            INSERT INTO pacientes (nome, cpf, cartao_sus, data_nascimento, status, ubs)
            VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (
                cleaned['nome'],
                cleaned['cpf'],
                cleaned['cartao_sus'],
                cleaned['data_nascimento'],
                cleaned['status'],
                user_ubs,
            ),
        )
        conn.commit()

        flash('Paciente cadastrado com sucesso.', 'success')
        return redirect(url_for('painel.painel'))

    except sqlite3.Error:
        logger.exception('Erro ao cadastrar paciente.')
        flash('Erro interno ao cadastrar paciente. Tente novamente.', 'error')
        return render_template('cadastrar_paciente.html', form_data=form_data, modo_edicao=False)


@bp.route('/paciente/<int:paciente_id>/editar', methods=['GET'])
@ubs_admin_required
def paciente_editar(paciente_id: int):
    user_ubs = session['user_ubs']
    try:
        conn = get_db()
        paciente = conn.execute(
            'SELECT id, nome, cpf, cartao_sus, data_nascimento, status, ubs FROM pacientes WHERE id = ?',
            (paciente_id,),
        ).fetchone()
    except sqlite3.Error:
        logger.exception('Erro ao carregar paciente para edição.')
        flash('Erro ao carregar dados do paciente.', 'error')
        return redirect(url_for('painel.painel'))

    if not paciente:
        flash('Paciente não encontrado.', 'error')
        return redirect(url_for('painel.painel'))

    if paciente['ubs'] != user_ubs:
        flash('Acesso negado: este paciente pertence a outra UBS.', 'error')
        return redirect(url_for('painel.painel'))

    form_data = {
        'nome': paciente['nome'],
        'cpf': formatar_cpf(paciente['cpf']),
        'cartao_sus': formatar_cartao_sus(paciente['cartao_sus']),
        'data_nascimento': paciente['data_nascimento'] or '',
        'status': paciente['status'],
    }
    return render_template(
        'cadastrar_paciente.html',
        form_data=form_data,
        modo_edicao=True,
        paciente_id=paciente_id,
    )


@bp.route('/paciente/<int:paciente_id>/editar', methods=['POST'])
@ubs_admin_required
def paciente_editar_post(paciente_id: int):
    user_ubs = session['user_ubs']
    cleaned, form_data, error = _validate_patient_form(request.form)
    if error:
        flash(error, 'error')
        return render_template(
            'cadastrar_paciente.html',
            form_data=form_data,
            modo_edicao=True,
            paciente_id=paciente_id,
        )

    try:
        conn = get_db()
        cursor = conn.cursor()

        atual = cursor.execute('SELECT id, ubs FROM pacientes WHERE id = ?', (paciente_id,)).fetchone()
        if not atual:
            flash('Paciente não encontrado.', 'error')
            return redirect(url_for('painel.painel'))

        if atual['ubs'] != user_ubs:
            flash('Acesso negado: este paciente pertence a outra UBS.', 'error')
            return redirect(url_for('painel.painel'))

        cursor.execute(
            'SELECT id, nome FROM pacientes WHERE (cpf = ? OR cartao_sus = ?) AND id != ? LIMIT 1',
            (cleaned['cpf'], cleaned['cartao_sus'], paciente_id),
        )
        existente = cursor.fetchone()
        if existente:
            flash(
                f'Já existe outro paciente cadastrado com este CPF ou Cartão SUS ({existente["nome"]}).',
                'error',
            )
            return render_template(
                'cadastrar_paciente.html',
                form_data=form_data,
                modo_edicao=True,
                paciente_id=paciente_id,
            )

        cursor.execute(
            '''
            UPDATE pacientes
            SET nome = ?, cpf = ?, cartao_sus = ?, data_nascimento = ?, status = ?
            WHERE id = ? AND ubs = ?
            ''',
            (
                cleaned['nome'],
                cleaned['cpf'],
                cleaned['cartao_sus'],
                cleaned['data_nascimento'],
                cleaned['status'],
                paciente_id,
                user_ubs,
            ),
        )
        conn.commit()

        flash('Paciente atualizado com sucesso.', 'success')
        return redirect(url_for('painel.painel'))

    except sqlite3.Error:
        logger.exception('Erro ao atualizar paciente id=%s.', paciente_id)
        flash('Erro interno ao atualizar paciente. Tente novamente.', 'error')
        return render_template(
            'cadastrar_paciente.html',
            form_data=form_data,
            modo_edicao=True,
            paciente_id=paciente_id,
        )


@bp.route('/paciente/<int:paciente_id>/status', methods=['POST'])
@ubs_admin_required
def paciente_alternar_status(paciente_id: int):
    user_ubs = session['user_ubs']
    try:
        conn = get_db()
        paciente = conn.execute(
            'SELECT id, nome, status, ubs FROM pacientes WHERE id = ?',
            (paciente_id,),
        ).fetchone()
        if not paciente:
            flash('Paciente não encontrado.', 'error')
            return redirect(url_for('painel.painel'))

        if paciente['ubs'] != user_ubs:
            flash('Acesso negado: este paciente pertence a outra UBS.', 'error')
            return redirect(url_for('painel.painel'))

        novo_status = 'Inativo' if paciente['status'] in ('Ativo', 'Em tratamento') else 'Ativo'
        conn.execute(
            'UPDATE pacientes SET status = ? WHERE id = ? AND ubs = ?',
            (novo_status, paciente_id, user_ubs),
        )
        conn.commit()

        flash(f'Status de {paciente["nome"]} alterado para {novo_status}.', 'success')
    except sqlite3.Error:
        logger.exception('Erro ao alterar status do paciente id=%s.', paciente_id)
        flash('Erro ao alterar status do paciente.', 'error')

    return redirect(url_for('painel.painel'))


@bp.route('/paciente/<int:paciente_id>/excluir', methods=['POST'])
@ubs_admin_required
def paciente_excluir(paciente_id: int):
    user_ubs = session['user_ubs']
    try:
        conn = get_db()
        paciente = conn.execute(
            'SELECT id, nome, ubs FROM pacientes WHERE id = ?',
            (paciente_id,),
        ).fetchone()
        if not paciente:
            flash('Paciente não encontrado.', 'error')
            return redirect(url_for('painel.painel'))

        if paciente['ubs'] != user_ubs:
            flash('Acesso negado: este paciente pertence a outra UBS.', 'error')
            return redirect(url_for('painel.painel'))

        vinculos = conn.execute(
            'SELECT COUNT(*) FROM producao WHERE paciente_id = ?',
            (paciente_id,),
        ).fetchone()[0]
        if vinculos > 0:
            flash(
                'Não é possível excluir paciente com registros de produção vinculados. '
                'Utilize a opção Inativar.',
                'warning',
            )
            return redirect(url_for('painel.painel'))

        conn.execute('DELETE FROM pacientes WHERE id = ? AND ubs = ?', (paciente_id, user_ubs))
        conn.commit()
        flash('Paciente excluído com sucesso.', 'success')
    except sqlite3.Error:
        logger.exception('Erro ao excluir paciente id=%s.', paciente_id)
        flash('Erro ao excluir paciente.', 'error')

    return redirect(url_for('painel.painel'))
