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
import re
import sqlite3
import unicodedata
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
_NOME_PREFIXO_MEET = "Gravação de"       # padrão pt-BR do Google Meet
_NOME_PREFIXO_MEET_EN = "Recording of"   # fallback inglês

# Stop words pt-BR que não contribuem para identificação do evento
_STOP_WORDS = {
    "de", "da", "do", "das", "dos", "a", "o", "e", "em", "para",
    "com", "no", "na", "nos", "nas", "ao", "aos", "as", "os",
    "um", "uma", "uns", "umas", "se", "que", "por", "ate",
}


def _normalizar(texto: str) -> str:
    """Lowercase + remove acentos + remove pontuação + colapsa espaços."""
    texto = texto.lower()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    texto = re.sub(r"[^a-z0-9\s]", " ", texto)
    return " ".join(texto.split())


def _tokens(texto: str) -> set[str]:
    """Tokeniza e remove stop words. Mantém dígitos pois distinguem 'Aula 1' de 'Aula 2'."""
    return {
        t for t in _normalizar(texto).split()
        if t not in _STOP_WORDS and (len(t) > 1 or t.isdigit())
    }


def _score_correspondencia(titulo_evento: str, nome_arquivo: str) -> float:
    """Proporção dos tokens do título que aparecem no nome do arquivo.

    Números são tratados como identificadores críticos: se qualquer número
    presente no título do evento não aparece no arquivo, retorna 0.0 imediatamente.
    Isso evita que "Aula 1 - Turma A" seja associada a "Aula 2 - Turma A",
    onde apenas o número muda e dois terços dos tokens coincidiriam.

    Para tokens não-numéricos, usa overlap normalizado pelo tamanho do título.

    Exemplos:
      "Aula 1 - Turma A" vs "Gravação de Aula 1 Turma A 2024-11-20"  → 1.0  ✓
      "Aula 1 - Turma A" vs "Gravação de Aula 2 Turma A 2024-11-20"  → 0.0  ✓ (número diferente)
      "Reunião de Planejamento" vs "Gravação de Reuniao Planejamento" → 1.0  ✓
    """
    tokens_titulo = _tokens(titulo_evento)
    tokens_arquivo = _tokens(nome_arquivo)
    if not tokens_titulo:
        return 0.0

    # Restrição rígida: todos os números do título devem aparecer no arquivo
    numeros_titulo = {t for t in tokens_titulo if t.isdigit()}
    if numeros_titulo and not numeros_titulo.issubset(tokens_arquivo):
        return 0.0

    return len(tokens_titulo & tokens_arquivo) / len(tokens_titulo)


# ── Busca no Drive ─────────────────────────────────────────────────────────────

def buscar_gravacao_no_drive(
    drive_service,
    titulo_evento: str,
    data_evento: datetime.date,
    limiar_score: float = 0.6,
) -> Optional[dict]:
    """Busca no Google Drive a gravação de um evento pelo título e data.

    Janela de busca: dia do evento até fim do dia seguinte. Gravações do
    Meet podem ser finalizadas alguns minutos ou até horas após o término
    da reunião.

    A correspondência título↔arquivo usa token overlap normalizado:
    pelo menos `limiar_score` (padrão 60%) dos tokens significativos do
    título devem aparecer no nome do arquivo. Isso tolera diferenças de
    pontuação, acentos e ordem de palavras.
    """
    data_min = datetime.datetime.combine(data_evento, datetime.time.min).isoformat() + "Z"
    data_max = datetime.datetime.combine(
        data_evento + datetime.timedelta(days=1), datetime.time.max
    ).isoformat() + "Z"

    query = (
        f"mimeType='{_MIME_MEET_RECORDING}'"
        f" and (name contains '{_NOME_PREFIXO_MEET}' or name contains '{_NOME_PREFIXO_MEET_EN}')"
        f" and createdTime >= '{data_min}'"
        f" and createdTime <= '{data_max}'"
        f" and trashed = false"
    )

    try:
        result = drive_service.files().list(
            q=query,
            fields="files(id, name, webViewLink, webContentLink, createdTime)",
            orderBy="createdTime desc",
            pageSize=10,
        ).execute()
    except Exception as e:
        # Separa erro técnico (rede, quota, permissão) de "não encontrado"
        logger.error(
            "Falha ao consultar Drive para '%s' em %s: %s",
            titulo_evento, data_evento, e,
        )
        return None

    arquivos = result.get("files", [])
    if not arquivos:
        logger.info("Nenhuma gravação no Drive para '%s' em %s.", titulo_evento, data_evento)
        return None

    # Seleciona o arquivo com maior score; rejeita se abaixo do limiar
    melhor_arquivo = None
    melhor_score = 0.0
    for arquivo in arquivos:
        score = _score_correspondencia(titulo_evento, arquivo.get("name", ""))
        logger.debug(
            "Score %.2f — evento '%s' vs arquivo '%s'",
            score, titulo_evento, arquivo.get("name"),
        )
        if score > melhor_score:
            melhor_score = score
            melhor_arquivo = arquivo

    if melhor_score >= limiar_score and melhor_arquivo:
        logger.info(
            "Gravação associada (score %.0f%%): %s",
            melhor_score * 100, melhor_arquivo["name"],
        )
        return melhor_arquivo

    logger.warning(
        "Gravações encontradas mas nenhuma corresponde suficientemente a '%s' "
        "(melhor score: %.0f%%, limiar: %.0f%%). Não associando para evitar erro.",
        titulo_evento, melhor_score * 100, limiar_score * 100,
    )
    return None


