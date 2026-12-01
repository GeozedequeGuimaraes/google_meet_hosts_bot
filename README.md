# google_meet_hosts_bot

Bot que automatiza a configuração de reuniões do Google Meet criadas pelo AVAMEC Interativo. Quando um evento novo aparece no Calendar, ele configura o Meet, adiciona os co-organizadores e avisa a equipe se algo der errado.

---

## O que o bot faz

Quando roda, o bot olha uma janela de datas no Calendar e processa cada evento que ainda não foi tocado:

1. Verifica se o evento tem Google Meet. Se não tiver, pula.
2. Configura o espaço do Meet: abre o acesso para qualquer um entrar, ativa o relatório de presença e liga a gravação automática.
3. Lê os co-organizadores em dois lugares: a lista de convidados do Calendar e a descrição do evento. Se encontrar emails na descrição que ainda não estão como convidados, adiciona no evento também.
4. Promove esses emails como co-host no Meet.
5. Pinta o evento no Calendar pra indicar o resultado. Amarelo deu certo com co-host, roxo configurou o Meet mas não havia co-host, vermelho algo falhou.
6. Se algo der errado, registra um incidente no dashboard e notifica a equipe pelo Discord.

Depois que as aulas terminam, um segundo job entra no Drive, busca a gravação de cada reunião pelo título e data, e manda o link no Discord pra equipe publicar no AVAMEC.

---

## Dashboard

Interface web do bot. Fica disponível enquanto o servidor está rodando.

Pelo dashboard dá pra disparar o bot manualmente, ver o placar de cada execução, acompanhar incidentes abertos com o motivo da falha, reprocessar ou encerrar incidentes, configurar horários e calendário, e conectar ou trocar a conta Google usada pelo bot.

---

## Login e acesso

O dashboard tem dois perfis: **admin** e **membro**. O admin cria e desativa acessos para outros membros e vê o histórico de quem entrou no sistema. Os membros acessam o dashboard normalmente, sem a parte de gestão de usuários.

**Primeiro acesso**

Na primeira vez que o servidor sobe, ele cria o usuário admin automaticamente. Se as variáveis `ADMIN_USERNAME` e `ADMIN_PASSWORD` estiverem configuradas, usa elas. Se não estiverem, gera uma senha aleatória e imprime no log. Essa é a única vez que ela aparece.

```
*** PRIMEIRO ACESSO — GUARDE ESSA SENHA ***
Usuário: admin
Senha:   <senha-gerada-automaticamente>
```

Depois de entrar como admin, vai até a aba **Membros** na barra lateral pra criar acesso pra outros membros.

---

## Credenciais do Google

O bot precisa de uma conta Google com acesso ao Calendar, Meet, Gmail e Drive, e de um projeto no Google Cloud Console.

