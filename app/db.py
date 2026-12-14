from pathlib import Path
import sqlite3

from flask import current_app, g

from app.constants import UBS_OPCOES, normalizar_ubs


def get_db() -> sqlite3.Connection:
    """Retorna a conexão SQLite da requisição atual com foreign keys ativadas."""
    if 'db' not in g:
        conn = sqlite3.connect(current_app.config['DB_PATH'])
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys = ON')
        g.db = conn
    return g.db


def close_db(exception=None) -> None:
    """Fecha a conexão SQLite ao final da requisição."""
    db = g.pop('db', None)
    if db is not None:
        db.close()


def table_exists(cursor: sqlite3.Cursor, name: str) -> bool:
    """Verifica se uma tabela existe no banco SQLite."""
    try:
        cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (name,))
        return cursor.fetchone() is not None
    except sqlite3.Error:
        return False


def listar_ubs(conn: sqlite3.Connection, apenas_ativas: bool = True) -> list:
    """Lista as UBS cadastradas no banco ordenadas por nome."""
    cursor = conn.cursor()
    if not table_exists(cursor, 'ubs'):
        return []
    where_sql = 'WHERE ativo = 1' if apenas_ativas else ''
    return cursor.execute(
        f'SELECT id, nome, endereco, ativo, data_criacao FROM ubs {where_sql} ORDER BY nome'
    ).fetchall()


def listar_nomes_ubs(conn: sqlite3.Connection, apenas_ativas: bool = True) -> list[str]:
    """Retorna os nomes das UBS cadastradas, com fallback seguro para as unidades padrão."""
    cursor = conn.cursor()
    if not table_exists(cursor, 'ubs'):
        return list(UBS_OPCOES)
    rows = listar_ubs(conn, apenas_ativas=apenas_ativas)
    return [row['nome'] for row in rows]


def resolver_ubs_valida(
    conn: sqlite3.Connection,
    raw: str | None,
    apenas_ativas: bool = False,
) -> str | None:
    """Resolve um nome de UBS contra a tabela `ubs` (case/espaços normalizados)."""
    if not raw:
        return None
    chave = ' '.join(raw.split()).upper()
    if not chave:
        return None

    cursor = conn.cursor()
    if not table_exists(cursor, 'ubs'):
        return normalizar_ubs(chave)

    where_sql = 'WHERE UPPER(nome) = ?' + (' AND ativo = 1' if apenas_ativas else '')
    row = cursor.execute(f'SELECT nome FROM ubs {where_sql} LIMIT 1', (chave,)).fetchone()
    return row['nome'] if row else None


def init_db(db_path: Path | str) -> Path:
    """Cria ou atualiza o schema SQLite com tabelas, colunas de workspace e índices."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        cursor = conn.cursor()
        cursor.execute('PRAGMA foreign_keys = ON')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS ubs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT UNIQUE NOT NULL,
                endereco TEXT NOT NULL DEFAULT '',
                ativo INTEGER NOT NULL DEFAULT 1,
                data_criacao TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                senha TEXT NOT NULL DEFAULT '',
                data_criacao TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_admin INTEGER NOT NULL DEFAULT 0,
                role TEXT NOT NULL DEFAULT 'ubs_admin',
                ubs TEXT NOT NULL DEFAULT '',
                ativo INTEGER NOT NULL DEFAULT 1,
                deve_alterar_senha INTEGER NOT NULL DEFAULT 0,
                solicitou_redefinicao INTEGER NOT NULL DEFAULT 0
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS pacientes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                cpf TEXT NOT NULL,
                cartao_sus TEXT NOT NULL,
                data_nascimento TEXT,
                status TEXT NOT NULL DEFAULT 'Ativo',
                ubs TEXT NOT NULL DEFAULT '',
                data_criacao TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS producao (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paciente_id INTEGER NOT NULL,
                data_atendimento TEXT NOT NULL,
                servico TEXT NOT NULL,
                quantidade INTEGER NOT NULL DEFAULT 1,
                valor REAL NOT NULL DEFAULT 0,
                ubs TEXT NOT NULL DEFAULT '',
                observacao TEXT,
                FOREIGN KEY(paciente_id) REFERENCES pacientes(id)
            )
        ''')

        # Semeia as 5 UBSs iniciais de Mirador sem sobrescrever edições existentes
        for ubs_nome in UBS_OPCOES:
            cursor.execute(
                'INSERT OR IGNORE INTO ubs (nome, endereco, ativo) VALUES (?, ?, 1)',
                (ubs_nome, ''),
            )

        # Migrações idempotentes para bancos existentes
        cursor.execute('PRAGMA table_info(usuarios)')
        colunas_usuarios = [row[1] for row in cursor.fetchall()]
        if 'senha' not in colunas_usuarios:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN senha TEXT NOT NULL DEFAULT ''")
        if 'is_admin' not in colunas_usuarios:
            cursor.execute('ALTER TABLE usuarios ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0')
        if 'role' not in colunas_usuarios:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN role TEXT NOT NULL DEFAULT 'ubs_admin'")
            cursor.execute("UPDATE usuarios SET role = 'admin_geral' WHERE is_admin = 1")
        if 'ubs' not in colunas_usuarios:
            cursor.execute("ALTER TABLE usuarios ADD COLUMN ubs TEXT NOT NULL DEFAULT ''")
        if 'ativo' not in colunas_usuarios:
            cursor.execute('ALTER TABLE usuarios ADD COLUMN ativo INTEGER NOT NULL DEFAULT 1')
        if 'deve_alterar_senha' not in colunas_usuarios:
            cursor.execute('ALTER TABLE usuarios ADD COLUMN deve_alterar_senha INTEGER NOT NULL DEFAULT 0')
        if 'solicitou_redefinicao' not in colunas_usuarios:
            cursor.execute('ALTER TABLE usuarios ADD COLUMN solicitou_redefinicao INTEGER NOT NULL DEFAULT 0')

        cursor.execute('PRAGMA table_info(pacientes)')
        colunas_pacientes = [row[1] for row in cursor.fetchall()]
        if 'ubs' not in colunas_pacientes:
            cursor.execute("ALTER TABLE pacientes ADD COLUMN ubs TEXT NOT NULL DEFAULT ''")

        cursor.execute('PRAGMA table_info(producao)')
        colunas_producao = [row[1] for row in cursor.fetchall()]
        if 'ubs' not in colunas_producao:
            cursor.execute("ALTER TABLE producao ADD COLUMN ubs TEXT NOT NULL DEFAULT ''")

        cursor.execute('CREATE INDEX IF NOT EXISTS idx_pacientes_cpf ON pacientes(cpf)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_pacientes_cartao_sus ON pacientes(cartao_sus)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_pacientes_ubs ON pacientes(ubs)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_producao_paciente ON producao(paciente_id, data_atendimento)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_producao_ubs ON producao(ubs)')

        conn.commit()
    finally:
        conn.close()

    return db_path


def init_app(app) -> None:
    """Registra o encerramento automático da conexão no contexto do app Flask."""
    app.teardown_appcontext(close_db)
