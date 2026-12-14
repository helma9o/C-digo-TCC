from contextlib import closing
import io
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from app import create_app
from app.db import init_db
from tests.test_phase3 import gerar_cpf
from tests.test_validators import gerar_cns_definitivo, gerar_cns_provisorio


def extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if not match:
        raise AssertionError('Token CSRF não encontrado no HTML.')
    return match.group(1)


class TestWorkspacesRBAC(unittest.TestCase):
    UBS_A = 'UBS PASTORA SIQUEIRA'
    UBS_B = 'UBS POV IBIPIRA'

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_file = Path(self.tmpdir.name) / 'test_workspaces.db'
        init_db(self.db_file)
        self.app = create_app({
            'TESTING': True,
            'SECRET_KEY': 'test-secret-workspaces',
            'DB_PATH': str(self.db_file),
        })
        self.client = self.app.test_client()
        self._bootstrap_admin_geral()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _bootstrap_admin_geral(self):
        csrf = extract_csrf(self.client.get('/cadastro').get_data(as_text=True))
        self.client.post(
            '/cadastro',
            data={
                'csrf_token': csrf,
                'nome': 'Admin Geral',
                'email': 'geral@mirador.gov.br',
                'senha': 'SenhaForte123!',
                'confirmar_senha': 'SenhaForte123!',
            },
            follow_redirects=True,
        )

    def _login(self, email: str, password: str = 'SenhaForte123!'):
        csrf = extract_csrf(self.client.get('/login').get_data(as_text=True))
        return self.client.post(
            '/login',
            data={'csrf_token': csrf, 'username': email, 'password': password},
            follow_redirects=True,
        )

    def _logout(self):
        resp = self.client.get('/painel')
        csrf = extract_csrf(resp.get_data(as_text=True))
        return self.client.post('/logout', data={'csrf_token': csrf}, follow_redirects=True)

    def _seed_two_ubs_data(self):
        cpf_a = gerar_cpf('529982247')
        cns_a = gerar_cns_definitivo('12345678901')
        cpf_b = gerar_cpf('111444777')
        cns_b = gerar_cns_provisorio('70000000000001')

        with closing(sqlite3.connect(self.db_file)) as conn:
            conn.execute(
                'INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (1, ?, ?, ?, ?, ?)',
                ('Paciente Pastora A', cpf_a, cns_a, 'Ativo', self.UBS_A),
            )
            conn.execute(
                'INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (2, ?, ?, ?, ?, ?)',
                ('Paciente Ibipira B', cpf_b, cns_b, 'Ativo', self.UBS_B),
            )
            conn.execute(
                "INSERT INTO producao (id, paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (1, 1, '2026-12-01', 'Consulta A', 1, ?)",
                (self.UBS_A,),
            )
            conn.execute(
                "INSERT INTO producao (id, paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (2, 2, '2026-12-02', 'Consulta B', 1, ?)",
                (self.UBS_B,),
            )
            conn.commit()
        return cpf_a, cns_a, cpf_b, cns_b

    def test_admin_geral_gerencia_usuarios_e_tem_acesso_somente_leitura_ubs(self):
        self._seed_two_ubs_data()
        self._login('geral@mirador.gov.br')

        # Vê ambas as UBS no painel e pode filtrar por ?ubs=
        body_all = self.client.get('/painel').get_data(as_text=True)
        self.assertIn('Paciente Pastora A', body_all)
        self.assertIn('Paciente Ibipira B', body_all)
        self.assertIn('Modo Auditoria Geral', body_all)

        body_a = self.client.get(f'/painel?ubs={self.UBS_A}').get_data(as_text=True)
        self.assertIn('Paciente Pastora A', body_a)
        self.assertNotIn('Paciente Ibipira B', body_a)

        # Vê produções de todas as UBS em /producao sem botões de edição
        body_prod = self.client.get('/producao').get_data(as_text=True)
        self.assertIn('Consulta A', body_prod)
        self.assertIn('Consulta B', body_prod)
        self.assertIn('Modo Auditoria (Somente Leitura)', body_prod)
        self.assertNotIn('/producao/novo', body_prod)

        # Bloqueado de editar, cadastrar, importar ou excluir pacientes e produções
        csrf = extract_csrf(body_prod)
        for get_route in ('/paciente/novo', '/paciente/1/editar', '/producao/novo', '/producao/importar'):
            resp = self.client.get(get_route)
            self.assertEqual(resp.status_code, 302)
            self.assertIn('/painel', resp.headers['Location'])

        for post_route in ('/paciente/1/status', '/paciente/1/excluir', '/producao/1/excluir'):
            resp = self.client.post(post_route, data={'csrf_token': csrf}, follow_redirects=True)
            self.assertIn('somente leitura', resp.get_data(as_text=True))

        with closing(sqlite3.connect(self.db_file)) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM producao').fetchone()[0], 2)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM pacientes').fetchone()[0], 2)

        # CRUD de usuários pelo Admin Geral
        csrf = extract_csrf(self.client.get('/usuarios/novo').get_data(as_text=True))
        resp = self.client.post(
            '/usuarios/novo',
            data={
                'csrf_token': csrf,
                'nome': 'Operador A',
                'email': 'opa@mirador.gov.br',
                'role': 'ubs_admin',
                'ubs': self.UBS_A,
                'ativo': '1',
                'senha': 'SenhaForte123!',
                'confirmar_senha': 'SenhaForte123!',
            },
            follow_redirects=True,
        )
        body_users = resp.get_data(as_text=True)
        self.assertIn('Operador A cadastrado com sucesso', body_users)
        self.assertIn('opa@mirador.gov.br', body_users)

        # Editar usuário e inativar -> impede login do operador inativo
        with closing(sqlite3.connect(self.db_file)) as conn:
            op_id = conn.execute("SELECT id FROM usuarios WHERE email = 'opa@mirador.gov.br'").fetchone()[0]

        csrf = extract_csrf(self.client.get(f'/usuarios/{op_id}/editar').get_data(as_text=True))
        resp = self.client.post(
            f'/usuarios/{op_id}/editar',
            data={
                'csrf_token': csrf,
                'nome': 'Operador A Editado',
                'email': 'opa@mirador.gov.br',
                'role': 'ubs_admin',
                'ubs': self.UBS_A,
                'ativo': '1',
            },
            follow_redirects=True,
        )
        self.assertIn('Operador A Editado', resp.get_data(as_text=True))

        csrf = extract_csrf(self.client.get('/usuarios').get_data(as_text=True))
        self.client.post(f'/usuarios/{op_id}/status', data={'csrf_token': csrf}, follow_redirects=True)

        # Admin Geral não pode excluir nem inativar a si mesmo
        resp_self = self.client.post('/usuarios/1/excluir', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertIn('não pode excluir sua própria conta', resp_self.get_data(as_text=True))

        self._logout()
        resp_inactive = self._login('opa@mirador.gov.br')
        self.assertIn('conta está inativa', resp_inactive.get_data(as_text=True))

        # Admin Geral reativa e depois exclui operador de teste
        self._login('geral@mirador.gov.br')
        csrf = extract_csrf(self.client.get('/usuarios').get_data(as_text=True))
        self.client.post(f'/usuarios/{op_id}/status', data={'csrf_token': csrf})
        resp_del = self.client.post(f'/usuarios/{op_id}/excluir', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertIn('excluído com sucesso', resp_del.get_data(as_text=True))

    def test_isolamento_total_entre_workspaces_ubs(self):
        _, _, cpf_b, cns_b = self._seed_two_ubs_data()
        self._login('geral@mirador.gov.br')

        # Cria dois operadores de UBS distintas
        for nome, email, ubs in [
            ('Operador A', 'opa@mirador.gov.br', self.UBS_A),
            ('Operador B', 'opb@mirador.gov.br', self.UBS_B),
        ]:
            csrf = extract_csrf(self.client.get('/usuarios/novo').get_data(as_text=True))
            self.client.post(
                '/usuarios/novo',
                data={
                    'csrf_token': csrf,
                    'nome': nome,
                    'email': email,
                    'role': 'ubs_admin',
                    'ubs': ubs,
                    'ativo': '1',
                    'senha': 'SenhaForte123!',
                    'confirmar_senha': 'SenhaForte123!',
                },
            )
        self._logout()

        # Login como Operador da UBS A
        self._login('opa@mirador.gov.br')

        # Mesmo passando ?ubs=UBS_B, vê SOMENTE UBS A no painel, produção e CSV
        painel_body = self.client.get(f'/painel?ubs={self.UBS_B}').get_data(as_text=True)
        self.assertIn('Paciente Pastora A', painel_body)
        self.assertNotIn('Paciente Ibipira B', painel_body)

        prod_body = self.client.get(f'/producao?ubs={self.UBS_B}').get_data(as_text=True)
        self.assertIn('Consulta A', prod_body)
        self.assertNotIn('Consulta B', prod_body)

        # Não consegue editar, inativar ou excluir paciente 2 (UBS B)
        resp_edit_b = self.client.get('/paciente/2/editar', follow_redirects=True)
        self.assertIn('pertence a outra UBS', resp_edit_b.get_data(as_text=True))

        csrf = extract_csrf(self.client.get('/painel').get_data(as_text=True))
        for route in ('/paciente/2/status', '/paciente/2/excluir', '/producao/2/excluir'):
            resp = self.client.post(route, data={'csrf_token': csrf}, follow_redirects=True)
            self.assertIn('pertence a outra UBS', resp.get_data(as_text=True))

        # Não consegue lançar produção para paciente 2 (UBS B)
        csrf = extract_csrf(self.client.get('/producao/novo').get_data(as_text=True))
        resp_prod_b = self.client.post(
            '/producao/novo',
            data={
                'csrf_token': csrf,
                'paciente_id': '2',
                'data_atendimento': '2026-12-10',
                'servico': 'Tentativa Cruzada',
                'quantidade': '1',
            },
        )
        self.assertIn('pertence a outra UBS', resp_prod_b.get_data(as_text=True))

        # Importação CSV rejeita linha com UBS B ou paciente da UBS B
        csv_content = '\n'.join([
            'cpf;cartao_sus;data_atendimento;servico;quantidade;ubs;observacao',
            f'{cpf_b};;2026-12-10;Vacina;1;{self.UBS_B};Outra UBS',
            f';{cns_b};2026-12-10;Vacina;1;{self.UBS_A};Paciente pertence a outra UBS',
        ])
        csrf = extract_csrf(self.client.get('/producao/importar').get_data(as_text=True))
        resp_imp = self.client.post(
            '/producao/importar',
            data={
                'csrf_token': csrf,
                'arquivo': (io.BytesIO(csv_content.encode('utf-8')), 'cruzado.csv'),
            },
            content_type='multipart/form-data',
        )
        imp_body = resp_imp.get_data(as_text=True)
        self.assertIn('diferente do seu workspace', imp_body)
        self.assertIn('Paciente não encontrado no workspace', imp_body)

        with closing(sqlite3.connect(self.db_file)) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM producao').fetchone()[0], 2)

    def test_admin_geral_cadastra_edita_renomeia_e_exclui_ubs(self):
        self._login('geral@mirador.gov.br')

        # Cria nova UBS com nome e endereço
        csrf = extract_csrf(self.client.get('/ubs/novo').get_data(as_text=True))
        resp = self.client.post(
            '/ubs/novo',
            data={
                'csrf_token': csrf,
                'nome': 'UBS Novo Horizonte',
                'endereco': 'Rua das Flores, 120 - Centro',
            },
            follow_redirects=True,
        )
        body = resp.get_data(as_text=True)
        self.assertIn('UBS &#34;UBS NOVO HORIZONTE&#34; cadastrada com sucesso.', body)
        self.assertIn('Rua das Flores, 120 - Centro', body)

        # Rejeita duplicidade de nome da UBS
        csrf = extract_csrf(self.client.get('/ubs/novo').get_data(as_text=True))
        resp_dup = self.client.post(
            '/ubs/novo',
            data={
                'csrf_token': csrf,
                'nome': '  ubs   novo horizonte ',
                'endereco': 'Outro Endereço, 50',
            },
        )
        self.assertIn('Já existe uma UBS cadastrada', resp_dup.get_data(as_text=True))

        # Nova UBS aparece no seletor de workspaces do painel
        painel_body = self.client.get('/painel').get_data(as_text=True)
        self.assertIn('UBS NOVO HORIZONTE', painel_body)
        self.assertIn('Rua das Flores, 120 - Centro', painel_body)

        # Cria operador vinculado à nova UBS
        csrf = extract_csrf(self.client.get('/usuarios/novo').get_data(as_text=True))
        self.client.post(
            '/usuarios/novo',
            data={
                'csrf_token': csrf,
                'nome': 'Operador Horizonte',
                'email': 'horizonte@mirador.gov.br',
                'role': 'ubs_admin',
                'ubs': 'UBS NOVO HORIZONTE',
                'ativo': '1',
                'senha': 'SenhaForte123!',
                'confirmar_senha': 'SenhaForte123!',
            },
        )
        self._logout()

        # Operador faz login e lança paciente + produção na nova UBS
        self._login('horizonte@mirador.gov.br')
        cpf_p = gerar_cpf('321654987')
        cns_p = gerar_cns_definitivo('10000000303')
        csrf = extract_csrf(self.client.get('/paciente/novo').get_data(as_text=True))
        self.client.post(
            '/paciente/novo',
            data={
                'csrf_token': csrf,
                'nome': 'Paciente Horizonte',
                'cpf': cpf_p,
                'cartao_sus': cns_p,
                'status': 'Ativo',
            },
        )
        with closing(sqlite3.connect(self.db_file)) as conn:
            pac_id = conn.execute("SELECT id FROM pacientes WHERE nome = 'Paciente Horizonte'").fetchone()[0]
            ubs_id = conn.execute("SELECT id FROM ubs WHERE nome = 'UBS NOVO HORIZONTE'").fetchone()[0]

        csrf = extract_csrf(self.client.get('/producao/novo').get_data(as_text=True))
        self.client.post(
            '/producao/novo',
            data={
                'csrf_token': csrf,
                'paciente_id': str(pac_id),
                'data_atendimento': '2026-12-12',
                'servico': 'Consulta Inicial',
                'quantidade': '1',
            },
        )

        # Operador de UBS NÃO pode acessar /ubs nem /ubs/novo
        for route in ('/ubs', '/ubs/novo'):
            resp_forb = self.client.get(route)
            self.assertEqual(resp_forb.status_code, 302)
            self.assertIn('/painel', resp_forb.headers['Location'])

        self._logout()

        # Admin Geral edita e renomeia a UBS -> cascateia para usuarios, pacientes e producao
        self._login('geral@mirador.gov.br')
        csrf = extract_csrf(self.client.get(f'/ubs/{ubs_id}/editar').get_data(as_text=True))
        resp_edit = self.client.post(
            f'/ubs/{ubs_id}/editar',
            data={
                'csrf_token': csrf,
                'nome': 'UBS Horizonte Renomeada',
                'endereco': 'Av. Principal, 500 - Horizonte',
                'ativo': '1',
            },
            follow_redirects=True,
        )
        edit_body = resp_edit.get_data(as_text=True)
        self.assertIn('UBS atualizada com sucesso.', edit_body)
        self.assertIn('UBS HORIZONTE RENOMEADA', edit_body)
        self.assertIn('Av. Principal, 500 - Horizonte', edit_body)

        with closing(sqlite3.connect(self.db_file)) as conn:
            self.assertEqual(
                conn.execute("SELECT ubs FROM usuarios WHERE email = 'horizonte@mirador.gov.br'").fetchone()[0],
                'UBS HORIZONTE RENOMEADA',
            )
            self.assertEqual(
                conn.execute("SELECT ubs FROM pacientes WHERE id = ?", (pac_id,)).fetchone()[0],
                'UBS HORIZONTE RENOMEADA',
            )
            self.assertEqual(
                conn.execute("SELECT ubs FROM producao WHERE paciente_id = ?", (pac_id,)).fetchone()[0],
                'UBS HORIZONTE RENOMEADA',
            )

        # Bloqueia exclusão de UBS com vínculos
        csrf = extract_csrf(edit_body)
        resp_block = self.client.post(f'/ubs/{ubs_id}/excluir', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertIn('Não é possível excluir UBS com usuários, pacientes ou produções vinculados', resp_block.get_data(as_text=True))

        # Cria e exclui uma UBS vazia sem vínculos
        csrf = extract_csrf(self.client.get('/ubs/novo').get_data(as_text=True))
        self.client.post(
            '/ubs/novo',
            data={
                'csrf_token': csrf,
                'nome': 'UBS Temporária',
                'endereco': 'Rua Sem Vínculos, 10',
            },
        )
        with closing(sqlite3.connect(self.db_file)) as conn:
            temp_id = conn.execute("SELECT id FROM ubs WHERE nome = 'UBS TEMPORÁRIA'").fetchone()[0]

        csrf = extract_csrf(self.client.get('/ubs').get_data(as_text=True))
        resp_del = self.client.post(f'/ubs/{temp_id}/excluir', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertIn('excluída com sucesso', resp_del.get_data(as_text=True))

    def test_alteracao_e_redefinicao_de_senha_coordenador_ubs(self):
        # Admin Geral cadastra coordenador de UBS com senha provisória e troca obrigatória no 1o login
        self._login('geral@mirador.gov.br')
        csrf = extract_csrf(self.client.get('/usuarios/novo').get_data(as_text=True))
        resp_create = self.client.post(
            '/usuarios/novo',
            data={
                'csrf_token': csrf,
                'nome': 'Coordenador Ibipira',
                'email': 'coord@mirador.gov.br',
                'role': 'ubs_admin',
                'ubs': 'UBS POV IBIPIRA',
                'ativo': '1',
                'senha': 'SenhaTemp1',
                'confirmar_senha': 'SenhaTemp1',
                'deve_alterar_senha': '1',
            },
            follow_redirects=True,
        )
        self.assertIn('Usuário Coordenador Ibipira cadastrado com sucesso.', resp_create.get_data(as_text=True))
        self.assertIn('Troca pendente', resp_create.get_data(as_text=True))

        # Logout do Admin Geral
        csrf = extract_csrf(resp_create.get_data(as_text=True))
        self.client.post('/logout', data={'csrf_token': csrf})

        # Coordenador faz 1o login e é bloqueado até alterar a senha provisória
        csrf = extract_csrf(self.client.get('/login').get_data(as_text=True))
        resp_login = self.client.post(
            '/login',
            data={'csrf_token': csrf, 'username': 'coord@mirador.gov.br', 'password': 'SenhaTemp1'},
            follow_redirects=False,
        )
        self.assertEqual(resp_login.status_code, 302)
        self.assertTrue(resp_login.headers['Location'].endswith('/minha-senha'))

        resp_painel_block = self.client.get('/painel', follow_redirects=False)
        self.assertEqual(resp_painel_block.status_code, 302)
        self.assertTrue(resp_painel_block.headers['Location'].endswith('/minha-senha'))

        # Senha atual errada é rejeitada
        csrf = extract_csrf(self.client.get('/minha-senha').get_data(as_text=True))
        resp_bad = self.client.post(
            '/minha-senha',
            data={
                'csrf_token': csrf,
                'senha_atual': 'Errada123',
                'nova_senha': 'NovaSenhaCoord1',
                'confirmar_senha': 'NovaSenhaCoord1',
            },
        )
        self.assertIn('Senha atual incorreta.', resp_bad.get_data(as_text=True))

        # Alteração válida desbloqueia painel e workspace da UBS
        csrf = extract_csrf(resp_bad.get_data(as_text=True))
        resp_ok = self.client.post(
            '/minha-senha',
            data={
                'csrf_token': csrf,
                'senha_atual': 'SenhaTemp1',
                'nova_senha': 'NovaSenhaCoord1',
                'confirmar_senha': 'NovaSenhaCoord1',
            },
            follow_redirects=True,
        )
        self.assertIn('Senha alterada com sucesso!', resp_ok.get_data(as_text=True))
        self.assertIn('UBS POV IBIPIRA', resp_ok.get_data(as_text=True))

        # Logout e validação de login com nova senha (antiga não funciona mais)
        csrf = extract_csrf(resp_ok.get_data(as_text=True))
        self.client.post('/logout', data={'csrf_token': csrf})
        resp_old = self._login('coord@mirador.gov.br', 'SenhaTemp1')
        self.assertIn('Credenciais inválidas.', resp_old.get_data(as_text=True))

        resp_new = self._login('coord@mirador.gov.br', 'NovaSenhaCoord1')
        self.assertIn('Bem-vindo(a), Coordenador Ibipira!', resp_new.get_data(as_text=True))

        # Logout e solicitação de redefinição via /esqueci-senha (incluindo e-mail inexistente)
        csrf = extract_csrf(resp_new.get_data(as_text=True))
        self.client.post('/logout', data={'csrf_token': csrf})

        csrf = extract_csrf(self.client.get('/esqueci-senha').get_data(as_text=True))
        resp_forgot_unknown = self.client.post(
            '/esqueci-senha',
            data={'csrf_token': csrf, 'email': 'naoexiste@mirador.gov.br'},
            follow_redirects=True,
        )
        self.assertIn('solicitação de redefinição de senha foi enviada', resp_forgot_unknown.get_data(as_text=True))

        csrf = extract_csrf(self.client.get('/esqueci-senha').get_data(as_text=True))
        resp_forgot = self.client.post(
            '/esqueci-senha',
            data={'csrf_token': csrf, 'email': 'coord@mirador.gov.br'},
            follow_redirects=True,
        )
        self.assertIn('solicitação de redefinição de senha foi enviada', resp_forgot.get_data(as_text=True))

        # Admin Geral vê o alerta em /usuarios e define nova senha provisória
        self._login('geral@mirador.gov.br')
        usuarios_html = self.client.get('/usuarios').get_data(as_text=True)
        self.assertIn('Redefinição solicitada', usuarios_html)
        self.assertIn('Redefinir Senha', usuarios_html)

        with closing(sqlite3.connect(self.db_file)) as conn:
            coord_id = conn.execute("SELECT id FROM usuarios WHERE email = 'coord@mirador.gov.br'").fetchone()[0]

        edit_page = self.client.get(f'/usuarios/{coord_id}/editar').get_data(as_text=True)
        self.assertIn('Este usuário solicitou redefinição de senha', edit_page)
        csrf = extract_csrf(edit_page)
        resp_reset = self.client.post(
            f'/usuarios/{coord_id}/editar',
            data={
                'csrf_token': csrf,
                'nome': 'Coordenador Ibipira',
                'email': 'coord@mirador.gov.br',
                'role': 'ubs_admin',
                'ubs': 'UBS POV IBIPIRA',
                'ativo': '1',
                'senha': 'TempReset9',
                'confirmar_senha': 'TempReset9',
                'deve_alterar_senha': '1',
            },
            follow_redirects=True,
        )
        reset_html = resp_reset.get_data(as_text=True)
        self.assertIn('Usuário atualizado com sucesso.', reset_html)
        self.assertNotIn('Redefinição solicitada', reset_html)

        # Coordenador entra com TempReset9, redefine para SenhaFinalCoord9 e acessa painel
        csrf = extract_csrf(reset_html)
        self.client.post('/logout', data={'csrf_token': csrf})
        resp_tmp = self._login('coord@mirador.gov.br', 'TempReset9')
        self.assertIn('Alterar Senha de Acesso', resp_tmp.get_data(as_text=True))

        csrf = extract_csrf(resp_tmp.get_data(as_text=True))
        resp_final = self.client.post(
            '/minha-senha',
            data={
                'csrf_token': csrf,
                'senha_atual': 'TempReset9',
                'nova_senha': 'SenhaFinalCoord9',
                'confirmar_senha': 'SenhaFinalCoord9',
            },
            follow_redirects=True,
        )
        self.assertIn('Senha alterada com sucesso!', resp_final.get_data(as_text=True))
        self.assertIn('UBS POV IBIPIRA', resp_final.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
