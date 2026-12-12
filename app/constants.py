UBS_OPCOES = (
    'UBS PASTORA SIQUEIRA',
    'UBS MARIA JOSÉ DE CARVALHO',
    'UBS POV IBIPIRA',
    'UBS JOSÉ MATIAS',
    'UBS MAURICIO CABRAL',
)

ROLE_ADMIN_GERAL = 'admin_geral'
ROLE_UBS_ADMIN = 'ubs_admin'
ALLOWED_ROLES = {ROLE_ADMIN_GERAL, ROLE_UBS_ADMIN}

ROLE_LABELS = {
    ROLE_ADMIN_GERAL: 'Administrador Geral',
    ROLE_UBS_ADMIN: 'Administrador de UBS',
}

_UBS_MAP = {' '.join(nome.split()).upper(): nome for nome in UBS_OPCOES}


def normalizar_ubs(raw: str | None) -> str | None:
    """Normaliza o nome da UBS para uma das unidades oficiais cadastradas."""
    if not raw:
        return None
    chave = ' '.join(raw.split()).upper()
    return _UBS_MAP.get(chave)
