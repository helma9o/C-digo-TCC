import csv
from datetime import datetime
import io
import logging
import math
import sqlite3

from flask import Blueprint, Response, flash, redirect, render_template, request, session, url_for

from app.constants import ROLE_UBS_ADMIN, UBS_OPCOES
from app.db import get_db, listar_nomes_ubs, resolver_ubs_valida, table_exists
from app.security import login_required, ubs_admin_required
from app.validators import normalize_digits

bp = Blueprint('producao', __name__)
logger = logging.getLogger(__name__)


def _parse_positive_int(raw: str | None, default: int, max_value: int | None = None) -> int:
    try:
        value = int(raw or default)
    except (TypeError, ValueError):
        return default
    if value < 1:
        return 1
    if max_value is not None and value > max_value:
        return max_value
    return value


def _is_valid_date(date_str: str | None) -> bool:
    if not date_str:
        return False
    try:
        datetime.strptime(date_str, '%Y-%m-%d')
        return True
    except ValueError:
        return False


def _load_pacientes_options(conn: sqlite3.Connection, ubs: str) -> list:
    if not table_exists(conn.cursor(), 'pacientes'):
        return []
    return conn.execute(
        'SELECT id, nome, cpf, cartao_sus FROM pacientes WHERE ubs = ? ORDER BY nome',
        (ubs,),
    ).fetchall()


@bp.route('/producao')
@login_required
def listar_producao():
    q = (request.args.get('q') or '').strip()
    conn = get_db()
    if session.get('user_role') == ROLE_UBS_ADMIN:
        ubs_filter = session.get('user_ubs') or ''
    else:
        ubs_raw = (request.args.get('ubs') or '').strip()
        ubs_filter = resolver_ubs_valida(conn, ubs_raw, apenas_ativas=False) or ''

    data_inicio = (request.args.get('data_inicio') or '').strip()
    data_fim = (request.args.get('data_fim') or '').strip()
    per_page = _parse_positive_int(request.args.get('per_page'), default=20, max_value=100)
    page = _parse_positive_int(request.args.get('page'), default=1)

    registros = []
    total_registros = 0
    total_pages = 1
    ubs_lista = list(UBS_OPCOES)

    try:
        ubs_lista = listar_nomes_ubs(conn, apenas_ativas=False)
        if table_exists(conn.cursor(), 'producao'):
            where_clauses = []
            params: list = []

            if q:
                like_q = f'%{q}%'
                q_digits = normalize_digits(q)
                if q_digits:
                    like_digits = f'%{q_digits}%'
                    where_clauses.append(
                        '(p.servico LIKE ? OR COALESCE(p.ubs, "") LIKE ? OR COALESCE(p.observacao, "") LIKE ? '
                        'OR COALESCE(c.nome, "") LIKE ? OR COALESCE(c.cpf, "") LIKE ? '
                        'OR COALESCE(c.cartao_sus, "") LIKE ?)'
                    )
                    params.extend([like_q, like_q, like_q, like_q, like_digits, like_digits])
                else:
                    where_clauses.append(
                        '(p.servico LIKE ? OR COALESCE(p.ubs, "") LIKE ? '
                        'OR COALESCE(p.observacao, "") LIKE ? OR COALESCE(c.nome, "") LIKE ?)'
                    )
                    params.extend([like_q, like_q, like_q, like_q])

            if ubs_filter:
                where_clauses.append('p.ubs = ?')
                params.append(ubs_filter)

            if data_inicio:
                where_clauses.append('p.data_atendimento >= ?')
                params.append(data_inicio)

            if data_fim:
                where_clauses.append('p.data_atendimento <= ?')
                params.append(data_fim)

            where_sql = ('WHERE ' + ' AND '.join(where_clauses)) if where_clauses else ''

            total_registros = conn.execute(
                f'''
                SELECT COUNT(*)
                FROM producao p
                LEFT JOIN pacientes c ON p.paciente_id = c.id
                {where_sql}
                ''',
                params,
            ).fetchone()[0]

            total_pages = max(1, math.ceil(total_registros / per_page))
            if page > total_pages:
                page = total_pages
            offset = (page - 1) * per_page

            registros = conn.execute(
                f'''
                SELECT p.id, p.paciente_id, p.data_atendimento, p.servico, p.quantidade,
                       p.ubs, p.observacao, c.nome AS paciente_nome, c.cpf AS paciente_cpf
                FROM producao p
                LEFT JOIN pacientes c ON p.paciente_id = c.id
                {where_sql}
                ORDER BY p.data_atendimento DESC, p.id DESC
                LIMIT ? OFFSET ?
                ''',
                [*params, per_page, offset],
            ).fetchall()

    except sqlite3.Error:
        logger.exception('Erro ao listar produção.')
        flash('Erro ao carregar registros de produção.', 'error')

    return render_template(
        'producao.html',
        registros=registros,
        total_registros=total_registros,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        ubs_opcoes=ubs_lista,
        filtros={
            'q': q,
            'ubs': ubs_filter,
            'data_inicio': data_inicio,
            'data_fim': data_fim,
        },
    )


