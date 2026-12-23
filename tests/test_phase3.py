from contextlib import closing
import io
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from app import create_app
from app.db import init_db
from tests.test_validators import gerar_cns_definitivo, gerar_cns_provisorio


def extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if not match:
        raise AssertionError('Token CSRF não encontrado no HTML.')
    return match.group(1)


def gerar_cpf(base9: str) -> str:
    numeros = [int(d) for d in base9]
    for i in range(9, 11):
        soma = sum(numeros[j] * (i + 1 - j) for j in range(0, i))
        digito = 11 - (soma % 11)
        if digito >= 10:
            digito = 0
        numeros.append(digito)
    return ''.join(str(d) for d in numeros)


class TestPhase3Features(unittest.TestCase):
    UBS_PADRAO = 'UBS PASTORA SIQUEIRA'

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_file = Path(self.tmpdir.name) / 'test_phase3.db'
        init_db(self.db_file)
        self.app = create_app({
            'TESTING': True,
            'SECRET_KEY': 'test-secret-key-phase3',
            'DB_PATH': str(self.db_file),
        })
        self.client = self.app.test_client()
        self._bootstrap_and_login_ubs_operator()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _bootstrap_and_login_ubs_operator(self):
        resp = self.client.get('/cadastro')
        csrf = extract_csrf(resp.get_data(as_text=True))
        self.client.post(
            '/cadastro',
            data={
                'csrf_token': csrf,
                'nome': 'Admin Fase 3',
                'email': 'admin3@mirador.gov.br',
                'senha': 'SenhaForte123!',
                'confirmar_senha': 'SenhaForte123!',
            },
            follow_redirects=True,
        )
        resp = self.client.get('/login')
        csrf = extract_csrf(resp.get_data(as_text=True))
        self.client.post(
            '/login',
            data={
                'csrf_token': csrf,
                'username': 'admin3@mirador.gov.br',
                'password': 'SenhaForte123!',
            },
            follow_redirects=True,
        )

        # Cria operador da UBS padrão e faz login no workspace dela
        resp = self.client.get('/usuarios/novo')
        csrf = extract_csrf(resp.get_data(as_text=True))
        self.client.post(
            '/usuarios/novo',
            data={
                'csrf_token': csrf,
                'nome': 'Operador Pastora',
                'email': 'pastora@mirador.gov.br',
                'role': 'ubs_admin',
                'ubs': self.UBS_PADRAO,
                'ativo': '1',
                'senha': 'SenhaForte123!',
                'confirmar_senha': 'SenhaForte123!',
            },
            follow_redirects=True,
        )
        csrf = extract_csrf(self.client.get('/painel').get_data(as_text=True))
        self.client.post('/logout', data={'csrf_token': csrf})

        resp = self.client.get('/login')
        csrf = extract_csrf(resp.get_data(as_text=True))
        self.client.post(
            '/login',
            data={
                'csrf_token': csrf,
                'username': 'pastora@mirador.gov.br',
                'password': 'SenhaForte123!',
            },
            follow_redirects=True,
        )

    def test_painel_busca_filtros_e_paginacao(self):
        cns_valido = gerar_cns_definitivo('12345678901')
        cpf_dup = gerar_cpf('529982247')

        with closing(sqlite3.connect(self.db_file)) as conn:
            for i in range(1, 24):
                cpf = gerar_cpf(f'1000000{i:02d}')
                cns = gerar_cns_definitivo(f'100000000{i:02d}')
                conn.execute(
                    'INSERT INTO pacientes (nome, cpf, cartao_sus, status, ubs) VALUES (?, ?, ?, ?, ?)',
                    (f'Paciente {i:02d}', cpf, cns, 'Ativo', self.UBS_PADRAO),
                )
            conn.execute(
                'INSERT INTO pacientes (nome, cpf, cartao_sus, status, ubs) VALUES (?, ?, ?, ?, ?)',
                ('Zélia Inválida', '00000000000', '300000000000000', 'Inativo', self.UBS_PADRAO),
            )
            conn.execute(
                'INSERT INTO pacientes (nome, cpf, cartao_sus, status, ubs) VALUES (?, ?, ?, ?, ?)',
                ('Carlos Dup Um', cpf_dup, cns_valido, 'Em tratamento', self.UBS_PADRAO),
            )
            conn.execute(
                'INSERT INTO pacientes (nome, cpf, cartao_sus, status, ubs) VALUES (?, ?, ?, ?, ?)',
                ('Carlos Dup Dois', cpf_dup, gerar_cns_provisorio('70000000000001'), 'Ativo', self.UBS_PADRAO),
            )
            conn.commit()

        # Paginação per_page=10: página 1 e página 2
        resp1 = self.client.get('/painel?per_page=10&page=1')
        self.assertEqual(resp1.status_code, 200)
        body1 = resp1.get_data(as_text=True)
        self.assertIn('Total: <strong>26</strong>', body1)
        self.assertIn('Exibindo <strong>10</strong> de <strong>26</strong> paciente(s)', body1)
        self.assertIn('Página <strong>1</strong> de <strong>3</strong>', body1)

        resp2 = self.client.get('/painel?per_page=10&page=2')
        body2 = resp2.get_data(as_text=True)
        self.assertIn('Página <strong>2</strong> de <strong>3</strong>', body2)
        self.assertIn('Paciente 09', body2)
        self.assertNotIn('Paciente 08', body2)

        # Busca por nome
        resp_q = self.client.get('/painel?q=Zélia')
        body_q = resp_q.get_data(as_text=True)
        self.assertIn('Zélia Inválida', body_q)
        self.assertIn('Exibindo <strong>1</strong> de <strong>1</strong> paciente(s)', body_q)
        self.assertIn('Total: <strong>26</strong>', body_q)

        # Filtro por status
        resp_status = self.client.get('/painel?status=Inativo')
        body_status = resp_status.get_data(as_text=True)
        self.assertIn('Zélia Inválida', body_status)
        self.assertNotIn('Paciente 01', body_status)

        # Filtro por validação = invalidos / duplicados / validos
        resp_inv = self.client.get('/painel?validacao=invalidos')
        body_inv = resp_inv.get_data(as_text=True)
        self.assertIn('Zélia Inválida', body_inv)
        self.assertIn('Exibindo <strong>1</strong> de <strong>1</strong> paciente(s)', body_inv)

        resp_dup = self.client.get('/painel?validacao=duplicados')
        body_dup = resp_dup.get_data(as_text=True)
        self.assertIn('Carlos Dup Um', body_dup)
        self.assertIn('Carlos Dup Dois', body_dup)
        self.assertIn('Exibindo <strong>2</strong> de <strong>2</strong> paciente(s)', body_dup)

        resp_val = self.client.get('/painel?validacao=validos')
        self.assertIn('Exibindo <strong>20</strong> de <strong>25</strong> paciente(s)', resp_val.get_data(as_text=True))

    def test_editar_alternar_status_e_excluir_paciente(self):
        cpf1 = gerar_cpf('529982247')
        cns1 = gerar_cns_definitivo('12345678901')
        cpf2 = gerar_cpf('111444777')
        cns2 = gerar_cns_provisorio('70000000000001')

        with closing(sqlite3.connect(self.db_file)) as conn:
            conn.execute(
                'INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (1, ?, ?, ?, ?, ?)',
                ('Ana Souza', cpf1, cns1, 'Ativo', self.UBS_PADRAO),
            )
            conn.execute(
                'INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (2, ?, ?, ?, ?, ?)',
                ('Bruno Lima', cpf2, cns2, 'Ativo', self.UBS_PADRAO),
            )
            conn.execute(
                "INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (2, '2026-12-01', 'Consulta', 1, ?)",
                (self.UBS_PADRAO,),
            )
            conn.commit()

        # ID inexistente redireciona com mensagem
        resp = self.client.get('/paciente/999/editar', follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Paciente não encontrado.', resp.get_data(as_text=True))

        # Editar paciente 1 mantendo próprio CPF/CNS
        resp = self.client.get('/paciente/1/editar')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Editar Paciente', body)
        csrf = extract_csrf(body)

        resp = self.client.post(
            '/paciente/1/editar',
            data={
                'csrf_token': csrf,
                'nome': 'Ana Souza Atualizada',
                'cpf': cpf1,
                'cartao_sus': cns1,
                'data_nascimento': '1988-03-15',
                'status': 'Em tratamento',
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Paciente atualizado com sucesso.', body)
        self.assertIn('Ana Souza Atualizada', body)

        # Editar paciente 1 usando CPF de outro paciente é bloqueado
        resp = self.client.get('/paciente/1/editar')
        csrf = extract_csrf(resp.get_data(as_text=True))
        resp = self.client.post(
            '/paciente/1/editar',
            data={
                'csrf_token': csrf,
                'nome': 'Ana Conflito',
                'cpf': cpf2,
                'cartao_sus': cns1,
                'status': 'Ativo',
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Já existe outro paciente cadastrado', resp.get_data(as_text=True))

        # Alternar status (Em tratamento -> Inativo -> Ativo)
        resp = self.client.get('/painel')
        csrf = extract_csrf(resp.get_data(as_text=True))
        resp = self.client.post('/paciente/1/status', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertIn('alterado para Inativo', resp.get_data(as_text=True))
        resp = self.client.post('/paciente/1/status', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertIn('alterado para Ativo', resp.get_data(as_text=True))

        # Excluir paciente 2 (com produção vinculada) é bloqueado
        resp = self.client.post('/paciente/2/excluir', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertIn('Não é possível excluir paciente com registros de produção vinculados', resp.get_data(as_text=True))

        # Excluir paciente 1 (sem produção) funciona
        resp = self.client.post('/paciente/1/excluir', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertIn('Paciente excluído com sucesso.', resp.get_data(as_text=True))
        with closing(sqlite3.connect(self.db_file)) as conn:
            ids = [r[0] for r in conn.execute('SELECT id FROM pacientes').fetchall()]
            self.assertEqual(ids, [2])

    def test_producao_crud_e_importacao_csv(self):
        cpf1 = gerar_cpf('529982247')
        cns1 = gerar_cns_definitivo('12345678901')
        cpf2 = gerar_cpf('111444777')
        cns2 = gerar_cns_provisorio('70000000000001')

        with closing(sqlite3.connect(self.db_file)) as conn:
            conn.execute(
                'INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (1, ?, ?, ?, ?, ?)',
                ('Maria Oliveira', cpf1, cns1, 'Ativo', self.UBS_PADRAO),
            )
            conn.execute(
                'INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (2, ?, ?, ?, ?, ?)',
                ('Pedro Santos', cpf2, cns2, 'Ativo', self.UBS_PADRAO),
            )
            conn.commit()

        # Cadastro de produção via formulário: rejeita quantidade <= 0
        resp = self.client.get('/producao/novo')
        self.assertEqual(resp.status_code, 200)
        csrf = extract_csrf(resp.get_data(as_text=True))
        resp = self.client.post(
            '/producao/novo',
            data={
                'csrf_token': csrf,
                'paciente_id': '1',
                'data_atendimento': '2026-12-01',
                'servico': 'Consulta Clínica',
                'quantidade': '0',
                'observacao': 'Teste',
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn('maior ou igual a 1', resp.get_data(as_text=True))

        # Cadastro válido (vinculado automaticamente à UBS do operador)
        csrf = extract_csrf(resp.get_data(as_text=True))
        resp = self.client.post(
            '/producao/novo',
            data={
                'csrf_token': csrf,
                'paciente_id': '1',
                'data_atendimento': '2026-12-01',
                'servico': 'Consulta Clínica',
                'quantidade': '2',
                'observacao': 'Atendimento UBS',
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Registro de produção salvo com sucesso.', body)
        self.assertIn('Consulta Clínica', body)
        self.assertIn(self.UBS_PADRAO, body)
        self.assertNotIn('R$', body)

        # Duplicidade bloqueada no formulário
        resp = self.client.get('/producao/novo')
        csrf = extract_csrf(resp.get_data(as_text=True))
        resp = self.client.post(
            '/producao/novo',
            data={
                'csrf_token': csrf,
                'paciente_id': '1',
                'data_atendimento': '2026-12-01',
                'servico': 'consulta clínica',
                'quantidade': '1',
            },
        )
        self.assertIn('Já existe um registro de produção', resp.get_data(as_text=True))

        # Modelo CSV
        resp_modelo = self.client.get('/producao/modelo-csv')
        self.assertEqual(resp_modelo.status_code, 200)
        self.assertIn('text/csv', resp_modelo.headers['Content-Type'])
        self.assertIn('cpf;cartao_sus;data_atendimento;servico;quantidade;ubs;observacao', resp_modelo.get_data(as_text=True))

        # Importação CSV: 2 válidas (CPF + CNS), 1 duplicada, 1 quantidade inválida, 1 paciente inexistente
        csv_content = '\n'.join([
            'cpf;cartao_sus;data_atendimento;servico;quantidade;ubs;observacao',
            f'{cpf1};;2026-12-02;Exame Sangue;1;{self.UBS_PADRAO};Coleta manhã',
            f';{cns2};2026-12-03;Vacina Gripe;1;;Campanha',
            f'{cpf1};;2026-12-01;Consulta Clínica;1;{self.UBS_PADRAO};Duplicada do form',
            f'{cpf2};;2026-12-04;Curativo;0;{self.UBS_PADRAO};Qtd zero',
            f'99999999999;;2026-12-05;Raio-X;1;{self.UBS_PADRAO};Paciente desconhecido',
        ])
        resp_imp = self.client.get('/producao/importar')
        csrf = extract_csrf(resp_imp.get_data(as_text=True))
        resp_imp = self.client.post(
            '/producao/importar',
            data={
                'csrf_token': csrf,
                'arquivo': (io.BytesIO(csv_content.encode('utf-8')), 'producao.csv'),
            },
            content_type='multipart/form-data',
        )
        self.assertEqual(resp_imp.status_code, 200)
        body_imp = resp_imp.get_data(as_text=True)
        self.assertIn('Importação concluída: 2 registro(s) importado(s).', body_imp)
        self.assertIn('Linhas lidas: <strong>5</strong>', body_imp)
        self.assertIn('Linha 4:', body_imp)
        self.assertIn('Linha 5:', body_imp)
        self.assertIn('Linha 6:', body_imp)

        with closing(sqlite3.connect(self.db_file)) as conn:
            total_prod = conn.execute('SELECT COUNT(*) FROM producao').fetchone()[0]
            self.assertEqual(total_prod, 3)

        # Filtro em /producao e exclusão
        resp_list = self.client.get('/producao?q=Vacina&data_inicio=2026-12-03&data_fim=2026-12-03')
        body_list = resp_list.get_data(as_text=True)
        self.assertIn('Vacina Gripe', body_list)
        self.assertIn(self.UBS_PADRAO, body_list)
        self.assertNotIn('Exame Sangue', body_list)

        csrf = extract_csrf(body_list)
        resp_del = self.client.post('/producao/1/excluir', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertIn('Registro de produção excluído com sucesso.', resp_del.get_data(as_text=True))

    def test_exportar_inconsistencias_csv_e_protecao_formula(self):
        cpf_dup = gerar_cpf('529982247')
        cns_val = gerar_cns_definitivo('12345678901')

        with closing(sqlite3.connect(self.db_file)) as conn:
            conn.execute('PRAGMA foreign_keys = OFF')
            conn.execute(
                'INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (1, ?, ?, ?, ?, ?)',
                ('=CMD("calc")', '00000000000', '300000000000000', 'Ativo', self.UBS_PADRAO),
            )
            conn.execute(
                'INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (2, ?, ?, ?, ?, ?)',
                ('Duplicado Um', cpf_dup, cns_val, 'Ativo', self.UBS_PADRAO),
            )
            conn.execute(
                'INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (3, ?, ?, ?, ?, ?)',
                ('Duplicado Dois', cpf_dup, cns_val, 'Ativo', self.UBS_PADRAO),
            )
            conn.execute(
                "INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (999, '2026-12-01', 'Vacina', 1, ?)",
                (self.UBS_PADRAO,),
            )
            conn.execute(
                "INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (2, '2026-12-02', 'Consulta', 1, ?)",
                (self.UBS_PADRAO,),
            )
            conn.execute(
                "INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (2, '2026-12-02', 'Consulta', 1, ?)",
                (self.UBS_PADRAO,),
            )
            conn.execute(
                "INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (2, '2026-12-03', 'Exame', 0, ?)",
                (self.UBS_PADRAO,),
            )
            conn.commit()

        resp = self.client.get('/painel/exportar-inconsistencias')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('text/csv', resp.headers['Content-Type'])
        self.assertIn('inconsistencias_validaaps.csv', resp.headers['Content-Disposition'])

        raw = resp.get_data()
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        text = raw.decode('utf-8-sig')
        self.assertIn('Tipo;UBS;Referência ID;Paciente;Documento;Detalhes', text)
        self.assertIn('CPF Inválido', text)
        self.assertIn('Cartão SUS Inválido', text)
        self.assertIn('CPF Duplicado', text)
        self.assertIn('Cartão SUS Duplicado', text)
        self.assertIn('Produção Órfã', text)
        self.assertIn('Produção Duplicada', text)
        self.assertIn('Produção Quantidade Inválida', text)
        self.assertIn("'=CMD(", text)


if __name__ == '__main__':
    unittest.main()
