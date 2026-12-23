import sqlite3

from app.constants import UBS_OPCOES
from app.db import table_exists
from app.validators import formatar_cartao_sus, formatar_cpf, validar_cartao_sus, validar_cpf

CSV_FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


def sanitize_csv_cell(value: object) -> str:
    """Neutraliza possíveis fórmulas em células CSV para evitar CSV injection no Excel."""
    text = '' if value is None else str(value)
    if text.startswith(CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _collect_resumo_ubs(conn: sqlite3.Connection) -> list[dict]:
    """Calcula resumo de pacientes, produções e inconsistências para cada UBS cadastrada."""
    cursor = conn.cursor()
    has_pacientes = table_exists(cursor, 'pacientes')
    has_producao = table_exists(cursor, 'producao')

    if table_exists(cursor, 'ubs'):
        ubs_rows = cursor.execute(
            'SELECT nome, endereco, ativo FROM ubs ORDER BY nome'
        ).fetchall()
        unidades = [
            {'nome': r['nome'], 'endereco': r['endereco'] or '', 'ativo': bool(r['ativo'])}
            for r in ubs_rows
        ]
    else:
        unidades = [{'nome': nome, 'endereco': '', 'ativo': True} for nome in UBS_OPCOES]

    resumo = []
    for unidade in unidades:
        ubs = unidade['nome']
        tot_pac = 0
        inv_pac = 0
        tot_prod = 0
        inc_prod = 0

        if has_pacientes:
            rows = cursor.execute(
                'SELECT cpf, cartao_sus FROM pacientes WHERE ubs = ?',
                (ubs,),
            ).fetchall()
            tot_pac = len(rows)
            inv_pac = sum(
                1 for r in rows if (not validar_cpf(r['cpf']) or not validar_cartao_sus(r['cartao_sus']))
            )

        if has_producao:
            tot_prod = cursor.execute(
                'SELECT COUNT(*) FROM producao WHERE ubs = ?',
                (ubs,),
            ).fetchone()[0]

            orfaos = cursor.execute(
                '''
                SELECT COUNT(*)
                FROM producao p
                LEFT JOIN pacientes c ON p.paciente_id = c.id
                WHERE c.id IS NULL AND p.ubs = ?
                ''',
                (ubs,),
            ).fetchone()[0]

            repetidos = cursor.execute(
                '''
                SELECT COUNT(*) FROM (
                    SELECT 1 FROM producao
                    WHERE ubs = ?
                    GROUP BY paciente_id, data_atendimento, servico
                    HAVING COUNT(*) > 1
                )
                ''',
                (ubs,),
            ).fetchone()[0]

            qtd_inv = cursor.execute(
                'SELECT COUNT(*) FROM producao WHERE quantidade <= 0 AND ubs = ?',
                (ubs,),
            ).fetchone()[0]

            inc_prod = orfaos + repetidos + qtd_inv

        resumo.append({
            'ubs': ubs,
            'endereco': unidade['endereco'],
            'ativo': unidade['ativo'],
            'total_pacientes': tot_pac,
            'invalidos_pacientes': inv_pac,
            'total_producao': tot_prod,
            'inconsistencias_producao': inc_prod,
        })

    return resumo


def coletar_auditoria(
    conn: sqlite3.Connection,
    ubs_filter: str | None = None,
    include_resumo: bool = False,
) -> dict:
    """Coleta pacientes, duplicidades, inconsistências de produção e linhas para exportação.

    Quando ``ubs_filter`` é informado, restringe todos os cálculos e listas ao workspace da UBS.
    """
    cursor = conn.cursor()

    pacientes = []
    invalid_cpfs = []
    invalid_sus = []
    duplicate_cpfs = []
    duplicate_sus = []
    duplicate_cpfs_total = 0
    duplicate_sus_total = 0
    duplicate_cpfs_excess = 0
    duplicate_sus_excess = 0
    inconsistencias_producao = []
    export_rows = []
    total_pacientes = 0
    total_producao = 0

    if table_exists(cursor, 'pacientes'):
        if ubs_filter:
            rows = cursor.execute(
                'SELECT id, nome, cpf, cartao_sus, data_nascimento, status, ubs FROM pacientes WHERE ubs = ? ORDER BY nome',
                (ubs_filter,),
            ).fetchall()
            duplicate_cpfs = cursor.execute(
                "SELECT cpf, COUNT(*) AS qtd FROM pacientes WHERE cpf != '' AND ubs = ? GROUP BY cpf HAVING COUNT(*) > 1",
                (ubs_filter,),
            ).fetchall()
            duplicate_sus = cursor.execute(
                "SELECT cartao_sus, COUNT(*) AS qtd FROM pacientes WHERE cartao_sus != '' AND ubs = ? GROUP BY cartao_sus HAVING COUNT(*) > 1",
                (ubs_filter,),
            ).fetchall()
        else:
            rows = cursor.execute(
                'SELECT id, nome, cpf, cartao_sus, data_nascimento, status, ubs FROM pacientes ORDER BY nome'
            ).fetchall()
            duplicate_cpfs = cursor.execute(
                "SELECT cpf, COUNT(*) AS qtd FROM pacientes WHERE cpf != '' GROUP BY cpf HAVING COUNT(*) > 1"
            ).fetchall()
            duplicate_sus = cursor.execute(
                "SELECT cartao_sus, COUNT(*) AS qtd FROM pacientes WHERE cartao_sus != '' GROUP BY cartao_sus HAVING COUNT(*) > 1"
            ).fetchall()

        total_pacientes = len(rows)
        duplicate_cpfs_set = {row['cpf'] for row in duplicate_cpfs}
        duplicate_sus_set = {row['cartao_sus'] for row in duplicate_sus}

        duplicate_cpfs_total = sum(row['qtd'] for row in duplicate_cpfs)
        duplicate_sus_total = sum(row['qtd'] for row in duplicate_sus)
        duplicate_cpfs_excess = sum(row['qtd'] - 1 for row in duplicate_cpfs)
        duplicate_sus_excess = sum(row['qtd'] - 1 for row in duplicate_sus)

        for row in rows:
            cpf_valido = validar_cpf(row['cpf'])
            sus_valido = validar_cartao_sus(row['cartao_sus'])
            duplicado = (row['cpf'] in duplicate_cpfs_set) or (row['cartao_sus'] in duplicate_sus_set)
            paciente_info = {
                'id': row['id'],
                'nome': row['nome'],
                'cpf': row['cpf'],
                'cartao_sus': row['cartao_sus'],
                'data_nascimento': row['data_nascimento'],
                'status': row['status'],
                'ubs': row['ubs'] or '',
                'cpf_valido': cpf_valido,
                'sus_valido': sus_valido,
                'valido': cpf_valido and sus_valido,
                'duplicado': duplicado,
            }
            pacientes.append(paciente_info)

            if not cpf_valido:
                invalid_cpfs.append(paciente_info)
                export_rows.append({
                    'tipo': 'CPF Inválido',
                    'ubs': row['ubs'] or '',
                    'referencia_id': row['id'],
                    'nome_paciente': row['nome'],
                    'documento': formatar_cpf(row['cpf']),
                    'detalhes': 'CPF reprovado na validação de dígitos verificadores.',
                })

            if not sus_valido:
                invalid_sus.append(paciente_info)
                export_rows.append({
                    'tipo': 'Cartão SUS Inválido',
                    'ubs': row['ubs'] or '',
                    'referencia_id': row['id'],
                    'nome_paciente': row['nome'],
                    'documento': formatar_cartao_sus(row['cartao_sus']),
                    'detalhes': 'Cartão SUS fora do padrão oficial CNS (15 dígitos).',
                })

        for item in duplicate_cpfs:
            export_rows.append({
                'tipo': 'CPF Duplicado',
                'ubs': ubs_filter or '',
                'referencia_id': '',
                'nome_paciente': '',
                'documento': formatar_cpf(item['cpf']),
                'detalhes': f'CPF aparece em {item["qtd"]} registros de pacientes.',
            })

        for item in duplicate_sus:
            export_rows.append({
                'tipo': 'Cartão SUS Duplicado',
                'ubs': ubs_filter or '',
                'referencia_id': '',
                'nome_paciente': '',
                'documento': formatar_cartao_sus(item['cartao_sus']),
                'detalhes': f'Cartão SUS aparece em {item["qtd"]} registros de pacientes.',
            })

    if table_exists(cursor, 'producao'):
        prod_where = 'WHERE ubs = ?' if ubs_filter else ''
        prod_params = (ubs_filter,) if ubs_filter else ()

        total_producao = cursor.execute(
            f'SELECT COUNT(*) FROM producao {prod_where}',
            prod_params,
        ).fetchone()[0]

        orfaos_where = 'WHERE c.id IS NULL' + (' AND p.ubs = ?' if ubs_filter else '')
        orfaos = cursor.execute(
            f'''
            SELECT p.id, p.paciente_id, p.data_atendimento, p.servico, p.ubs
            FROM producao p
            LEFT JOIN pacientes c ON p.paciente_id = c.id
            {orfaos_where}
            ''',
            prod_params,
        ).fetchall()
        for row in orfaos:
            msg = f'Produção {row["id"]} sem paciente válido (paciente_id={row["paciente_id"]})'
            inconsistencias_producao.append(msg)
            export_rows.append({
                'tipo': 'Produção Órfã',
                'ubs': row['ubs'] or '',
                'referencia_id': row['id'],
                'nome_paciente': '',
                'documento': f'paciente_id={row["paciente_id"]}',
                'detalhes': f'Atendimento em {row["data_atendimento"]} ({row["servico"]}) sem paciente válido.',
            })

        repetidos = cursor.execute(
            f'''
            SELECT paciente_id, data_atendimento, servico, MAX(ubs) AS ubs, COUNT(*) AS qtd
            FROM producao
            {prod_where}
            GROUP BY paciente_id, data_atendimento, servico
            HAVING COUNT(*) > 1
            ''',
            prod_params,
        ).fetchall()
        for row in repetidos:
            msg = (
                f'Produção duplicada para paciente {row["paciente_id"]} em {row["data_atendimento"]} '
                f'serviço "{row["servico"]}" ({row["qtd"]} registros)'
            )
            inconsistencias_producao.append(msg)
            export_rows.append({
                'tipo': 'Produção Duplicada',
                'ubs': row['ubs'] or '',
                'referencia_id': row['paciente_id'],
                'nome_paciente': '',
                'documento': f'paciente_id={row["paciente_id"]}',
                'detalhes': msg,
            })

        qtd_where = 'WHERE p.quantidade <= 0' + (' AND p.ubs = ?' if ubs_filter else '')
        registros_invalidos = cursor.execute(
            f'''
            SELECT p.id, p.paciente_id, p.quantidade, p.data_atendimento, p.servico, p.ubs, c.nome AS paciente_nome
            FROM producao p
            LEFT JOIN pacientes c ON p.paciente_id = c.id
            {qtd_where}
            ''',
            prod_params,
        ).fetchall()
        for row in registros_invalidos:
            msg = f'Produção {row["id"]} com quantidade inválida ({row["quantidade"]})'
            inconsistencias_producao.append(msg)
            export_rows.append({
                'tipo': 'Produção Quantidade Inválida',
                'ubs': row['ubs'] or '',
                'referencia_id': row['id'],
                'nome_paciente': row['paciente_nome'] or '',
                'documento': f'paciente_id={row["paciente_id"]}',
                'detalhes': f'{msg} em {row["data_atendimento"]} ({row["servico"]}).',
            })

    resumo_ubs = _collect_resumo_ubs(conn) if (include_resumo or not ubs_filter) else []

    return {
        'pacientes': pacientes,
        'invalid_cpfs': invalid_cpfs,
        'invalid_sus': invalid_sus,
        'duplicate_cpfs': duplicate_cpfs,
        'duplicate_sus': duplicate_sus,
        'duplicate_cpfs_total': duplicate_cpfs_total,
        'duplicate_sus_total': duplicate_sus_total,
        'duplicate_cpfs_excess': duplicate_cpfs_excess,
        'duplicate_sus_excess': duplicate_sus_excess,
        'inconsistencias_producao': inconsistencias_producao,
        'export_rows': export_rows,
        'total_pacientes': total_pacientes,
        'total_producao': total_producao,
        'resumo_ubs': resumo_ubs,
    }