@bp.route('/producao/novo', methods=['GET'])
@ubs_admin_required
def producao_novo():
    user_ubs = session['user_ubs']
    conn = get_db()
    pacientes = _load_pacientes_options(conn, user_ubs)
    return render_template(
        'cadastrar_producao.html',
        pacientes=pacientes,
        ubs_opcoes=UBS_OPCOES,
        form_data={'ubs': user_ubs},
    )


@bp.route('/producao/novo', methods=['POST'])
@ubs_admin_required
def producao_novo_post():
    user_ubs = session['user_ubs']
    conn = get_db()
    pacientes = _load_pacientes_options(conn, user_ubs)

    paciente_id_raw = (request.form.get('paciente_id') or '').strip()
    data_atendimento = (request.form.get('data_atendimento') or '').strip()
    servico = (request.form.get('servico') or '').strip()
    quantidade_raw = (request.form.get('quantidade') or '').strip()
    observacao = (request.form.get('observacao') or '').strip() or None

    form_data = {
        'paciente_id': paciente_id_raw,
        'data_atendimento': data_atendimento,
        'servico': servico,
        'quantidade': quantidade_raw or '1',
        'ubs': user_ubs,
        'observacao': observacao or '',
    }

    try:
        paciente_id = int(paciente_id_raw)
    except ValueError:
        flash('Selecione um paciente válido.', 'error')
        return render_template('cadastrar_producao.html', pacientes=pacientes, ubs_opcoes=UBS_OPCOES, form_data=form_data)

    if not _is_valid_date(data_atendimento):
        flash('Informe uma data de atendimento válida (AAAA-MM-DD).', 'error')
        return render_template('cadastrar_producao.html', pacientes=pacientes, ubs_opcoes=UBS_OPCOES, form_data=form_data)

    if not servico:
        flash('Informe o serviço/procedimento realizado.', 'error')
        return render_template('cadastrar_producao.html', pacientes=pacientes, ubs_opcoes=UBS_OPCOES, form_data=form_data)

    try:
        quantidade = int(quantidade_raw)
    except ValueError:
        quantidade = 0
    if quantidade < 1:
        flash('A quantidade deve ser um número inteiro maior ou igual a 1.', 'error')
        return render_template('cadastrar_producao.html', pacientes=pacientes, ubs_opcoes=UBS_OPCOES, form_data=form_data)

    try:
        paciente = conn.execute(
            'SELECT id, ubs FROM pacientes WHERE id = ?',
            (paciente_id,),
        ).fetchone()
        if not paciente:
            flash('Paciente selecionado não encontrado.', 'error')
            return render_template('cadastrar_producao.html', pacientes=pacientes, ubs_opcoes=UBS_OPCOES, form_data=form_data)

        if paciente['ubs'] != user_ubs:
            flash('Acesso negado: este paciente pertence a outra UBS.', 'error')
            return render_template('cadastrar_producao.html', pacientes=pacientes, ubs_opcoes=UBS_OPCOES, form_data=form_data)

        duplicado = conn.execute(
            '''
            SELECT id FROM producao
            WHERE paciente_id = ? AND data_atendimento = ? AND LOWER(servico) = LOWER(?)
            LIMIT 1
            ''',
            (paciente_id, data_atendimento, servico),
        ).fetchone()
        if duplicado:
            flash('Já existe um registro de produção para este paciente, data e serviço.', 'error')
            return render_template('cadastrar_producao.html', pacientes=pacientes, ubs_opcoes=UBS_OPCOES, form_data=form_data)

        conn.execute(
            '''
            INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs, observacao)
            VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (paciente_id, data_atendimento, servico, quantidade, user_ubs, observacao),
        )
        conn.commit()
        flash('Registro de produção salvo com sucesso.', 'success')
        return redirect(url_for('producao.listar_producao'))

    except sqlite3.Error:
        logger.exception('Erro ao salvar registro de produção.')
        flash('Erro interno ao salvar registro de produção.', 'error')
        return render_template('cadastrar_producao.html', pacientes=pacientes, ubs_opcoes=UBS_OPCOES, form_data=form_data)


@bp.route('/producao/<int:producao_id>/excluir', methods=['POST'])
@ubs_admin_required
def producao_excluir(producao_id: int):
    user_ubs = session['user_ubs']
    try:
        conn = get_db()
        registro = conn.execute(
            'SELECT id, ubs FROM producao WHERE id = ?',
            (producao_id,),
        ).fetchone()
        if not registro:
            flash('Registro de produção não encontrado.', 'error')
            return redirect(url_for('producao.listar_producao'))

        if registro['ubs'] != user_ubs:
            flash('Acesso negado: este registro pertence a outra UBS.', 'error')
            return redirect(url_for('producao.listar_producao'))

        conn.execute('DELETE FROM producao WHERE id = ? AND ubs = ?', (producao_id, user_ubs))
        conn.commit()
        flash('Registro de produção excluído com sucesso.', 'success')
    except sqlite3.Error:
        logger.exception('Erro ao excluir produção id=%s.', producao_id)
        flash('Erro ao excluir registro de produção.', 'error')

    return redirect(url_for('producao.listar_producao'))


@bp.route('/producao/modelo-csv')
@login_required
def modelo_csv():
    ubs_exemplo = session.get('user_ubs') or UBS_OPCOES[0]
    output = io.StringIO()
    writer = csv.writer(output, delimiter=';', lineterminator='\n')
    writer.writerow(['cpf', 'cartao_sus', 'data_atendimento', 'servico', 'quantidade', 'ubs', 'observacao'])
    writer.writerow([
        '52998224725',
        '',
        '2026-12-01',
        'Consulta Médica em Atenção Básica',
        '1',
        ubs_exemplo,
        'Exemplo de linha para importação',
    ])
    conteudo = '\ufeff' + output.getvalue()
    return Response(
        conteudo.encode('utf-8'),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename="modelo_producao.csv"'},
    )


def _decode_csv_bytes(raw_bytes: bytes) -> str:
    try:
        return raw_bytes.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw_bytes.decode('latin-1')


def _detect_delimiter(text: str) -> str:
    first_line = ''
    for line in text.splitlines():
        if line.strip():
            first_line = line
            break
    return ';' if first_line.count(';') >= first_line.count(',') else ','


@bp.route('/producao/importar', methods=['GET'])
@ubs_admin_required
def producao_importar():
    return render_template('importar_producao.html', relatorio=None, ubs_opcoes=UBS_OPCOES)


@bp.route('/producao/importar', methods=['POST'])
@ubs_admin_required
def producao_importar_post():
    user_ubs = session['user_ubs']
    arquivo = request.files.get('arquivo')
    if not arquivo or not arquivo.filename:
        flash('Selecione um arquivo CSV para importar.', 'error')
        return render_template('importar_producao.html', relatorio=None, ubs_opcoes=UBS_OPCOES)

    raw_bytes = arquivo.read()
    if not raw_bytes:
        flash('O arquivo CSV enviado está vazio.', 'error')
        return render_template('importar_producao.html', relatorio=None, ubs_opcoes=UBS_OPCOES)

    text = _decode_csv_bytes(raw_bytes)
    delimiter = _detect_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)

    try:
        header_row = next(reader)
    except StopIteration:
        flash('O arquivo CSV não possui cabeçalho.', 'error')
        return render_template('importar_producao.html', relatorio=None, ubs_opcoes=UBS_OPCOES)

    headers = [col.strip().lower() for col in header_row]
    header_index = {name: idx for idx, name in enumerate(headers) if name}

    if 'data_atendimento' not in header_index or 'servico' not in header_index:
        flash('Cabeçalho inválido: as colunas "data_atendimento" e "servico" são obrigatórias.', 'error')
        return render_template('importar_producao.html', relatorio=None, ubs_opcoes=UBS_OPCOES)

    if not any(col in header_index for col in ('cpf', 'cartao_sus', 'paciente_id')):
        flash(
            'Cabeçalho inválido: informe pelo menos uma coluna de identificação ("cpf", "cartao_sus" ou "paciente_id").',
            'error',
        )
        return render_template('importar_producao.html', relatorio=None, ubs_opcoes=UBS_OPCOES)

    conn = get_db()
    pacientes_rows = conn.execute(
        'SELECT id, cpf, cartao_sus FROM pacientes WHERE ubs = ?',
        (user_ubs,),
    ).fetchall()
    by_id = {row['id']: row['id'] for row in pacientes_rows}
    by_cpf = {normalize_digits(row['cpf']): row['id'] for row in pacientes_rows if normalize_digits(row['cpf'])}
    by_sus = {normalize_digits(row['cartao_sus']): row['id'] for row in pacientes_rows if normalize_digits(row['cartao_sus'])}

    existing_keys = {
        (row['paciente_id'], row['data_atendimento'], row['servico'].lower())
        for row in conn.execute('SELECT paciente_id, data_atendimento, servico FROM producao').fetchall()
    }

    total_lidas = 0
    importadas = 0
    erros: list[dict] = []
    linhas_para_inserir: list[tuple] = []

    def _cell(row: list[str], col: str) -> str:
        idx = header_index.get(col)
        if idx is None or idx >= len(row):
            return ''
        return row[idx].strip()

    for line_number, row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in row):
            continue
        total_lidas += 1

        ubs_raw = _cell(row, 'ubs')
        if ubs_raw:
            ubs_csv = resolver_ubs_valida(conn, ubs_raw, apenas_ativas=False)
            if ubs_csv is None:
                erros.append({'linha': line_number, 'motivo': f'UBS não reconhecida ({ubs_raw}).'})
                continue
            if ubs_csv != user_ubs:
                erros.append({
                    'linha': line_number,
                    'motivo': f'Linha pertence à {ubs_csv}, diferente do seu workspace ({user_ubs}).',
                })
                continue

        paciente_id = None
        pid_raw = _cell(row, 'paciente_id')
        cpf_raw = normalize_digits(_cell(row, 'cpf'))
        sus_raw = normalize_digits(_cell(row, 'cartao_sus'))

        if pid_raw:
            try:
                pid_int = int(pid_raw)
                paciente_id = by_id.get(pid_int)
            except ValueError:
                paciente_id = None
        if paciente_id is None and cpf_raw:
            paciente_id = by_cpf.get(cpf_raw)
        if paciente_id is None and sus_raw:
            paciente_id = by_sus.get(sus_raw)

        if paciente_id is None:
            erros.append({
                'linha': line_number,
                'motivo': f'Paciente não encontrado no workspace {user_ubs} por CPF, Cartão SUS ou ID.',
            })
            continue

        data_atendimento = _cell(row, 'data_atendimento')
        if not _is_valid_date(data_atendimento):
            erros.append({'linha': line_number, 'motivo': f'Data inválida ({data_atendimento or "vazia"}). Use AAAA-MM-DD.'})
            continue

        servico = _cell(row, 'servico')
        if not servico:
            erros.append({'linha': line_number, 'motivo': 'Serviço não informado.'})
            continue

        qtd_raw = _cell(row, 'quantidade') or '1'
        try:
            quantidade = int(qtd_raw)
        except ValueError:
            quantidade = 0
        if quantidade < 1:
            erros.append({'linha': line_number, 'motivo': f'Quantidade inválida ({qtd_raw}).'})
            continue

        observacao = _cell(row, 'observacao') or None

        chave = (paciente_id, data_atendimento, servico.lower())
        if chave in existing_keys:
            erros.append({
                'linha': line_number,
                'motivo': f'Registro duplicado para paciente {paciente_id} em {data_atendimento} ({servico}).',
            })
            continue

        existing_keys.add(chave)
        linhas_para_inserir.append((paciente_id, data_atendimento, servico, quantidade, user_ubs, observacao))
        importadas += 1

    try:
        if linhas_para_inserir:
            conn.executemany(
                '''
                INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs, observacao)
                VALUES (?, ?, ?, ?, ?, ?)
                ''',
                linhas_para_inserir,
            )
            conn.commit()
    except sqlite3.Error:
        logger.exception('Erro ao importar linhas de produção via CSV.')
        flash('Erro ao gravar os dados importados no banco.', 'error')
        return render_template('importar_producao.html', relatorio=None, ubs_opcoes=UBS_OPCOES)

    relatorio = {
        'total_lidas': total_lidas,
        'importadas': importadas,
        'ignoradas': len(erros),
        'erros': erros,
    }
    if importadas > 0:
        flash(f'Importação concluída: {importadas} registro(s) importado(s).', 'success')
    else:
        flash('Nenhum registro válido foi importado. Verifique os erros abaixo.', 'warning')

    return render_template('importar_producao.html', relatorio=relatorio, ubs_opcoes=UBS_OPCOES)
