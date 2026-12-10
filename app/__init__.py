import logging

from flask import Flask, session

from app import db
from app.config import build_config
from app.routes import auth, pacientes, painel, producao
from app.security import generate_csrf_token, has_admin_user, protect_csrf
from app.validators import formatar_cartao_sus, formatar_cpf, validar_cartao_sus, validar_cpf


def create_app(test_config: dict | None = None) -> Flask:
    """Application factory para o sistema DIGISUS Mirador."""
    logging.basicConfig(level=logging.INFO)

    app = Flask(__name__, template_folder='templates', static_folder='static')
    app.config.update(build_config(test_config))

    db.init_app(app)
    app.before_request(protect_csrf)

    @app.context_processor
    def inject_user_context() -> dict:
        return {
            'logged_user': session.get('user_name'),
            'is_admin': bool(session.get('is_admin', False)),
            'admin_exists': has_admin_user(),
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

    return app
