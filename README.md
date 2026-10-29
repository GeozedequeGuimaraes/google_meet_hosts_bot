# google_meet_hosts_bot

Bot que automatiza a configuração de reuniões do Google Meet criadas pelo AVAMEC Interativo. Quando um evento novo aparece no Calendar, ele configura o Meet e adiciona quem precisa como co-organizador, sem ninguém precisar fazer isso na mão.

Tem um dashboard web pra acompanhar o que está acontecendo, ver falhas, reprocessar e disparar o bot manualmente quando precisar.

---

## O que ele faz

O bot olha uma janela de datas no Calendar. Todo evento que ainda não foi tocado ele processa: configura o espaço do Meet e promove os co-organizadores listados na descrição do evento. Quando termina, pinta o evento de uma cor no Calendar pra indicar o status. Amarelo significa sucesso com co-host, roxo significa sucesso sem co-host e vermelho significa que algo falhou.

Se algo der errado, vira um incidente no dashboard. A equipe pode ver o que falhou, encerrar manualmente ou pedir um reprocessamento.

---

## As credenciais do Google

Essa é a parte que exige mais atenção. O bot precisa de uma conta Google com acesso ao Calendar, Meet, Gmail e Drive, além de um projeto configurado no Google Cloud Console.

**Criando o projeto no Google Cloud**

