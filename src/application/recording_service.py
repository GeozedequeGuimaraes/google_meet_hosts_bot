"""
Serviço de gravação: localiza gravações do Meet no Google Drive
e prepara o link de incorporação para publicação na plataforma.

Status: Google Drive (busca) → implementado
        Plataforma AVAMEC (publicação) → pendente (ver TODO abaixo)

Fluxo:
  1. O Meet grava automaticamente no Drive do organizador
     (ativado pelo bot principal via configurar_space)
  2. Job periódico chama rodar_gravacoes() após o término das aulas
  3. Para cada aula processada com sucesso nas últimas 24h, busca
     o arquivo de gravação no Drive por nome e data
  4. Gera link de incorporação e tenta publicar na plataforma
  5. Falha → incidente no dashboard + alerta via Discord/webhook
"""

import datetime
import logging
import sqlite3
from typing import Optional

from src.shared.notifications import (
    DiscordNotificationChannel,
    EmailNotificationChannel,
    GoogleChatNotificationChannel,
    NotificationRouter,
    WebhookNotificationChannel,
)

logger = logging.getLogger(__name__)

_MIME_MEET_RECORDING = "video/mp4"
_NOME_PREFIXO_MEET = "Gravação de"  # padrão do Google Meet em pt-BR


# ── Busca no Drive ─────────────────────────────────────────────────────────────

def buscar_gravacao_no_drive(drive_service, titulo_evento: str, data_evento: datetime.date) -> Optional[dict]:
    """Busca no Google Drive a gravação de um evento pelo título e data.

    Janela de busca: dia do evento + 1 dia seguinte (gravação pode terminar
    após meia-noite e o processamento do Meet leva alguns minutos após o fim).
    """
    data_min = datetime.datetime.combine(data_evento, datetime.time.min).isoformat() + "Z"
    data_max = datetime.datetime.combine(
        data_evento + datetime.timedelta(days=1), datetime.time.max
    ).isoformat() + "Z"

    query = (
        f"mimeType='{_MIME_MEET_RECORDING}'"
        f" and name contains '{_NOME_PREFIXO_MEET}'"
        f" and createdTime >= '{data_min}'"
        f" and createdTime <= '{data_max}'"
        f" and trashed = false"
    )

    try:
        result = drive_service.files().list(
            q=query,
            fields="files(id, name, webViewLink, webContentLink, createdTime)",
            orderBy="createdTime desc",
            pageSize=5,
        ).execute()
        arquivos = result.get("files", [])
        if not arquivos:
            logger.info("Nenhuma gravação encontrada no Drive para '%s' em %s", titulo_evento, data_evento)
            return None

        # Só retorna se o nome da gravação contiver parte do título do evento
        for arquivo in arquivos:
            if titulo_evento.lower()[:20] in arquivo.get("name", "").lower():
                logger.info("Gravação encontrada: %s", arquivo["name"])
                return arquivo

        logger.warning(
            "Gravações encontradas no Drive mas nenhuma corresponde ao título '%s'. "
            "Não enviando para evitar associação incorreta.", titulo_evento
        )
        return None

    except Exception as e:
        logger.error("Erro ao buscar gravação no Drive: %s", e)
        return None


def link_incorporacao(arquivo_drive: dict) -> Optional[str]:
    """Gera o link /preview do Drive — adequado para incorporar em iframe."""
    file_id = arquivo_drive.get("id")
    if not file_id:
        return None
    return f"https://drive.google.com/file/d/{file_id}/preview"


