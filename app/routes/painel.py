import csv
import io
import logging
import math
import sqlite3

from flask import Blueprint, Response, flash, jsonify, render_template, request, session

from app.audit import coletar_auditoria, sanitize_csv_cell
from app.constants import ROLE_ADMIN_GERAL, ROLE_UBS_ADMIN
from app.db import get_db, resolver_ubs_valida, table_exists
from app.security import login_required
from app.validators import normalize_digits

bp = Blueprint('painel', __name__)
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


def _resolve_ubs_scope() -> str | None:
    """Define o escopo de UBS: operadores ficam presos à própria UBS; Admin Geral pode filtrar."""
    if session.get('user_role') == ROLE_UBS_ADMIN:
        return session.get('user_ubs') or None
    return resolver_ubs_valida(get_db(), request.args.get('ubs'), apenas_ativas=False)


def _filtrar_pacientes(pacientes: list[dict], q: str, status_filter: str, validacao_filter: str) -> list[dict]:
    q_lower = q.lower()
    q_digits = normalize_digits(q)
    resultado = []

    for paciente in pacientes:
        if status_filter and paciente['status'] != status_filter:
            continue

        if validacao_filter == 'invalidos' and paciente['valido']:
            continue
        elif validacao_filter == 'validos' and not paciente['valido']:
            continue
        elif validacao_filter == 'duplicados' and not paciente['duplicado']:
            continue

        if q:
            nome_match = q_lower in (paciente['nome'] or '').lower()
            doc_match = bool(q_digits) and (
                q_digits in normalize_digits(paciente['cpf'])
                or q_digits in normalize_digits(paciente['cartao_sus'])
            )
            if not (nome_match or doc_match):
                continue

        resultado.append(paciente)

    return resultado


@bp.route('/contagem_duplicados')
@login_required
def contagem_duplicados():
    ubs_scope = _resolve_ubs_scope()
    try:
        conn = get_db()
        cursor = conn.cursor()
        if not table_exists(cursor, 'pacientes'):
            return jsonify({
                'valores_cpfs_duplicados': 0,
                'total_registros_cpfs_duplicados': 0,
                'valores_sus_duplicados': 0,
                'total_registros_sus_duplicados': 0,
            })

        ubs_clause = ' AND ubs = ?' if ubs_scope else ''
        params = (ubs_scope,) if ubs_scope else ()

        cursor.execute(
            f"SELECT COUNT(*) FROM (SELECT cpf FROM pacientes WHERE cpf != ''{ubs_clause} GROUP BY cpf HAVING COUNT(*) > 1)",
            params,
        )
        qtd_cpfs_duplicados = cursor.fetchone()[0]
        cursor.execute(
            f"SELECT SUM(cnt) FROM (SELECT COUNT(*) AS cnt FROM pacientes WHERE cpf != ''{ubs_clause} GROUP BY cpf HAVING COUNT(*) > 1)",
            params,
        )
        total_registros_cpfs_duplicados = cursor.fetchone()[0] or 0

        cursor.execute(
            f"SELECT COUNT(*) FROM (SELECT cartao_sus FROM pacientes WHERE cartao_sus != ''{ubs_clause} GROUP BY cartao_sus HAVING COUNT(*) > 1)",
            params,
        )
        qtd_sus_duplicados = cursor.fetchone()[0]
        cursor.execute(
            f"SELECT SUM(cnt) FROM (SELECT COUNT(*) AS cnt FROM pacientes WHERE cartao_sus != ''{ubs_clause} GROUP BY cartao_sus HAVING COUNT(*) > 1)",
            params,
        )
        total_registros_sus_duplicados = cursor.fetchone()[0] or 0

        return jsonify({
            'valores_cpfs_duplicados': qtd_cpfs_duplicados,
            'total_registros_cpfs_duplicados': total_registros_cpfs_duplicados,
            'valores_sus_duplicados': qtd_sus_duplicados,
            'total_registros_sus_duplicados': total_registros_sus_duplicados,
        })
    except sqlite3.Error:
        logger.exception('Erro ao calcular contagem de duplicados.')
        return jsonify({'erro': 'Não foi possível calcular os registros duplicados.'}), 500


