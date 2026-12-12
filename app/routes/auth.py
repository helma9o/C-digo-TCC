import logging
import sqlite3

from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for

from app.constants import ROLE_ADMIN_GERAL, ROLE_UBS_ADMIN
from app.db import get_db, resolver_ubs_valida
from app.security import (
    admin_or_bootstrap_required,
    generate_csrf_token,
    hash_password,
    login_required,
    verify_and_upgrade_password,
)

bp = Blueprint('auth', __name__)
logger = logging.getLogger(__name__)


@bp.route('/health')
def health_check():
    return jsonify({'status': 'ok'}), 200


@bp.route('/')
def index():
    if session.get('user_id'):
        return redirect(url_for('painel.painel'))
    return redirect(url_for('auth.login'))


@bp.route('/login', methods=['GET'])
def login():
    return render_template('login.html', form_data={})


@bp.route('/login', methods=['POST'])
def login_post():
    username = (request.form.get('username') or '').strip()
    password = request.form.get('password') or ''

    if not username or not password:
        flash('Por favor, preencha todos os campos.', 'error')
        return render_template('login.html', form_data={'username': username})

    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            '''
            SELECT id, nome, email, senha, is_admin, role, ubs, ativo
            FROM usuarios
            WHERE LOWER(email) = LOWER(?)
            ''',
            (username,),
        )
        usuario = cursor.fetchone()

        if usuario and verify_and_upgrade_password(conn, usuario['id'], usuario['senha'], password):
            if not usuario['ativo']:
                flash('Sua conta está inativa. Contate o Administrador Geral.', 'error')
                return render_template('login.html', form_data={'username': username})

            role = usuario['role'] or (ROLE_ADMIN_GERAL if usuario['is_admin'] else ROLE_UBS_ADMIN)
            user_ubs = ''
            if role == ROLE_UBS_ADMIN:
                user_ubs = resolver_ubs_valida(conn, usuario['ubs'], apenas_ativas=True) or ''
                if not user_ubs:
                    if resolver_ubs_valida(conn, usuario['ubs'], apenas_ativas=False):
                        flash('A UBS vinculada à sua conta está inativa. Contate o Administrador Geral.', 'error')
                    else:
                        flash('Usuário sem UBS vinculada. Contate o Administrador Geral.', 'error')
                    return render_template('login.html', form_data={'username': username})

            session.clear()
            session['user_id'] = usuario['id']
            session['user_name'] = usuario['nome']
            session['user_role'] = role
            session['user_ubs'] = user_ubs
            session['is_admin'] = (role == ROLE_ADMIN_GERAL)
            generate_csrf_token()
            flash(f'Bem-vindo(a), {usuario["nome"]}!', 'success')
            return redirect(url_for('painel.painel'))

        flash('Credenciais inválidas. Verifique email e senha e tente novamente.', 'error')
        return render_template('login.html', form_data={'username': username})

    except sqlite3.Error:
        logger.exception('Erro ao autenticar usuário.')
        flash('Erro interno ao realizar login. Tente novamente.', 'error')
        return render_template('login.html', form_data={'username': username})


@bp.route('/cadastro', methods=['GET'])
@admin_or_bootstrap_required
def cadastro():
    return render_template('cadastro.html', form_data={})


@bp.route('/cadastro', methods=['POST'])
@admin_or_bootstrap_required
def cadastro_post():
    nome = (request.form.get('nome') or '').strip()
    email = (request.form.get('email') or '').strip().lower()
    senha = request.form.get('senha') or ''
    confirmar_senha = request.form.get('confirmar_senha') or ''

    form_data = {'nome': nome, 'email': email}

    if not nome or not email or not senha or not confirmar_senha:
        flash('Todos os campos são obrigatórios.', 'error')
        return render_template('cadastro.html', form_data=form_data)

    if '@' not in email or '.' not in email.split('@')[-1]:
        flash('Informe um endereço de email válido.', 'error')
        return render_template('cadastro.html', form_data=form_data)

    if senha != confirmar_senha:
        flash('As senhas não coincidem.', 'error')
        return render_template('cadastro.html', form_data=form_data)

    if len(senha) < 8:
        flash('A senha deve ter pelo menos 8 caracteres.', 'error')
        return render_template('cadastro.html', form_data=form_data)

    try:
        conn = get_db()
        cursor = conn.cursor()

        cursor.execute('SELECT id FROM usuarios WHERE LOWER(email) = LOWER(?)', (email,))
        if cursor.fetchone():
            flash('Este email já está cadastrado.', 'error')
            return render_template('cadastro.html', form_data=form_data)

        senha_hash = hash_password(senha)
        cursor.execute(
            '''
            INSERT INTO usuarios (nome, email, senha, is_admin, role, ubs, ativo)
            VALUES (?, ?, ?, 1, ?, '', 1)
            ''',
            (nome, email, senha_hash, ROLE_ADMIN_GERAL),
        )
        conn.commit()

        if session.get('user_id'):
            flash('Novo Administrador Geral cadastrado com sucesso.', 'success')
            return redirect(url_for('painel.painel'))

        flash('Administrador cadastrado com sucesso! Faça o login.', 'success')
        return redirect(url_for('auth.login'))

    except sqlite3.Error:
        logger.exception('Erro ao cadastrar administrador.')
        flash('Erro interno ao cadastrar administrador. Tente novamente.', 'error')
        return render_template('cadastro.html', form_data=form_data)


@bp.route('/logout', methods=['POST'])
@login_required
def logout():
    session.clear()
    flash('Logout efetuado com sucesso.', 'success')
    return redirect(url_for('auth.login'))