def publicar_gravacao_na_plataforma(titulo_evento: str, link: str) -> bool:
    """
    TODO — Publicação na plataforma AVAMEC.

    Para implementar, é necessário:
      1. Confirmar se o Moodle tem Web Services API habilitada
      2. Obter a URL base e token de acesso da plataforma
      3. Identificar o endpoint de criação de recursos de mídia
         (Moodle: mod_resource ou mod_url via Web Services API)
      4. Mapear o título do evento ao ID do curso/turma correspondente

    Enquanto não implementado, loga o link para ação manual.
    Retorna False → incidente é criado no dashboard com o link disponível.
    """
    logger.info("GRAVAÇÃO PRONTA — evento: '%s' | link: %s", titulo_evento, link)
    logger.info("Publicação automática ainda não implementada. Ação manual necessária.")
    return False


# ── Job periódico ──────────────────────────────────────────────────────────────

def rodar_gravacoes(drive_service, gmail_service, config) -> None:
    """Job periódico agendado via recording_schedule.

    Consulta o processing_log das últimas 24h, busca a gravação de cada aula
    no Drive usando a data real do processamento (não a data de hoje).
    Evita reenviar notificações para gravações já notificadas.
    """
    from src.application.incident_service import IncidentStore

    store = IncidentStore(config.incidents_db_path)
    router = _criar_router(gmail_service, config)

    with sqlite3.connect(config.incidents_db_path) as conn:
        conn.row_factory = sqlite3.Row
        # Garante tabela de controle de notificações
        conn.execute("""
            CREATE TABLE IF NOT EXISTS gravacoes_notificadas (
                event_id TEXT PRIMARY KEY,
                notificado_em TEXT NOT NULL
            )
        """)
        conn.commit()
        rows = conn.execute("""
            SELECT DISTINCT p.event_id, p.event_title, p.processed_at
            FROM processing_log p
            LEFT JOIN gravacoes_notificadas g ON p.event_id = g.event_id
            WHERE p.status LIKE 'sucesso%'
            AND p.dry_run = 0
            AND p.processed_at >= datetime('now', '-24 hours')
            AND g.event_id IS NULL
        """).fetchall()

    if not rows:
        logger.info("Nenhum evento novo para buscar gravação no Drive.")
        return

    logger.info("Buscando gravações para %d evento(s).", len(rows))

    for row in rows:
        # Usa a data real do processamento, não a data de hoje
        processed_at = datetime.datetime.fromisoformat(row["processed_at"].replace("Z", "+00:00"))
        data_evento = processed_at.date()
        notificou = _processar_gravacao(
            drive_service=drive_service,
            store=store,
            router=router,
            event_id=row["event_id"],
            event_title=row["event_title"] or "Evento sem título",
            data=data_evento,
        )
        if notificou:
            with sqlite3.connect(config.incidents_db_path) as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO gravacoes_notificadas (event_id, notificado_em) VALUES (?, ?)",
                    (row["event_id"], datetime.datetime.now(datetime.timezone.utc).isoformat()),
                )
                conn.commit()


def _processar_gravacao(drive_service, store, router, event_id: str, event_title: str, data: datetime.date) -> bool:
    arquivo = buscar_gravacao_no_drive(drive_service, event_title, data)

    if not arquivo:
        logger.info("Gravação não encontrada no Drive para '%s' em %s.", event_title, data)
        return False

    link = link_incorporacao(arquivo)
    logger.info("Gravação encontrada: %s → %s", arquivo.get("name"), link)

    for canal in router.channels:
        if hasattr(canal, "send_gravacao"):
            canal.send_gravacao(event_title, link)
            break

    logger.info("Notificação de gravação enviada para '%s'.", event_title)
    return True


def _criar_router(gmail_service, config) -> NotificationRouter:
    canais = []
    if gmail_service:
        canais.append(EmailNotificationChannel(gmail_service))
    if getattr(config, "webhook_url", ""):
        canais.append(WebhookNotificationChannel(config.webhook_url))
    if getattr(config, "discord_webhook_url", ""):
        canais.append(DiscordNotificationChannel(config.discord_webhook_url))
    if getattr(config, "google_chat_webhook_url", ""):
        canais.append(GoogleChatNotificationChannel(config.google_chat_webhook_url))
    return NotificationRouter(canais)