@bp.route('/painel')
@login_required
def painel():
    """Exibe o painel isolado por workspace de UBS ou visão geral do Administrador Geral."""
    q = (request.args.get('q') or '').strip()
    status_filter = (request.args.get('status') or '').strip()
    validacao_filter = (request.args.get('validacao') or 'todos').strip()
    if validacao_filter not in ('todos', 'invalidos', 'duplicados', 'validos'):
        validacao_filter = 'todos'

    ubs_scope = _resolve_ubs_scope()
    is_geral = session.get('user_role') == ROLE_ADMIN_GERAL

    per_page = _parse_positive_int(request.args.get('per_page'), default=20, max_value=100)
    page = _parse_positive_int(request.args.get('page'), default=1)

    auditoria = {
        'pacientes': [],
        'invalid_cpfs': [],
        'invalid_sus': [],
        'duplicate_cpfs': [],
        'duplicate_sus': [],
        'duplicate_cpfs_total': 0,
        'duplicate_sus_total': 0,
        'duplicate_cpfs_excess': 0,
        'duplicate_sus_excess': 0,
        'inconsistencias_producao': [],
        'total_pacientes': 0,
        'total_producao': 0,
        'resumo_ubs': [],
    }

    try:
        conn = get_db()
        auditoria = coletar_auditoria(conn, ubs_filter=ubs_scope, include_resumo=is_geral)
    except sqlite3.Error:
        logger.exception('Erro ao buscar dados no painel.')
        flash('Erro ao carregar os dados do painel. Verifique o banco de dados.', 'error')

    filtrados = _filtrar_pacientes(auditoria['pacientes'], q, status_filter, validacao_filter)
    filtered_total = len(filtrados)
    total_pages = max(1, math.ceil(filtered_total / per_page))
    if page > total_pages:
        page = total_pages

    inicio = (page - 1) * per_page
    pacientes_paginados = filtrados[inicio:inicio + per_page]

    return render_template(
        'painel.html',
        pacientes=pacientes_paginados,
        filtered_total=filtered_total,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        active_ubs=ubs_scope or '',
        resumo_ubs=auditoria['resumo_ubs'],
        filtros={
            'q': q,
            'status': status_filter,
            'validacao': validacao_filter,
            'ubs': ubs_scope or '',
        },
        invalid_cpfs=auditoria['invalid_cpfs'],
        invalid_sus=auditoria['invalid_sus'],
        duplicate_cpfs=auditoria['duplicate_cpfs'],
        duplicate_sus=auditoria['duplicate_sus'],
        duplicate_cpfs_total=auditoria['duplicate_cpfs_total'],
        duplicate_sus_total=auditoria['duplicate_sus_total'],
        duplicate_cpfs_excess=auditoria['duplicate_cpfs_excess'],
        duplicate_sus_excess=auditoria['duplicate_sus_excess'],
        inconsistencias_producao=auditoria['inconsistencias_producao'],
        total_pacientes=auditoria['total_pacientes'],
        total_producao=auditoria['total_producao'],
    )


@bp.route('/painel/exportar-inconsistencias')
@login_required
def exportar_inconsistencias():
    """Exporta as inconsistências do workspace (ou gerais, para Admin Geral) em CSV."""
    ubs_scope = _resolve_ubs_scope()
    try:
        conn = get_db()
        auditoria = coletar_auditoria(conn, ubs_filter=ubs_scope)
    except sqlite3.Error:
        logger.exception('Erro ao exportar inconsistências.')
        flash('Erro ao gerar relatório de inconsistências.', 'error')
        return Response('Erro ao gerar relatório.', status=500)

    output = io.StringIO()
    writer = csv.writer(output, delimiter=';', lineterminator='\n')
    writer.writerow(['Tipo', 'UBS', 'Referência ID', 'Paciente', 'Documento', 'Detalhes'])

    for row in auditoria['export_rows']:
        writer.writerow([
            sanitize_csv_cell(row['tipo']),
            sanitize_csv_cell(row.get('ubs', '')),
            sanitize_csv_cell(row['referencia_id']),
            sanitize_csv_cell(row['nome_paciente']),
            sanitize_csv_cell(row['documento']),
            sanitize_csv_cell(row['detalhes']),
        ])

    conteudo = '\ufeff' + output.getvalue()
    return Response(
        conteudo.encode('utf-8'),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename="inconsistencias_validaaps.csv"'},
    )
