from contextlib import closing
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from app import create_app
from app.db import init_db
from app.validators import formatar_cartao_sus
from tests.test_validators import gerar_cns_definitivo, gerar_cns_provisorio


def extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if not match:
        raise AssertionError('Token CSRF não encontrado no HTML.')
    return match.group(1)


class TestAppFlows(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_file = Path(self.tmpdir.name) / 'test.db'
        init_db(self.db_file)
        self.app = create_app({
            'TESTING': True,
            'SECRET_KEY': 'test-secret-key-phase2',
            'DB_PATH': str(self.db_file),
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _register_admin(self, nome='Admin Teste', email='admin@mirador.gov.br', senha='SenhaForte123!'):
        resp = self.client.get('/cadastro')
        self.assertEqual(resp.status_code, 200)
        csrf = extract_csrf(resp.get_data(as_text=True))
        return self.client.post(
            '/cadastro',
            data={
                'csrf_token': csrf,
                'nome': nome,
                'email': email,
                'senha': senha,
                'confirmar_senha': senha,
            },
            follow_redirects=True,
        )

    def _login(self, username='admin@mirador.gov.br', password='SenhaForte123!'):
        resp = self.client.get('/login')
        self.assertEqual(resp.status_code, 200)
        csrf = extract_csrf(resp.get_data(as_text=True))
        return self.client.post(
            '/login',
            data={
                'csrf_token': csrf,
                'username': username,
                'password': password,
            },
            follow_redirects=True,
        )

    def _create_ubs_operator(self, nome='Operador UBS', email='operador@mirador.gov.br', ubs='UBS PASTORA SIQUEIRA', senha='SenhaForte123!'):
        resp = self.client.get('/usuarios/novo')
        self.assertEqual(resp.status_code, 200)
        csrf = extract_csrf(resp.get_data(as_text=True))
        return self.client.post(
            '/usuarios/novo',
            data={
                'csrf_token': csrf,
                'nome': nome,
                'email': email,
                'role': 'ubs_admin',
                'ubs': ubs,
                'ativo': '1',
                'senha': senha,
                'confirmar_senha': senha,
            },
            follow_redirects=True,
        )

    def test_health_endpoint(self):
        resp = self.client.get('/health')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {'status': 'ok'})

    def test_static_css_served(self):
        resp = self.client.get('/static/css/style.css')
        try:
            self.assertEqual(resp.status_code, 200)
            self.assertIn('.panel-container', resp.get_data(as_text=True))
        finally:
            resp.close()

    def test_private_routes_require_login(self):
        for route in ('/painel', '/contagem_duplicados', '/paciente/novo', '/usuarios'):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 302)
            self.assertIn('/login', resp.headers['Location'])

    def test_bootstrap_admin_csrf_and_password_hashing(self):
        resp = self.client.get('/login')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Primeiro acesso? Cadastre o administrador', resp.get_data(as_text=True))

        # Sem token CSRF -> 400
        resp = self.client.post('/cadastro', data={
            'nome': 'Admin',
            'email': 'a@b.com',
            'senha': 'Password123',
            'confirmar_senha': 'Password123',
        })
        self.assertEqual(resp.status_code, 400)

        # Senha curta rejeitada e formulário preservado
        resp = self.client.get('/cadastro')
        csrf = extract_csrf(resp.get_data(as_text=True))
        resp = self.client.post('/cadastro', data={
            'csrf_token': csrf,
            'nome': 'Admin Curto',
            'email': 'curto@mirador.gov.br',
            'senha': '123',
            'confirmar_senha': '123',
        })
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('pelo menos 8 caracteres', body)
        self.assertIn('Admin Curto', body)

        # Cadastro válido
        resp = self._register_admin(email='Admin@Mirador.gov.br')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Administrador cadastrado com sucesso!', body)
        self.assertIn('alert-success', body)
        self.assertNotIn('Primeiro acesso? Cadastre o administrador', body)

        with closing(sqlite3.connect(self.db_file)) as conn:
            email, senha, role = conn.execute('SELECT email, senha, role FROM usuarios').fetchone()
            self.assertEqual(email, 'admin@mirador.gov.br')
            self.assertEqual(role, 'admin_geral')
            self.assertNotEqual(senha, 'SenhaForte123!')
            self.assertTrue(senha.startswith(('scrypt:', 'pbkdf2:')))

        # Sem login, /cadastro passa a redirecionar para /login
        resp = self.client.get('/cadastro')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers['Location'])

    def test_login_painel_paciente_e_logout(self):
        self._register_admin()
        resp = self._login()
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Usuário logado: <strong>Admin Teste</strong> (administrador)', body)
        self.assertIn('Bem-vindo(a), Admin Teste!', body)

        # /contagem_duplicados em JSON
        resp = self.client.get('/contagem_duplicados')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {
            'valores_cpfs_duplicados': 0,
            'total_registros_cpfs_duplicados': 0,
            'valores_sus_duplicados': 0,
            'total_registros_sus_duplicados': 0,
        })

        # Admin Geral cria operador de UBS e faz login como operador para cadastrar pacientes
        self._create_ubs_operator()
        csrf = extract_csrf(self.client.get('/painel').get_data(as_text=True))
        self.client.post('/logout', data={'csrf_token': csrf})
        self._login(username='operador@mirador.gov.br', password='SenhaForte123!')

        # CNS inválido rejeitado preservando dados
        cns_prov = gerar_cns_provisorio('70000000000001')
        cns_def = gerar_cns_definitivo('12345678901')
        resp = self.client.get('/paciente/novo')
        csrf = extract_csrf(resp.get_data(as_text=True))
        resp = self.client.post('/paciente/novo', data={
            'csrf_token': csrf,
            'nome': 'Maria Silva',
            'cpf': '529.982.247-25',
            'cartao_sus': '300000000000000',
            'data_nascimento': '1990-05-10',
            'status': 'Ativo',
        })
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Cartão SUS inválido', body)
        self.assertIn('Maria Silva', body)

        # Cadastro válido de paciente vinculado automaticamente à UBS do operador
        csrf = extract_csrf(body)
        resp = self.client.post('/paciente/novo', data={
            'csrf_token': csrf,
            'nome': 'Maria Silva',
            'cpf': '529.982.247-25',
            'cartao_sus': cns_prov,
            'data_nascimento': '1990-05-10',
            'status': 'Ativo',
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('Paciente cadastrado com sucesso.', body)
        self.assertIn('529.982.247-25', body)
        self.assertIn(formatar_cartao_sus(cns_prov), body)

        # Duplicidade bloqueada (contagem permanece 1)
        resp = self.client.get('/paciente/novo')
        csrf = extract_csrf(resp.get_data(as_text=True))
        resp = self.client.post('/paciente/novo', data={
            'csrf_token': csrf,
            'nome': 'Outra Maria',
            'cpf': '52998224725',
            'cartao_sus': cns_def,
            'status': 'Ativo',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Já existe um paciente cadastrado', resp.get_data(as_text=True))
        with closing(sqlite3.connect(self.db_file)) as conn:
            count, ubs = conn.execute('SELECT COUNT(*), MAX(ubs) FROM pacientes').fetchone()
            self.assertEqual(count, 1)
            self.assertEqual(ubs, 'UBS PASTORA SIQUEIRA')

        # Logout via POST
        resp = self.client.get('/painel')
        csrf = extract_csrf(resp.get_data(as_text=True))
        resp = self.client.post('/logout', data={'csrf_token': csrf}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Logout efetuado com sucesso.', resp.get_data(as_text=True))
        self.assertEqual(self.client.get('/painel').status_code, 302)

    def test_painel_inconsistencias_producao(self):
        self._register_admin()
        self._login()

        cns_def = gerar_cns_definitivo('12345678901')
        with closing(sqlite3.connect(self.db_file)) as conn:
            conn.execute('PRAGMA foreign_keys = OFF')
            conn.execute(
                "INSERT INTO pacientes (id, nome, cpf, cartao_sus, status, ubs) VALUES (1, 'João', '52998224725', ?, 'Ativo', 'UBS PASTORA SIQUEIRA')",
                (cns_def,),
            )
            conn.execute(
                "INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (1, '2026-12-01', 'Consulta', 1, 'UBS PASTORA SIQUEIRA')"
            )
            conn.execute(
                "INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (1, '2026-12-01', 'Consulta', 1, 'UBS PASTORA SIQUEIRA')"
            )
            conn.execute(
                "INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (1, '2026-12-02', 'Exame', 0, 'UBS PASTORA SIQUEIRA')"
            )
            conn.execute(
                "INSERT INTO producao (paciente_id, data_atendimento, servico, quantidade, ubs) VALUES (999, '2026-12-03', 'Vacina', 1, 'UBS PASTORA SIQUEIRA')"
            )
            conn.commit()

        resp = self.client.get('/painel')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn('sem paciente válido (paciente_id=999)', body)
        self.assertIn('Produção duplicada para paciente 1 em 2026-12-01 serviço &#34;Consulta&#34; (2 registros)', body)
        self.assertIn('com quantidade inválida (0)', body)

    def test_legacy_plaintext_migration_and_non_admin_rbac(self):
        self._register_admin()

        with closing(sqlite3.connect(self.db_file)) as conn:
            conn.execute(
                "INSERT INTO usuarios (nome, email, senha, is_admin, role, ubs, ativo) VALUES (?, ?, ?, ?, ?, ?, ?)",
                ('Operador Legado', 'legado@mirador.gov.br', 'senhaantiga', 0, 'ubs_admin', 'UBS PASTORA SIQUEIRA', 1),
            )
            conn.commit()

        resp = self._login(username='legado@mirador.gov.br', password='senhaantiga')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Operador Legado', resp.get_data(as_text=True))

        with closing(sqlite3.connect(self.db_file)) as conn:
            upgraded = conn.execute(
                "SELECT senha FROM usuarios WHERE email = 'legado@mirador.gov.br'"
            ).fetchone()[0]
            self.assertNotEqual(upgraded, 'senhaantiga')
            self.assertTrue(upgraded.startswith(('scrypt:', 'pbkdf2:')))

        # Operador de UBS não pode acessar /cadastro nem /usuarios
        for admin_route in ('/cadastro', '/usuarios', '/usuarios/novo'):
            resp = self.client.get(admin_route)
            self.assertEqual(resp.status_code, 302)
            self.assertIn('/painel', resp.headers['Location'])


if __name__ == '__main__':
    unittest.main()
