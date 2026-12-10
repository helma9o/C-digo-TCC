import sqlite3

from app.db import table_exists
from app.validators import formatar_cartao_sus, formatar_cpf, validar_cartao_sus, validar_cpf

CSV_FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


def sanitize_csv_cell(value: object) -> str:
    """Neutraliza possíveis fórmulas em células CSV para evitar CSV injection no Excel."""
    text = '' if value is None else str(value)
    if text.startswith(CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def coletar_auditoria(conn: sqlite3.Connection) -> dict:
    """Coleta pacientes, duplicidades, inconsistências de produção e linhas para exportação."""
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
        cursor.execute('SELECT id, nome, cpf, cartao_sus, data_nascimento, status FROM pacientes ORDER BY nome')
        rows = cursor.fetchall()
        total_pacientes = len(rows)

        cursor.execute(
            "SELECT cpf, COUNT(*) AS qtd FROM pacientes WHERE cpf != '' GROUP BY cpf HAVING COUNT(*) > 1"
        )
        duplicate_cpfs = cursor.fetchall()
        cursor.execute(
            "SELECT cartao_sus, COUNT(*) AS qtd FROM pacientes WHERE cartao_sus != '' GROUP BY cartao_sus HAVING COUNT(*) > 1"
        )
        duplicate_sus = cursor.fetchall()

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
                    'referencia_id': row['id'],
                    'nome_paciente': row['nome'],
                    'documento': formatar_cpf(row['cpf']),
                    'detalhes': 'CPF reprovado na validação de dígitos verificadores.',
                })

            if not sus_valido:
                invalid_sus.append(paciente_info)
                export_rows.append({
                    'tipo': 'Cartão SUS Inválido',
                    'referencia_id': row['id'],
                    'nome_paciente': row['nome'],
                    'documento': formatar_cartao_sus(row['cartao_sus']),
                    'detalhes': 'Cartão SUS fora do padrão oficial CNS (15 dígitos).',
                })

        for item in duplicate_cpfs:
            export_rows.append({
                'tipo': 'CPF Duplicado',
                'referencia_id': '',
                'nome_paciente': '',
                'documento': formatar_cpf(item['cpf']),
                'detalhes': f'CPF aparece em {item["qtd"]} registros de pacientes.',
            })

        for item in duplicate_sus:
            export_rows.append({
                'tipo': 'Cartão SUS Duplicado',
                'referencia_id': '',
                'nome_paciente': '',
                'documento': formatar_cartao_sus(item['cartao_sus']),
                'detalhes': f'Cartão SUS aparece em {item["qtd"]} registros de pacientes.',
            })

    if table_exists(cursor, 'producao'):
        total_producao = cursor.execute('SELECT COUNT(*) FROM producao').fetchone()[0]

        cursor.execute('''
            SELECT p.id, p.paciente_id, p.data_atendimento, p.servico
            FROM producao p
            LEFT JOIN pacientes c ON p.paciente_id = c.id
            WHERE c.id IS NULL
        ''')
        orfaos = cursor.fetchall()
        for row in orfaos:
            msg = f'Produção {row["id"]} sem paciente válido (paciente_id={row["paciente_id"]})'
            inconsistencias_producao.append(msg)
            export_rows.append({
                'tipo': 'Produção Órfã',
                'referencia_id': row['id'],
                'nome_paciente': '',
                'documento': f'paciente_id={row["paciente_id"]}',
                'detalhes': f'Atendimento em {row["data_atendimento"]} ({row["servico"]}) sem paciente válido.',
            })

        cursor.execute('''
            SELECT paciente_id, data_atendimento, servico, COUNT(*) AS qtd
            FROM producao
            GROUP BY paciente_id, data_atendimento, servico
            HAVING COUNT(*) > 1
        ''')
        repetidos = cursor.fetchall()
        for row in repetidos:
            msg = (
                f'Produção duplicada para paciente {row["paciente_id"]} em {row["data_atendimento"]} '
                f'serviço "{row["servico"]}" ({row["qtd"]} registros)'
            )
            inconsistencias_producao.append(msg)
            export_rows.append({
                'tipo': 'Produção Duplicada',
                'referencia_id': row['paciente_id'],
                'nome_paciente': '',
                'documento': f'paciente_id={row["paciente_id"]}',
                'detalhes': msg,
            })

        cursor.execute('''
            SELECT p.id, p.paciente_id, p.quantidade, p.data_atendimento, p.servico, c.nome AS paciente_nome
            FROM producao p
            LEFT JOIN pacientes c ON p.paciente_id = c.id
            WHERE p.quantidade <= 0
        ''')
        registros_invalidos = cursor.fetchall()
        for row in registros_invalidos:
            msg = f'Produção {row["id"]} com quantidade inválida ({row["quantidade"]})'
            inconsistencias_producao.append(msg)
            export_rows.append({
                'tipo': 'Produção Quantidade Inválida',
                'referencia_id': row['id'],
                'nome_paciente': row['paciente_nome'] or '',
                'documento': f'paciente_id={row["paciente_id"]}',
                'detalhes': f'{msg} em {row["data_atendimento"]} ({row["servico"]}).',
            })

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
    }
