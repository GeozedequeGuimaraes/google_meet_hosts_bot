# google_meet_hosts_bot

Bot que automatiza a configuração de reuniões do Google Meet criadas pelo AVAMEC Interativo. Quando um evento novo aparece no Calendar, ele configura o Meet, adiciona os co-organizadores e avisa a equipe se algo der errado. Tudo sem ninguém precisar fazer isso na mão.

---

## O que o bot faz automaticamente

Quando roda, o bot olha uma janela de datas no Calendar e processa cada evento que ainda não foi tocado:

1. Verifica se o evento tem Google Meet. Se não tiver, pula.
2. Configura o espaço do Meet: abre o acesso para qualquer um entrar, ativa o relatório de presença e liga a gravação automática.
3. Lê os co-organizadores do evento em dois lugares: a lista de convidados do Calendar e a descrição do evento. Se encontrar emails na descrição que ainda não estão como convidados, adiciona no evento também.
4. Promove esses emails como co-host no Meet, dando a eles controles de host dentro da reunião.
5. Pinta o evento de uma cor no Calendar pra indicar o resultado. Amarelo significa que deu tudo certo com co-host, roxo significa que configurou o Meet mas não havia co-host pra adicionar e vermelho significa que algo falhou.
6. Se algo der errado, registra um incidente no dashboard e notifica a equipe pelo Discord.

Depois que as aulas terminam, um segundo job periódico entra no Drive, busca a gravação de cada reunião pelo título e data, e manda o link no Discord pra equipe publicar no AVAMEC.

---

## O dashboard

O dashboard é a interface web do bot. Fica disponível o tempo todo enquanto o servidor está rodando e serve pra equipe acompanhar e controlar tudo.

**O que dá pra fazer pelo dashboard:**

- Disparar o bot manualmente sem precisar esperar o horário agendado
- Ver o placar de cada execução: quantos eventos foram processados, quantos deram certo e quantos falharam
- Ver todos os incidentes abertos com o motivo da falha, quando aconteceu e qual reunião foi afetada
- Reprocessar um incidente manualmente depois que o problema foi corrigido
- Encerrar e excluir incidentes
- Configurar os horários de execução automática, o calendário a monitorar, a janela de datas e o fuso horário
- Configurar notificações pelo Discord
- Conectar e trocar a conta Google usada pelo bot

---

## Login e acesso

O dashboard tem controle de acesso com dois perfis: **admin** e **membro**.

O admin é o responsável pelo setor. Ele é o único que pode criar e desativar acessos para outros membros, e o único que vê o histórico de quem entrou no sistema e quando. Os membros só acessam o dashboard normalmente — sem a parte de gestão de usuários.

**Primeiro acesso**

Na primeira vez que o servidor sobe, ele cria o usuário admin automaticamente. Se as variáveis `ADMIN_USERNAME` e `ADMIN_PASSWORD` estiverem configuradas, usa elas. Se não estiverem, gera uma senha aleatória e imprime no log — essa é a única vez que ela aparece.

```
*** PRIMEIRO ACESSO — GUARDE ESSA SENHA ***
Usuário: admin
Senha:   xK9mP2vQnR4wL
```

**Criando acesso para outros membros**

Depois de entrar como admin, vai até a aba **Membros** na barra lateral. Preenche o nome de usuário e a senha e clica em **Criar acesso**. O membro entra com as credenciais que você definir, sem precisar de nenhuma configuração adicional.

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

ADMIN_USERNAME=admin ADMIN_PASSWORD=suasenha uvicorn src.presentation.dashboard:app --reload
```

Abre `http://localhost:8000` e faz login com as credenciais que você definiu. Na aba **Conexão Google** faz o upload do `credentials.json` e clica em **Autorizar com o Google**. O fluxo OAuth do Google abre, você aprova e o token fica salvo. A partir daí o bot já consegue rodar.

---

## Como verificar se está funcionando

Antes de colocar em operação, vale confirmar que o bot realmente consegue adicionar co-hosts — isso depende da edição do Google Workspace da instituição e só dá pra saber testando com a conta real.

1. Cria um evento de teste no Calendar com Google Meet
2. Adiciona um segundo email Google como convidado
3. Roda o bot manualmente pelo botão no dashboard ou via terminal:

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
5. Clica nos três pontos do participante — se aparecer **"Remover como co-organizador"** ou ele já estiver com o badge de co-organizador, está funcionando

Se não funcionar, o log vai dizer o motivo. Um erro 403 significa que a conta não tem permissão para gerenciar esse espaço do Meet — o que geralmente indica que a edição do Workspace não inclui esse recurso.

---

## Hospedando no Render