Entra no [console.cloud.google.com](https://console.cloud.google.com) e cria um projeto novo. Com o projeto selecionado, vai em **APIs & Services > Library** e habilita uma por uma: Google Calendar API, Google Meet API, Gmail API e Google Drive API.

Depois vai em **APIs & Services > Credentials**, cria uma credencial **OAuth 2.0 Client ID** do tipo **Web application** e em "Authorized redirect URIs" coloca a URL do servidor com o caminho `/setup/callback`. Rodando local, adiciona `http://localhost:8000/setup/callback`.

Baixa o JSON gerado. Esse é o `credentials.json` que o bot vai usar.

O bot autentica com OAuth de usuário, agindo como se fosse uma pessoa. Essa pessoa precisa ter acesso aos eventos do Calendar que o bot vai processar. O mais simples é usar a conta que cria os eventos, ou uma conta que esteja como organizadora deles.

---

## Rodando local

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# edita o .env com suas credenciais

uvicorn src.presentation.dashboard:app --reload
```

O projeto carrega o `.env` automaticamente. Abre `http://localhost:8000`, faz login, vai na aba **Conexão Google**, faz upload do `credentials.json` e clica em **Autorizar com o Google**. O token fica salvo e o bot já consegue rodar.

---

## Verificando se está funcionando

Antes de colocar em operação, vale confirmar que o bot realmente consegue adicionar co-hosts. Isso depende da edição do Google Workspace da instituição.

1. Cria um evento de teste no Calendar com Google Meet
2. Adiciona um segundo email Google como convidado
3. Roda o bot manualmente pelo dashboard ou via terminal:

```bash
ADMIN_USERNAME=admin ADMIN_PASSWORD=suasenha .venv/bin/python3 -c "
from src.shared.config import load_config
from src.infrastructure.google.auth import construir_servicos
from src.application.orchestrator import rodar_bot

config = load_config()
cal, meet, gmail, drive = construir_servicos(config.credentials_path, config.token_path)
print(rodar_bot(cal, meet, gmail, config))
"
```

4. Entra na reunião Meet pelo segundo email
5. Clica nos três pontos do participante. Se aparecer **"Remover como co-organizador"** ou ele já estiver com o badge, está funcionando

Um erro 403 no log significa que a conta não tem permissão pra gerenciar esse espaço do Meet, geralmente porque a edição do Workspace não inclui esse recurso.

---

## Hospedando no Render

O projeto tem um `render.yaml` pronto. Conecta o repositório no [render.com](https://render.com) e ele configura o serviço automaticamente.

O passo manual é passar as credenciais como variáveis de ambiente:

```bash
base64 -i credentials.json | tr -d '\n'
base64 -i token.json | tr -d '\n'
```

Cola os valores nas variáveis `GOOGLE_CREDENTIALS_B64` e `GOOGLE_TOKEN_B64` em **Settings > Environment**.

O plano gratuito do Render tem filesystem efêmero, então o banco SQLite some a cada deploy. Para manter o histórico, adiciona um Persistent Disk e aponta `INCIDENTS_DB` para o caminho dentro dele. Para produção de verdade, o ideal é migrar para PostgreSQL.

---

## Variáveis de ambiente

O `.env.example` na raiz tem todas as variáveis com comentários. Copia para `.env` e preenche antes de rodar.

**Bot e dashboard**

| Variável | Padrão | O que faz |
|---|---|---|
| `ADMIN_USERNAME` | `admin` | Usuário do primeiro admin |
| `ADMIN_PASSWORD` | gerada automaticamente | Senha do primeiro admin |
| `SESSION_SECRET` | gerada automaticamente | Chave de sessão. Defina um valor fixo em produção para não invalidar sessões a cada reinício |
| `DASHBOARD_ALLOWED_EMAILS` | | Emails autorizados separados por vírgula. Quando preenchido ativa o modo OTP no lugar de senha |
| `CALENDAR_ID` | `primary` | ID do calendário a monitorar |
| `DAYS_AHEAD` | `1` | Quantos dias à frente o bot olha |
| `DAYS_BEHIND` | `0` | Quantos dias atrás o bot olha |
| `TIMEZONE` | `America/Recife` | Fuso horário |
| `DRY_RUN` | `false` | Simula sem modificar nada quando `true` |
| `INCIDENTS_DB` | `data/incidents.db` | Caminho do banco SQLite |
| `REPORT_EMAIL` | | E-mail que recebe relatório de falhas |

**Google (produção)**

| Variável | O que faz |
|---|---|
| `GOOGLE_CREDENTIALS_B64` | `credentials.json` em base64 |
| `GOOGLE_TOKEN_B64` | `token.json` em base64 |
| `CREDENTIALS_PATH` | Caminho local pro credentials.json |
| `TOKEN_PATH` | Caminho local pro token.json |

**Integração AVAMEC (opcional)**

| Variável | Padrão | O que faz |
|---|---|---|
| `AVAMEC_DB_HOST` | | Endereço do banco MySQL. Deixe vazio para desativar |
| `AVAMEC_DB_PORT` | `3306` | Porta do banco |
| `AVAMEC_DB_NAME` | `redu_database` | Nome do banco |
| `AVAMEC_DB_USER` | | Usuário com permissão SELECT |
| `AVAMEC_DB_PASSWORD` | | Senha do usuário |
| `AVAMEC_DB_SSL_CA` | | Caminho para o certificado CA, recomendado em rede pública |

---

## Co-organizadores

O bot verifica dois lugares no evento pra encontrar quem deve ser co-host: a lista de convidados do Calendar e a descrição do evento. O formato da descrição é livre, ele extrai qualquer endereço de email que encontrar no texto. Emails encontrados na descrição que ainda não estão como convidados são adicionados ao evento antes de serem promovidos a co-host.

---

## Um detalhe sobre o Meet API

Espaços do Meet criados automaticamente pelo Calendar só podem ser configurados via API pela mesma conta Workspace que os criou. Se o bot receber um erro 403, ele cria um espaço novo diretamente pela Meet API e substitui o link no evento. O link muda no Calendar mas a reunião funciona normalmente.

---

## Integração com o banco AVAMEC

O bot trabalha com três cenários de co-host:

**Email válido no evento:** o bot pega o email do Calendar, configura o Meet e adiciona a pessoa como co-host diretamente.

**Email inválido:** o bot tenta adicionar, falha, e precisa avisar alguém. Pra saber quem avisar, consulta o banco do AVAMEC pra descobrir quem criou o evento e manda um email pedindo pra atualizar o endereço.

**Evento sem email:** o bot consulta o banco pra descobrir o criador do evento e usa o email dele como co-host.

O primeiro cenário funciona sem o banco. Os outros dois dependem da integração — sem ela o bot configura o Meet mas não resolve os casos incompletos nem notifica ninguém.

Antes de buscar uma gravação no Drive, o bot também verifica no banco se ela já foi publicada no AVAMEC pra evitar reprocessamento.

**Testando localmente com o dump**

```bash
# Sobe o MySQL local
docker compose -f docker-compose.avamec.yml up -d

# Restaura o dump (aguarda ~20s o MySQL inicializar)
docker compose -f docker-compose.avamec.yml exec -T db \
  mysql -uroot -proot redu_database \
  < /caminho/para/redu_backup.sql

# No .env, preenche:
# AVAMEC_DB_HOST=127.0.0.1
# AVAMEC_DB_PORT=3307
# AVAMEC_DB_USER=bot_readonly
# AVAMEC_DB_PASSWORD=bot_readonly
```

Em produção, o administrador do banco do AVAMEC precisa criar um usuário somente leitura e liberar o acesso ao IP do servidor. Se a conexão for via rede pública, configura também o `AVAMEC_DB_SSL_CA`.

---

## O que ainda falta implementar

**Publicar gravações automaticamente no AVAMEC:** hoje o bot manda o link pelo Discord pra equipe publicar manualmente. O fluxo completo precisaria de acesso de escrita ao banco do AVAMEC ou da Web Services API do Moodle habilitada, além do mapeamento entre o título do evento no Calendar e o ID do curso.

**Mover gravações para uma pasta específica no Drive:** o Meet salva as gravações na pasta padrão do organizador. A API do Drive permite mover depois que são criadas. Basta definir qual pasta usar e fornecer o ID dela pelo dashboard.

**Separar o agendador do servidor web:** hoje o bot roda como job agendado dentro do mesmo processo que serve o dashboard. Funciona, mas se o servidor web cair o agendador vai junto. A separação correta seria dois processos independentes, o que no Render significa dois serviços separados no `render.yaml`.

---

## Estrutura do projeto

```
src/
  application/
    orchestrator.py          # fluxo principal do bot
    incident_service.py      # registro de falhas no dashboard
    recording_service.py     # busca gravações no Drive e notifica
    reprocessing_service.py  # reprocessamento manual de incidentes
  infrastructure/
    google/
      auth.py                # OAuth2
      calendar_gateway.py    # leitura e escrita de eventos
      meet_gateway.py        # configuração de espaços e co-hosts
      gmail_gateway.py       # envio de e-mails
      color_state.py         # cores de status no Calendar
    avamec/
      gateway.py               # leitura do banco MySQL do AVAMEC
    persistence/
      incident_repository.py   # acesso ao banco de incidentes
      settings_repository.py   # configurações persistidas
      user_repository.py       # usuários do dashboard
      access_log_repository.py # histórico de acessos
  migrations/
    runner.py                # sistema de migrations do SQLite
  presentation/
    dashboard.py             # API FastAPI + autenticação
    templates/index.html
    static/
  shared/
    notifications.py         # Discord, email e webhooks
    scheduler.py             # agendamento automático
    config.py                # carregamento de configuração
tests/
main.py                      # entrada pro modo agendado sem dashboard
```