def link_incorporacao(arquivo_drive: dict) -> Optional[str]:
    """Gera o link /preview do Drive — adequado para incorporar em iframe."""
    file_id = arquivo_drive.get("id")
    if not file_id:
        return None
    return f"https://drive.google.com/file/d/{file_id}/preview"


def mover_para_pasta(drive_service, file_id: str, folder_id: str) -> bool:
    """Move o arquivo para a pasta configurada, removendo-o da pasta atual."""
    try:
        meta = drive_service.files().get(fileId=file_id, fields="parents").execute()
        parents_atuais = ",".join(meta.get("parents", []))
        drive_service.files().update(
            fileId=file_id,
            addParents=folder_id,
            removeParents=parents_atuais,
            fields="id, parents",
        ).execute()
        logger.info("Gravação %s movida para pasta %s.", file_id, folder_id)
        return True
    except Exception as e:
        logger.warning("Não foi possível mover gravação %s para pasta %s: %s", file_id, folder_id, e)
        return False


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

def rodar_gravacoes(drive_service, gmail_service, config, avamec_gateway=None) -> None:
    """Job periódico agendado via recording_schedule.

    Usa event_date (data real da aula) para buscar a gravação no Drive.
    Fallback para processed_at em registros antigos sem event_date.
    """
    from src.application.incident_service import IncidentStore

    store = IncidentStore(config.incidents_db_path)
    router = _criar_router(gmail_service, config)

    with sqlite3.connect(config.incidents_db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("""
            CREATE TABLE IF NOT EXISTS gravacoes_notificadas (
                event_id TEXT PRIMARY KEY,
                notificado_em TEXT NOT NULL
            )
        """)
        conn.commit()
        # Janela: eventos cuja aula ocorreu nas últimas 48h (ampla para cobrir atrasos no Drive)
        rows = conn.execute("""
            SELECT DISTINCT p.event_id, p.event_title, p.processed_at,
                   COALESCE(p.event_date, substr(p.processed_at, 1, 10)) AS data_aula
            FROM processing_log p
            LEFT JOIN gravacoes_notificadas g ON p.event_id = g.event_id
            WHERE p.status LIKE 'sucesso%'
            AND p.dry_run = 0
            AND COALESCE(p.event_date, substr(p.processed_at, 1, 10)) >= date('now', '-2 days')
            AND g.event_id IS NULL
        """).fetchall()

    if not rows:
        logger.info("Nenhum evento novo para buscar gravação no Drive.")
        return

    logger.info("Buscando gravações para %d evento(s).", len(rows))

    for row in rows:
        data_evento = datetime.date.fromisoformat(row["data_aula"])
        notificou = _processar_gravacao(
            drive_service=drive_service,
            store=store,
            router=router,
            event_id=row["event_id"],
            event_title=row["event_title"] or "Evento sem título",
            data=data_evento,
            avamec_gateway=avamec_gateway,
            config=config,
        )
        if notificou:
            with sqlite3.connect(config.incidents_db_path) as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO gravacoes_notificadas (event_id, notificado_em) VALUES (?, ?)",
                    (row["event_id"], datetime.datetime.now(datetime.timezone.utc).isoformat()),
                )
                conn.commit()


def _processar_gravacao(drive_service, store, router, event_id: str, event_title: str, data: datetime.date, avamec_gateway=None, config=None) -> bool:
    # Verifica se a gravação já está publicada no AVAMEC antes de buscar no Drive
    if avamec_gateway:
        avamec_info = avamec_gateway.buscar_evento(event_id)
        if avamec_info:
            gravacao = avamec_gateway.verificar_gravacao(avamec_info.seminar_id)
            if gravacao.publicada:
                logger.info("Gravação de '%s' já publicada no AVAMEC. Pulando.", event_title)
                return True

    arquivo = buscar_gravacao_no_drive(drive_service, event_title, data)

    if not arquivo:
        logger.info("Gravação não encontrada no Drive para '%s' em %s.", event_title, data)
        return False

    link = link_incorporacao(arquivo)
    logger.info("Gravação encontrada: %s → %s", arquivo.get("name"), link)

    folder_id = getattr(config, "drive_recordings_folder_id", "")
    if folder_id and arquivo.get("id"):
        mover_para_pasta(drive_service, arquivo["id"], folder_id)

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