O projeto tem um `render.yaml` pronto. Conecta o repositório no [render.com](https://render.com) e ele configura o serviço automaticamente.

O passo manual é passar as credenciais como variáveis de ambiente. Converte os arquivos pra base64 assim:

```bash
base64 -i credentials.json | tr -d '\n'
base64 -i token.json | tr -d '\n'
```

Cola os valores nas variáveis `GOOGLE_CREDENTIALS_B64` e `GOOGLE_TOKEN_B64` nas configurações do serviço em **Settings > Environment**.

**Banco de dados:** o plano gratuito do Render tem filesystem efêmero — o banco SQLite some a cada deploy. Para manter o histórico de incidentes, adiciona um Persistent Disk nas configurações do serviço e aponta a variável `INCIDENTS_DB` para o caminho dentro dele. Para produção de verdade, o ideal é migrar para um banco PostgreSQL externo.

---

## Variáveis de ambiente

| Variável | Padrão | O que faz |
|---|---|---|
| `ADMIN_USERNAME` | `admin` | Usuário do primeiro admin criado na inicialização |
| `ADMIN_PASSWORD` | gerada automaticamente | Senha do primeiro admin |
| `GOOGLE_CREDENTIALS_B64` | | `credentials.json` em base64 (produção) |
| `GOOGLE_TOKEN_B64` | | `token.json` em base64 (produção) |
| `CREDENTIALS_PATH` | `credentials.json` | Caminho pro credentials.json |
| `TOKEN_PATH` | `token.json` | Caminho pro token.json |
| `CALENDAR_ID` | `primary` | ID do calendário a monitorar |
| `DAYS_AHEAD` | `1` | Quantos dias à frente o bot olha |
| `DAYS_BEHIND` | `0` | Quantos dias atrás o bot olha |
| `TIMEZONE` | `America/Recife` | Fuso horário |
| `DRY_RUN` | `false` | Simula sem modificar nada quando `true` |
| `INCIDENTS_DB` | `data/incidents.db` | Caminho do banco SQLite |
| `REPORT_EMAIL` | | E-mail que recebe relatório de falhas |

---

## Co-organizadores

O bot verifica dois lugares no evento pra encontrar quem deve ser co-host: a lista de convidados do Calendar e a descrição do evento. O formato da descrição é livre — ele extrai qualquer endereço de email que encontrar no texto. Emails encontrados na descrição que ainda não estão como convidados são adicionados ao evento automaticamente antes de serem promovidos a co-host.

Os co-organizadores recebem papel de host dentro da reunião, o que dá a eles controles como silenciar participantes, remover pessoas e encerrar a reunião. Isso não aparece no campo Organizador do Calendar, é um papel do Meet em si.

---

## Um detalhe sobre o Meet API

Espaços do Meet criados automaticamente pelo Calendar só podem ser configurados via API pela mesma conta Workspace que os criou. Se o bot receber um erro 403 ao tentar configurar, ele cria um espaço novo diretamente pela Meet API e substitui o link no evento. O link muda no Calendar mas a reunião funciona normalmente para os participantes.

---

## O que ainda falta implementar

Essas funcionalidades foram projetadas mas dependem de acesso ou informações que ainda não estão disponíveis.

**Publicar gravações automaticamente no AVAMEC**

Hoje o bot encontra a gravação no Drive e manda o link pelo Discord pra equipe publicar manualmente. O fluxo completo seria o bot publicar sozinho no lugar certo dentro do AVAMEC. Para isso é necessário:

- Web Services API do Moodle habilitada na plataforma
- Token de acesso com permissão de criação de recursos
- Mapeamento entre o título do evento no Calendar e o ID do curso correspondente no Moodle

**Notificar o professor dentro do AVAMEC quando o email do co-host é inválido**

Quando o bot não consegue adicionar alguém como co-host porque o email não é Google, o incidente aparece no dashboard e a equipe fica sabendo pelo Discord. O ideal seria o próprio AVAMEC notificar o professor que criou o evento, sem depender de canal externo. Para isso é necessário um endpoint ou webhook do AVAMEC que o bot possa chamar com o identificador do evento e a mensagem a exibir.

A mensagem que seria enviada é:

> Não foi possível adicionar o seu e-mail como co-organizador da reunião no Google Meet. Isso ocorre porque o endereço informado não é vinculado a uma conta Google. Para que você possa acessar as opções de co-organização e gravação, informe um e-mail Gmail ou Google Workspace ao responsável pelo seu encontro.

**Mover gravações para uma pasta específica no Drive**

O Google Meet salva as gravações na pasta padrão do Drive do organizador. A API do Drive permite mover arquivos para qualquer pasta depois que são criados. Basta que a equipe defina qual pasta usar e forneça o ID dela.

**Separar o agendador do servidor web**

Hoje o bot roda como job agendado dentro do mesmo processo que serve o dashboard. Isso funciona, mas significa que se o servidor web cair ou ser reiniciado, o agendador vai junto. A separação correta é ter dois processos independentes: um só pra servir o dashboard e outro só pra rodar os jobs. No Render isso seria dois serviços separados no `render.yaml`.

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
