import logging
import sqlite3

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from app.constants import (
    ALLOWED_ROLES,
    ROLE_ADMIN_GERAL,
    ROLE_LABELS,
    ROLE_UBS_ADMIN,
)
from app.db import get_db, listar_nomes_ubs, resolver_ubs_valida
from app.security import admin_geral_required, hash_password

bp = Blueprint('usuarios', __name__)
logger = logging.getLogger(__name__)


def _validate_user_form(conn: sqlite3.Connection, form, is_edit: bool = False) -> tuple[dict | None, dict, str | None]:
    nome = (form.get('nome') or '').strip()
    email = (form.get('email') or '').strip().lower()
    role = (form.get('role') or ROLE_UBS_ADMIN).strip()
    ubs_raw = (form.get('ubs') or '').strip()
    senha = form.get('senha') or ''
    confirmar_senha = form.get('confirmar_senha') or ''
    ativo = 1 if (form.get('ativo', '1') in ('1', 'on', 'true', 'True')) else 0
    deve_alterar_senha = 1 if (form.get('deve_alterar_senha') in ('1', 'on', 'true', 'True')) else 0

    form_data = {
        'nome': nome,
        'email': email,
        'role': role,
        'ubs': ubs_raw,
        'ativo': ativo,
        'deve_alterar_senha': deve_alterar_senha,
    }

    if not nome or not email:
        return None, form_data, 'Nome e email são obrigatórios.'

    if '@' not in email or '.' not in email.split('@')[-1]:
        return None, form_data, 'Informe um endereço de email válido.'

    if role not in ALLOWED_ROLES:
        return None, form_data, 'Perfil de acesso inválido.'

    ubs = ''
    if role == ROLE_UBS_ADMIN:
        ubs = resolver_ubs_valida(conn, ubs_raw, apenas_ativas=True) or ''
        if not ubs:
            return None, form_data, 'Selecione uma UBS ativa para o operador/administrador de UBS.'

    if not is_edit or senha or confirmar_senha:
        if not senha or not confirmar_senha:
            return None, form_data, 'Informe e confirme a senha.'
        if senha != confirmar_senha:
            return None, form_data, 'As senhas não coincidem.'
        if len(senha) < 8:
            return None, form_data, 'A senha deve ter pelo menos 8 caracteres.'

    cleaned = {
        'nome': nome,
        'email': email,
        'role': role,
        'ubs': ubs,
        'is_admin': 1 if role == ROLE_ADMIN_GERAL else 0,
        'ativo': ativo,
        'deve_alterar_senha': deve_alterar_senha,
        'senha': senha,
    }
    return cleaned, form_data, None


@bp.route('/usuarios')
@admin_geral_required
def listar_usuarios():
    conn = get_db()
    q = (request.args.get('q') or '').strip()
    role_filter = (request.args.get('role') or '').strip()
    ubs_filter = resolver_ubs_valida(conn, request.args.get('ubs'), apenas_ativas=False) or ''

    where_clauses = []
    params: list = []

    if q:
        like_q = f'%{q}%'
        where_clauses.append('(nome LIKE ? OR email LIKE ?)')
        params.extend([like_q, like_q])
    if role_filter in ALLOWED_ROLES:
        where_clauses.append('role = ?')
        params.append(role_filter)
    if ubs_filter:
        where_clauses.append('ubs = ?')
        params.append(ubs_filter)

    where_sql = ('WHERE ' + ' AND '.join(where_clauses)) if where_clauses else ''

    usuarios = []
    ubs_lista = []
    try:
        ubs_lista = listar_nomes_ubs(conn, apenas_ativas=False)
        usuarios = conn.execute(
            f'''
            SELECT id, nome, email, role, ubs, ativo, deve_alterar_senha, solicitou_redefinicao, data_criacao
            FROM usuarios
            {where_sql}
            ORDER BY solicitou_redefinicao DESC, CASE WHEN role = 'admin_geral' THEN 0 ELSE 1 END, ubs, nome
            ''',
            params,
        ).fetchall()
    except sqlite3.Error:
        logger.exception('Erro ao listar usuários.')
        flash('Erro ao carregar a lista de usuários.', 'error')

    return render_template(
        'usuarios.html',
        usuarios=usuarios,
        role_labels=ROLE_LABELS,
        ubs_opcoes=ubs_lista,
        filtros={
            'q': q,
            'role': role_filter,
            'ubs': ubs_filter,
        },
    )


@bp.route('/usuarios/novo', methods=['GET'])
@admin_geral_required
def usuario_novo():
    return render_template(
        'usuario_form.html',
        form_data={'role': ROLE_UBS_ADMIN, 'ativo': 1, 'deve_alterar_senha': 1},
        modo_edicao=False,
        ubs_opcoes=listar_nomes_ubs(get_db(), apenas_ativas=True),
    )


