from functools import wraps
import hashlib
import hmac
import logging
import secrets
import sqlite3

from flask import abort, current_app, flash, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from app.constants import ROLE_ADMIN_GERAL, ROLE_UBS_ADMIN
from app.db import get_db, table_exists

HASH_PREFIXES = ('scrypt:', 'pbkdf2:', 'argon2:')
PASSWORD_HASH_METHOD = 'scrypt' if hasattr(hashlib, 'scrypt') else 'pbkdf2:sha256'

logger = logging.getLogger(__name__)


def hash_password(plain_password: str) -> str:
    """Gera hash seguro para a senha informada."""
    return generate_password_hash(plain_password, method=PASSWORD_HASH_METHOD)


def is_password_hashed(stored_password: str | None) -> bool:
    """Indica se a senha armazenada já utiliza um algoritmo de hash reconhecido."""
    return bool(stored_password) and stored_password.startswith(HASH_PREFIXES)


def verify_and_upgrade_password(
    conn: sqlite3.Connection,
    user_id: int,
    stored_password: str | None,
    plain_password: str,
) -> bool:
    """Verifica senha com hash seguro; migra automaticamente senhas legadas em texto puro."""
    if not stored_password:
        return False
    if is_password_hashed(stored_password):
        return check_password_hash(stored_password, plain_password)

    if hmac.compare_digest(stored_password, plain_password):
        novo_hash = hash_password(plain_password)
        conn.execute('UPDATE usuarios SET senha = ? WHERE id = ?', (novo_hash, user_id))
        conn.commit()
        logger.info('Senha legada do usuário id=%s migrada para hash seguro.', user_id)
        return True
    return False


def generate_csrf_token() -> str:
    """Retorna ou gera o token CSRF da sessão atual."""
    token = session.get('_csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['_csrf_token'] = token
    return token


def protect_csrf() -> None:
    """Valida o token CSRF em requisições de escrita."""
    if not current_app.config.get('CSRF_ENABLED', True):
        return
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        session_token = session.get('_csrf_token')
        provided_token = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token')
        if not session_token or not provided_token or not hmac.compare_digest(session_token, provided_token):
            logger.warning('Falha na validação CSRF em %s %s', request.method, request.path)
            abort(400, description='Token CSRF inválido ou expirado. Recarregue a página e tente novamente.')


def has_admin_user() -> bool:
    """Verifica se já existe ao menos um Administrador Geral ativo cadastrado."""
    try:
        conn = get_db()
        cursor = conn.cursor()
        if not table_exists(cursor, 'usuarios'):
            return False
        cursor.execute(
            "SELECT 1 FROM usuarios WHERE (role = ? OR (role = '' AND is_admin = 1)) AND ativo = 1 LIMIT 1",
            (ROLE_ADMIN_GERAL,),
        )
        return cursor.fetchone() is not None
    except sqlite3.Error:
        logger.exception('Erro ao verificar existência de administrador.')
        return False


def login_required(view):
    """Exige usuário autenticado para acessar a rota."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get('user_id'):
            flash('Faça login para acessar esta página.', 'warning')
            return redirect(url_for('auth.login'))
        return view(*args, **kwargs)
    return wrapped


def admin_geral_required(view):
    """Exige perfil de Administrador Geral."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get('user_id'):
            flash('Faça login como Administrador Geral para acessar esta página.', 'warning')
            return redirect(url_for('auth.login'))
        if session.get('user_role') != ROLE_ADMIN_GERAL:
            flash('Acesso restrito ao Administrador Geral.', 'error')
            return redirect(url_for('painel.painel'))
        return view(*args, **kwargs)
    return wrapped


def ubs_admin_required(view):
    """Exige perfil de Administrador/Operador de UBS com workspace vinculado."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get('user_id'):
            flash('Faça login com um operador de UBS para acessar esta página.', 'warning')
            return redirect(url_for('auth.login'))
        role = session.get('user_role')
        if role == ROLE_ADMIN_GERAL:
            flash(
                'O Administrador Geral possui acesso somente leitura às produções e cadastros das UBS.',
                'warning',
            )
            return redirect(url_for('painel.painel'))
        if role != ROLE_UBS_ADMIN or not session.get('user_ubs'):
            flash('Acesso negado. Usuário sem workspace de UBS vinculado.', 'error')
            return redirect(url_for('painel.painel'))
        return view(*args, **kwargs)
    return wrapped


admin_required = admin_geral_required


def admin_or_bootstrap_required(view):
    """Permite cadastro livre apenas quando ainda não há nenhum Administrador Geral cadastrado."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if has_admin_user() and session.get('user_role') != ROLE_ADMIN_GERAL:
            flash('Acesso negado. Faça login como Administrador Geral.', 'error')
            if session.get('user_id'):
                return redirect(url_for('painel.painel'))
            return redirect(url_for('auth.login'))
        return view(*args, **kwargs)
    return wrapped


def enforce_password_change():
    """Redireciona usuários com troca obrigatória pendente para a alteração de senha."""
    if not session.get('user_id') or not session.get('must_change_password'):
        return None
    allowed_endpoints = {
        'auth.alterar_senha',
        'auth.alterar_senha_post',
        'auth.logout',
        'static',
    }
    if request.endpoint in allowed_endpoints:
        return None
    if request.method == 'GET':
        flash('Por segurança, altere sua senha provisória antes de continuar.', 'warning')
    return redirect(url_for('auth.alterar_senha'))
