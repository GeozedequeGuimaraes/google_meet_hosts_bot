# google_meet_hosts_bot

Bot que automatiza a configuração de reuniões do Google Meet criadas pelo AVAMEC Interativo. Quando um evento novo aparece no Calendar, ele configura o Meet, adiciona os co-organizadores e avisa a equipe se algo der errado. Tudo sem ninguém precisar fazer isso na mão.

---

## O que o bot faz automaticamente

Quando roda, o bot olha uma janela de datas no Calendar e processa cada evento que ainda não foi tocado:

1. Verifica se o evento tem Google Meet. Se não tiver, pula.
2. Configura o espaço do Meet: abre o acesso para qualquer um entrar, ativa o relatório de presença e liga a gravação automática.
3. Lê os co-organizadores do evento. Ele verifica dois lugares: a lista de convidados do Calendar e a descrição do evento. Se encontrar emails na descrição que ainda não estão como convidados, adiciona no evento também.
4. Promove esses emails como co-host no Meet, dando a eles controles de host dentro da reunião.
5. Pinta o evento de uma cor no Calendar pra indicar o resultado. Amarelo significa que deu tudo certo com co-host, roxo significa que configurou o Meet mas não havia co-host pra adicionar e vermelho significa que algo falhou.
6. Se algo der errado, registra um incidente no dashboard e notifica a equipe pelo Discord.

Depois que as aulas terminam, um segundo job periódico entra no Drive, busca a gravação de cada reunião do dia pelo título e data, e manda o link direto no Discord pra equipe publicar no AVAMEC.

---

## O dashboard

O dashboard é a interface web do bot. Ele fica disponível o tempo todo enquanto o servidor está rodando e serve pra equipe acompanhar e controlar tudo.

**O que dá pra fazer pelo dashboard:**

- Disparar o bot manualmente sem precisar esperar o horário agendado
- Ver o placar de cada execução: quantos eventos foram processados, quantos deram certo e quantos falharam
- Ver todos os incidentes abertos com o motivo da falha, quando aconteceu e qual reunião foi afetada
- Reprocessar um incidente manualmente depois que o problema foi corrigido
- Encerrar incidentes que já foram resolvidos
- Excluir registros antigos que não precisam mais ficar no histórico
- Ver o histórico de incidentes encerrados
- Configurar os horários de execução automática, o calendário a monitorar, a janela de datas e o fuso horário
- Configurar o webhook do Discord para notificações de falha
- Configurar o email que recebe o relatório de execução
- Conectar e trocar a conta Google usada pelo bot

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

O bot verifica dois lugares no evento pra encontrar quem deve ser co-host: a lista de convidados do Calendar e a descrição do evento. O formato da descrição é livre, ele extrai qualquer endereço de email que encontrar no texto. Emails encontrados na descrição que ainda não estão como convidados são adicionados ao evento automaticamente antes de serem promovidos a co-host.

Os co-organizadores recebem papel de host dentro da reunião, o que dá a eles controles como silenciar participantes, remover e encerrar a reunião. Isso não aparece no campo Organizador do Calendar, é um papel do Meet em si.

---

## Um detalhe sobre o Meet API

Espaços do Meet criados automaticamente pelo Calendar só podem ser configurados via API pela mesma conta Workspace que os criou. Se o bot receber um erro 403 ao tentar configurar, ele cria um espaço novo diretamente pela Meet API e substitui o link no evento. O link muda no Calendar mas a reunião funciona normalmente para os participantes.

Em contas Google Workspace com licença Meet esse fluxo alternativo geralmente não acontece.

---

## O que falta implementar e depende de acesso ao AVAMEC

Essas funcionalidades foram projetadas mas não puderam ser concluídas porque dependem de recursos que só a equipe com acesso ao AVAMEC pode fornecer.

**Publicar gravações automaticamente na plataforma**

Hoje o bot encontra a gravação no Drive e manda o link pelo Discord pra equipe publicar manualmente. O fluxo completo seria o bot publicar sozinho no lugar certo dentro do AVAMEC. Para isso é necessário:

- Web Services API do Moodle habilitada na plataforma
- Token de acesso com permissão de criação de recursos
- Mapeamento entre o título do evento no Calendar e o ID do curso correspondente no Moodle

**Notificar o professor dentro do AVAMEC quando o email do co-host é inválido**

Quando o bot não consegue adicionar alguém como co-host porque o email não é Google, hoje o incidente aparece no dashboard e a equipe fica sabendo pelo Discord. O ideal seria o próprio AVAMEC notificar o professor que criou o evento, sem depender de canal externo.

O bot chegou a enviar um email automático direto para o endereço com problema, mas esse envio foi removido porque o canal mais adequado é uma notificação interna da plataforma. Para implementar isso é necessário:

- Um endpoint ou webhook do AVAMEC que o bot possa chamar com uma mensagem e o identificador do evento
- Ou acesso ao identificador do professor no sistema para construir a notificação no formato esperado

A mensagem que era enviada por email era esta:

> Não foi possível adicionar o seu e-mail como co-organizador da reunião no Google Meet. Isso ocorre porque o endereço informado não é vinculado a uma conta Google. Para que você possa acessar as opções de co-organização e gravação, informe um e-mail Gmail ou Google Workspace ao responsável pelo seu encontro.

**Mover gravações para uma pasta específica no Drive**

O Google Meet salva as gravações na pasta padrão do Drive do organizador. A API do Drive permite mover arquivos para qualquer pasta depois que são criados. Basta que a equipe defina qual pasta usar e forneça o ID dela.

---

## Estrutura do projeto

```
src/
  application/
    orchestrator.py          # fluxo principal do bot
    incident_service.py      # registro de falhas no dashboard
    recording_service.py     # busca gravações no Drive e notifica
    reprocessing_service.py  # reprocessamento manual de incidentes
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
  shared/
    notifications.py         # Discord e email
    scheduler.py             # agendamento automático
tests/
main.py                      # entrada pro modo agendado sem dashboard
```
