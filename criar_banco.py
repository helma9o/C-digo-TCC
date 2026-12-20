import os
from pathlib import Path

from app.db import init_db

# Caminho do banco de dados (alinhado com app/config.py)
DB_PATH = Path(os.environ.get('VALIDAAPS_DB_PATH') or os.environ.get('DIGISUS_DB_PATH') or str(Path(__file__).resolve().parent / 'banco.db'))


def criar_banco(db_path: Path | str = DB_PATH) -> None:
    """Cria ou atualiza o banco de dados SQLite do ValidaAPS Mirador."""
    resolved = init_db(db_path)
    print(f'Banco de dados criado/atualizado com sucesso em: {resolved}')


if __name__ == '__main__':
    criar_banco()
