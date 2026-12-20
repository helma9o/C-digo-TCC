import logging
import sqlite3

from flask import Flask, session

from app import db
from app.config import build_config
from app.constants import ROLE_ADMIN_GERAL, ROLE_LABELS, ROLE_UBS_ADMIN, UBS_OPCOES
from app.routes import auth, pacientes, painel, producao, ubs, usuarios
from app.security import enforce_password_change, generate_csrf_token, has_admin_user, protect_csrf
from app.validators import formatar_cartao_sus, formatar_cpf, validar_cartao_sus, validar_cpf


def create_app(test_config: dict | None = None) -> Flask:
    """Application factory para o sistema ValidaAPS Mirador."""
    logging.basicConfig(level=logging.INFO)

    app = Flask(__name__, template_folder='templates', static_folder='static')
    app.config.update(build_config(test_config))

    db.init_app(app)
    app.before_request(protect_csrf)
    app.before_request(enforce_password_change)

    @app.context_processor
    def inject_user_context() -> dict:
        role = session.get('user_role', '')
        try:
            opcoes = db.listar_nomes_ubs(db.get_db(), apenas_ativas=True)
        except sqlite3.Error:
            opcoes = list(UBS_OPCOES)
        return {
            'logged_user': session.get('user_name'),
            'user_role': role,
            'user_ubs': session.get('user_ubs', ''),
            'is_admin': role == ROLE_ADMIN_GERAL,
            'is_admin_geral': role == ROLE_ADMIN_GERAL,
            'is_ubs_admin': role == ROLE_UBS_ADMIN,
            'role_label': ROLE_LABELS.get(role, ''),
            'admin_exists': has_admin_user(),
            'ubs_opcoes': opcoes,
            'must_change_password': bool(session.get('must_change_password', False)),
        }

    app.jinja_env.globals.update(
        validar_cpf=validar_cpf,
        validar_cartao_sus=validar_cartao_sus,
        formatar_cpf=formatar_cpf,
        formatar_cartao_sus=formatar_cartao_sus,
        csrf_token=generate_csrf_token,
    )

    app.register_blueprint(auth.bp)
    app.register_blueprint(painel.bp)
    app.register_blueprint(pacientes.bp)
    app.register_blueprint(producao.bp)
    app.register_blueprint(usuarios.bp)
    app.register_blueprint(ubs.bp)

    return app
