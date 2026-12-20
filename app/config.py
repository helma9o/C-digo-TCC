import logging
import os
from pathlib import Path
import secrets

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / 'banco.db'

logger = logging.getLogger(__name__)


def build_config(test_config: dict | None = None) -> dict:
    """Constrói o dicionário de configuração da aplicação a partir do ambiente."""
    secret_key = os.environ.get('FLASK_SECRET_KEY')
    if not secret_key and not (test_config and 'SECRET_KEY' in test_config):
        secret_key = secrets.token_hex(32)
        logger.warning(
            'FLASK_SECRET_KEY não definida; usando chave temporária para esta execução. '
            'Defina FLASK_SECRET_KEY no ambiente para manter sessões entre reinicializações.'
        )

    config = {
        'SECRET_KEY': secret_key,
        'DB_PATH': str(Path(os.environ.get('VALIDAAPS_DB_PATH') or os.environ.get('DIGISUS_DB_PATH') or str(DEFAULT_DB_PATH))),
        'SESSION_COOKIE_HTTPONLY': True,
        'SESSION_COOKIE_SAMESITE': 'Lax',
        'SESSION_COOKIE_SECURE': os.environ.get('FLASK_SESSION_COOKIE_SECURE', '0') == '1',
        'CSRF_ENABLED': True,
        'MAX_CONTENT_LENGTH': 5 * 1024 * 1024,
    }

    if test_config:
        config.update(test_config)

    return config