Entra no [console.cloud.google.com](https://console.cloud.google.com), cria um projeto novo e habilita essas quatro APIs: Google Calendar API, Google Meet API, Gmail API e Google Drive API.

Depois vai em **APIs & Services > Credentials**, cria uma credencial do tipo **OAuth 2.0 Client ID** e escolhe **Web application**. Em "Authorized redirect URIs" coloca a URL do seu servidor com o caminho `/setup/callback`. Se for rodar local, adiciona `http://localhost:8000/setup/callback`.

Baixa o JSON gerado. Esse é o `credentials.json` que o bot vai usar.

**Qual conta usar**

O bot autentica com OAuth de usuário, não com conta de serviço. Ele age como se fosse uma pessoa. Essa pessoa precisa ter acesso aos eventos do Calendar que o bot vai processar. O mais simples é usar a conta que cria os eventos, ou uma conta que esteja como organizadora deles.

---

## Rodando local

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

uvicorn src.presentation.dashboard:app --reload
```

Abre `http://localhost:8000`. Na aba **Conexão Google** faz o upload do `credentials.json` e clica em **Autorizar com o Google**. O fluxo OAuth do Google abre, você aprova e o token fica salvo. A partir daí o bot já consegue rodar.

---

## Hospedando no Render

O projeto tem um `render.yaml` pronto. Conecta o repositório no [render.com](https://render.com) e ele configura o serviço automaticamente.

O passo manual é passar as credenciais como variáveis de ambiente, já que fazer upload de arquivos em produção não é prático. Converte os arquivos pra base64 assim:

```bash
base64 -i credentials.json | tr -d '\n'
base64 -i token.json | tr -d '\n'
```

Cola os valores nas variáveis `GOOGLE_CREDENTIALS_B64` e `GOOGLE_TOKEN_B64` nas configurações do Render em Settings > Environment. O bot detecta essas variáveis e escreve os arquivos automaticamente quando sobe.

**Banco de dados:** no plano gratuito do Render o filesystem é efêmero e o banco SQLite some a cada novo deploy. Para manter o histórico de incidentes adiciona um Persistent Disk nas configurações do serviço e aponta a variável `INCIDENTS_DB` para o caminho dentro dele.

**Acesso ao dashboard:** por padrão é aberto. Para proteger com login define `DASHBOARD_USERNAME` e `DASHBOARD_PASSWORD` e remove `DASHBOARD_ALLOW_ANONYMOUS`.

---

## Variáveis de ambiente

| Variável | Padrão | O que faz |
|---|---|---|
| `GOOGLE_CREDENTIALS_B64` | | `credentials.json` em base64 |
| `GOOGLE_TOKEN_B64` | | `token.json` em base64 |
| `CREDENTIALS_PATH` | `credentials.json` | Caminho pro credentials.json |
| `TOKEN_PATH` | `token.json` | Caminho pro token.json |
| `CALENDAR_ID` | `primary` | ID do calendário a monitorar |
| `DAYS_AHEAD` | `1` | Quantos dias à frente o bot olha |
| `DAYS_BEHIND` | `0` | Quantos dias atrás o bot olha |
| `TIMEZONE` | `America/Recife` | Fuso horário |
| `DRY_RUN` | `false` | Simula sem modificar nada quando `true` |
| `INCIDENTS_DB` | `data/incidents.db` | Caminho do banco SQLite |
| `REPORT_EMAIL` | | E-mail que recebe relatório de falhas |
| `DASHBOARD_USERNAME` | | Usuário do login do dashboard |
| `DASHBOARD_PASSWORD` | | Senha do login do dashboard |
| `DASHBOARD_ALLOW_ANONYMOUS` | `true` | Permite acesso sem login |

---

## Co-organizadores

O bot lê a descrição do evento no Calendar pra saber quem adicionar como co-host. O formato é livre, ele extrai qualquer endereço de e-mail que encontrar no texto. Se a descrição estiver vazia, ele configura o Meet mas não adiciona ninguém.

Os co-organizadores recebem papel de host dentro da reunião, o que dá a eles controles como silenciar participantes, remover e encerrar a reunião. Isso não aparece no campo Organizador do Calendar, é um papel do Meet em si.

---

## Um detalhe sobre o Meet API

Espaços do Meet criados automaticamente pelo Calendar só podem ser configurados via API pela mesma conta Workspace que os criou. Se o bot receber um erro 403 ao tentar configurar, ele cria um espaço novo diretamente pela Meet API e substitui o link no evento. O link muda no Calendar mas a reunião funciona normalmente para os participantes.

Em contas Google Workspace com licença Meet esse fluxo alternativo geralmente não acontece.

---

## Ideias para versões futuras

**Notificação interna no AVAMEC quando o e-mail do co-organizador é inválido**

Hoje, quando o bot não consegue adicionar alguém como co-host por causa de um e-mail que não é Google, o incidente aparece no dashboard e a equipe de assessoria fica sabendo pelo Discord. O próximo passo natural seria notificar o professor diretamente dentro do AVAMEC, sem depender de canais externos.

O bot chegou a enviar um e-mail automático para o endereço com problema com o seguinte conteúdo:

> Assunto: Configuração de reunião no Google Meet — AVAMEC Interativo
>
> Identificamos que não foi possível adicionar o seu e-mail como coorganizador(a) da reunião no Google Meet. Isso ocorre porque o endereço informado não é vinculado a uma conta Google (Gmail ou Google Workspace). Para que você tenha acesso às opções de coorganização e gravação, pedimos que informe um e-mail Gmail ou institucional Google ao responsável pelo seu encontro.
>
> Atenciosamente, Equipe de Assessoria Pedagógica — V-Lab UFPE

Esse envio foi removido porque o canal mais adequado é uma notificação dentro do próprio AVAMEC, chegando direto para o professor do encontro. Para isso a equipe do AVAMEC precisaria expor algum dos seguintes recursos:

- Um endpoint de webhook que o bot possa chamar com o `event_id` e uma mensagem
- Um canal de notificação interna da plataforma com uma API de envio
- Ou acesso ao identificador do professor no sistema para que o bot possa construir a notificação no formato esperado

---

## Estrutura do projeto

```
src/
  application/
    orchestrator.py          # fluxo principal
    incident_service.py      # registro de falhas
  infrastructure/google/
    auth.py                  # OAuth2
    calendar_gateway.py      # leitura e escrita de eventos
    meet_gateway.py          # configuração de espaços e co-hosts
    gmail_gateway.py         # envio de e-mails
    color_state.py           # cores de status no Calendar
  presentation/
    dashboard.py             # API FastAPI + dashboard web
    templates/index.html
    static/
tests/
main.py                      # entrada pro modo agendado
```