@bp.route('/usuarios/novo', methods=['POST'])
@admin_geral_required
def usuario_novo_post():
    conn = get_db()
    ubs_ativas = listar_nomes_ubs(conn, apenas_ativas=True)
    cleaned, form_data, error = _validate_user_form(conn, request.form, is_edit=False)
    if error:
        flash(error, 'error')
        return render_template('usuario_form.html', form_data=form_data, modo_edicao=False, ubs_opcoes=ubs_ativas)

    try:
        existente = conn.execute(
            'SELECT id FROM usuarios WHERE LOWER(email) = LOWER(?)',
            (cleaned['email'],),
        ).fetchone()
        if existente:
            flash('Este email já está cadastrado.', 'error')
            return render_template('usuario_form.html', form_data=form_data, modo_edicao=False, ubs_opcoes=ubs_ativas)

        conn.execute(
            '''
            INSERT INTO usuarios (nome, email, senha, is_admin, role, ubs, ativo, deve_alterar_senha)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                cleaned['nome'],
                cleaned['email'],
                hash_password(cleaned['senha']),
                cleaned['is_admin'],
                cleaned['role'],
                cleaned['ubs'],
                cleaned['ativo'],
                cleaned['deve_alterar_senha'],
            ),
        )
        conn.commit()
        flash(f'Usuário {cleaned["nome"]} cadastrado com sucesso.', 'success')
        return redirect(url_for('usuarios.listar_usuarios'))
    except sqlite3.Error:
        logger.exception('Erro ao cadastrar usuário.')
        flash('Erro interno ao cadastrar usuário.', 'error')
        return render_template('usuario_form.html', form_data=form_data, modo_edicao=False, ubs_opcoes=ubs_ativas)


@bp.route('/usuarios/<int:usuario_id>/editar', methods=['GET'])
@admin_geral_required
def usuario_editar(usuario_id: int):
    try:
        conn = get_db()
        ubs_ativas = listar_nomes_ubs(conn, apenas_ativas=True)
        usuario = conn.execute(
            '''
            SELECT id, nome, email, role, ubs, ativo, deve_alterar_senha, solicitou_redefinicao
            FROM usuarios
            WHERE id = ?
            ''',
            (usuario_id,),
        ).fetchone()
    except sqlite3.Error:
        logger.exception('Erro ao carregar usuário id=%s.', usuario_id)
        flash('Erro ao carregar usuário.', 'error')
        return redirect(url_for('usuarios.listar_usuarios'))

    if not usuario:
        flash('Usuário não encontrado.', 'error')
        return redirect(url_for('usuarios.listar_usuarios'))

    form_data = {
        'nome': usuario['nome'],
        'email': usuario['email'],
        'role': usuario['role'] or ROLE_UBS_ADMIN,
        'ubs': usuario['ubs'] or '',
        'ativo': int(usuario['ativo']),
        'deve_alterar_senha': 1 if (usuario['deve_alterar_senha'] or usuario['solicitou_redefinicao']) else 0,
        'solicitou_redefinicao': int(usuario['solicitou_redefinicao']),
    }
    return render_template(
        'usuario_form.html',
        form_data=form_data,
        modo_edicao=True,
        usuario_id=usuario_id,
        ubs_opcoes=ubs_ativas,
    )


@bp.route('/usuarios/<int:usuario_id>/editar', methods=['POST'])
@admin_geral_required
def usuario_editar_post(usuario_id: int):
    conn = get_db()
    ubs_ativas = listar_nomes_ubs(conn, apenas_ativas=True)
    cleaned, form_data, error = _validate_user_form(conn, request.form, is_edit=True)
    if error:
        flash(error, 'error')
        return render_template(
            'usuario_form.html',
            form_data=form_data,
            modo_edicao=True,
            usuario_id=usuario_id,
            ubs_opcoes=ubs_ativas,
        )

    if usuario_id == session.get('user_id') and cleaned['role'] != ROLE_ADMIN_GERAL:
        flash('Você não pode rebaixar seu próprio perfil de Administrador Geral.', 'error')
        return render_template(
            'usuario_form.html',
            form_data=form_data,
            modo_edicao=True,
            usuario_id=usuario_id,
            ubs_opcoes=ubs_ativas,
        )

    if usuario_id == session.get('user_id') and not cleaned['ativo']:
        flash('Você não pode inativar seu próprio usuário.', 'error')
        return render_template(
            'usuario_form.html',
            form_data=form_data,
            modo_edicao=True,
            usuario_id=usuario_id,
            ubs_opcoes=ubs_ativas,
        )

    try:
        atual = conn.execute('SELECT id FROM usuarios WHERE id = ?', (usuario_id,)).fetchone()
        if not atual:
            flash('Usuário não encontrado.', 'error')
            return redirect(url_for('usuarios.listar_usuarios'))

        conflito = conn.execute(
            'SELECT id FROM usuarios WHERE LOWER(email) = LOWER(?) AND id != ?',
            (cleaned['email'], usuario_id),
        ).fetchone()
        if conflito:
            flash('Já existe outro usuário com este email.', 'error')
            return render_template(
                'usuario_form.html',
                form_data=form_data,
                modo_edicao=True,
                usuario_id=usuario_id,
                ubs_opcoes=ubs_ativas,
            )

        if cleaned['senha']:
            conn.execute(
                '''
                UPDATE usuarios
                SET nome = ?, email = ?, senha = ?, is_admin = ?, role = ?, ubs = ?, ativo = ?,
                    deve_alterar_senha = ?, solicitou_redefinicao = 0
                WHERE id = ?
                ''',
                (
                    cleaned['nome'],
                    cleaned['email'],
                    hash_password(cleaned['senha']),
                    cleaned['is_admin'],
                    cleaned['role'],
                    cleaned['ubs'],
                    cleaned['ativo'],
                    cleaned['deve_alterar_senha'],
                    usuario_id,
                ),
            )
        else:
            conn.execute(
                '''
                UPDATE usuarios
                SET nome = ?, email = ?, is_admin = ?, role = ?, ubs = ?, ativo = ?, deve_alterar_senha = ?
                WHERE id = ?
                ''',
                (
                    cleaned['nome'],
                    cleaned['email'],
                    cleaned['is_admin'],
                    cleaned['role'],
                    cleaned['ubs'],
                    cleaned['ativo'],
                    cleaned['deve_alterar_senha'],
                    usuario_id,
                ),
            )
        conn.commit()
        flash('Usuário atualizado com sucesso.', 'success')
        return redirect(url_for('usuarios.listar_usuarios'))
    except sqlite3.Error:
        logger.exception('Erro ao atualizar usuário id=%s.', usuario_id)
        flash('Erro interno ao atualizar usuário.', 'error')
        return render_template(
            'usuario_form.html',
            form_data=form_data,
            modo_edicao=True,
            usuario_id=usuario_id,
            ubs_opcoes=ubs_ativas,
        )


@bp.route('/usuarios/<int:usuario_id>/status', methods=['POST'])
@admin_geral_required
def usuario_alternar_status(usuario_id: int):
    if usuario_id == session.get('user_id'):
        flash('Você não pode inativar sua própria conta.', 'warning')
        return redirect(url_for('usuarios.listar_usuarios'))

    try:
        conn = get_db()
        usuario = conn.execute('SELECT id, nome, ativo FROM usuarios WHERE id = ?', (usuario_id,)).fetchone()
        if not usuario:
            flash('Usuário não encontrado.', 'error')
            return redirect(url_for('usuarios.listar_usuarios'))

        novo_ativo = 0 if usuario['ativo'] else 1
        conn.execute('UPDATE usuarios SET ativo = ? WHERE id = ?', (novo_ativo, usuario_id))
        conn.commit()
        estado = 'ativado' if novo_ativo else 'inativado'
        flash(f'Usuário {usuario["nome"]} {estado} com sucesso.', 'success')
    except sqlite3.Error:
        logger.exception('Erro ao alterar status do usuário id=%s.', usuario_id)
        flash('Erro ao alterar status do usuário.', 'error')

    return redirect(url_for('usuarios.listar_usuarios'))


@bp.route('/usuarios/<int:usuario_id>/excluir', methods=['POST'])
@admin_geral_required
def usuario_excluir(usuario_id: int):
    if usuario_id == session.get('user_id'):
        flash('Você não pode excluir sua própria conta.', 'warning')
        return redirect(url_for('usuarios.listar_usuarios'))

    try:
        conn = get_db()
        usuario = conn.execute('SELECT id, nome FROM usuarios WHERE id = ?', (usuario_id,)).fetchone()
        if not usuario:
            flash('Usuário não encontrado.', 'error')
            return redirect(url_for('usuarios.listar_usuarios'))

        conn.execute('DELETE FROM usuarios WHERE id = ?', (usuario_id,))
        conn.commit()
        flash(f'Usuário {usuario["nome"]} excluído com sucesso.', 'success')
    except sqlite3.Error:
        logger.exception('Erro ao excluir usuário id=%s.', usuario_id)
        flash('Erro ao excluir usuário.', 'error')

    return redirect(url_for('usuarios.listar_usuarios'))
