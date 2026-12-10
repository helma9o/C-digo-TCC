# DIGISUS Mirador

Sistema web em **Python (Flask) + SQLite** desenvolvido para o gerenciamento de cadastros de pacientes, controle de produção ambulatorial e auditoria automatizada de inconsistências do **Sistema Único de Saúde (SUS)** no município de **Mirador - MA**.

## Principais Funcionalidades

* **Autenticação e Segurança:**
  * Login de usuários com senhas armazenadas em hash seguro (`scrypt` / `pbkdf2:sha256`).
  * Proteção contra CSRF em todos os formulários e ações de escrita.
  * Controle de acesso por perfil (`admin_required` e `login_required`).
* **Auditoria e Monitoramento (`/painel`):**
  * Validação oficial de **CPF** (dígitos verificadores) e **Cartão Nacional de Saúde (CNS)** (regras definitivas `1/2` e provisórias `7/8/9` do Ministério da Saúde).
  * Detecção automática de **CPFs e Cartões SUS duplicados**, **produção órfã**, **produção duplicada** e **quantidades inválidas (`<= 0`)**.
  * Busca por nome/documento, filtros por status e validação, e paginação.
  * Exportação de todas as inconsistências em **CSV (UTF-8 com BOM)** para abertura direta no Excel.
* **Cadastro Completo de Pacientes (`/paciente/novo`):**
  * Criação, edição, ativação/inativação e exclusão segura (impede remoção quando há produção vinculada).
* **Gestão e Importação de Produção (`/producao`):**
  * Listagem com filtros por texto e intervalo de datas.
  * Lançamento manual e importação em lote via **CSV** (com download de planilha modelo e relatório linha a linha de erros).

## Estrutura do Projeto

```text
├── app/
│   ├── __init__.py          # Application Factory (create_app)
│   ├── __main__.py          # Execução local (python -m app)
│   ├── config.py            # Configurações via variáveis de ambiente
│   ├── db.py                # Conexão SQLite e criação/migração do schema
│   ├── audit.py             # Coleta de auditoria e sanitização CSV
│   ├── security.py          # Hash de senhas, CSRF e decorators de acesso
│   ├── validators.py        # Validação e formatação oficial de CPF e CNS
│   ├── routes/              # Blueprints (auth, painel, pacientes, producao)
│   ├── static/              # CSS e logotipo SVG institucional
│   └── templates/           # Templates Jinja2
├── tests/                   # Suíte de testes unitários e de integração
├── nginx/default.conf       # Proxy reverso para deploy com Docker
├── criar_banco.py           # Inicialização do banco SQLite
├── wsgi.py                  # Entrypoint WSGI (Gunicorn)
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── requirements-dev.txt
```

## Como Executar Localmente

1. Crie e ative um ambiente virtual Python:
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```
2. Instale as dependências:
   ```powershell
   pip install -r requirements.txt
   ```
3. Inicialize o banco de dados local:
   ```powershell
   python criar_banco.py
   ```
4. Defina a chave de sessão e inicie o servidor:
   ```powershell
   $env:FLASK_SECRET_KEY = "sua-chave-secreta-segura"
   python -m app
   ```
5. Acesse `http://127.0.0.1:5000` no navegador. No primeiro acesso sem administrador cadastrado, a tela de login exibirá o link para criar o primeiro administrador.

## Como Executar com Docker

```powershell
docker compose up --build
```

A aplicação ficará disponível em `http://localhost:8000` via Nginx + Gunicorn.

## Testes Automatizados

```powershell
python -m unittest discover -s tests -v
```
