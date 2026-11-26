

"""
Orquestrador principal: substitui o loop gigante da v1 (rodar_bot_google)
por uma sequencia de chamadas de API, sem navegador nenhum.
"""

import logging
import datetime
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from zoneinfo import ZoneInfo

from src.shared.retry import with_backoff

_MAX_WORKERS = 1  # serial para evitar crash de SSL em threads no macOS; voltar para 10 em Linux/produção

from src.infrastructure.google.calendar_gateway import (
    listar_eventos_do_periodo,
    evento_tem_meet,
    obter_convidados,
    extrair_emails_da_descricao,
    adicionar_convidados_ao_evento,
    atualizar_cor_do_evento,
)
from src.infrastructure.google.meet_gateway import resolver_nome_do_space_com_servico, configurar_space, promover_convidados, criar_space, SpaceConfig
from src.infrastructure.google.calendar_gateway import substituir_conferencia_por_space_api
from src.infrastructure.google.color_state import resolver_color_id_por_nome, STATUS_NOMES
from src.infrastructure.google.gmail_gateway import enviar_relatorio, enviar_email_coorganizador
from src.application.incident_service import IncidentStore, create_incident
from src.infrastructure.avamec.gateway import (
    AvamecGateway, ConfiguracaoError, ConexaoError, ConsultaError,
    criar_gateway as criar_gateway_avamec,
)
from src.shared.notifications import (
    DiscordNotificationChannel,
    EmailNotificationChannel,
    GoogleChatNotificationChannel,
    NotificationRouter,
    WebhookNotificationChannel,
)

logger = logging.getLogger(__name__)


def _criar_router_notificacoes(gmail_service=None, webhook_url=None, discord_webhook_url=None, google_chat_webhook_url=None):
    canais = []
    if gmail_service is not None:
        canais.append(EmailNotificationChannel(gmail_service))
    if webhook_url:
        canais.append(WebhookNotificationChannel(webhook_url))
    if discord_webhook_url:
        canais.append(DiscordNotificationChannel(discord_webhook_url))
    if google_chat_webhook_url:
        canais.append(GoogleChatNotificationChannel(google_chat_webhook_url))
    return NotificationRouter(canais)


_DOMINIOS_EXTERNOS = {"hotmail.com", "outlook.com", "yahoo.com", "icloud.com", "live.com"}


def _gerar_summary(incident_type: str, titulo: str, *, email: str = None, motivo: str = None) -> str:
    if incident_type == "COHOST_ASSIGNMENT_FAILED":
        if email:
            dominio = email.split("@")[-1].lower()
            if dominio in _DOMINIOS_EXTERNOS:
                return f"E-mail externo não aceito pelo Meet: {email}"
            if motivo and "PERMISSION" in motivo.upper():
                return f"Sem permissão para adicionar {email} como coorganizador"
            if motivo and ("NOT_FOUND" in motivo.upper() or "404" in motivo):
                return f"Usuário não encontrado no Google: {email}"
        return f"Falha ao adicionar {email or 'convidado'} como coorganizador"

    if incident_type == "MEET_SPACE_CONFIG_FAILED":
        erro = motivo or ""
        campo = re.search(r'Unknown name ["\']?(\w+)["\']?', erro)
        if campo:
            return f"Campo inválido na API do Meet: {campo.group(1)}"
        if "PERMISSION_DENIED" in erro or '"403"' in erro or "HttpError 403" in erro:
            return f"Sem permissão para configurar o Meet de '{titulo}'"
        if "NOT_FOUND" in erro or "HttpError 404" in erro:
            return f"Espaço do Meet não encontrado para '{titulo}'"
        match = re.search(r"HttpError (\d+)", erro)
        if match:
            return f"Erro {match.group(1)} ao configurar o Meet de '{titulo}'"
        return f"Falha ao configurar o Meet de '{titulo}'"

    return f"Incidente em '{titulo}'"


def _gerar_tags(incident_type: str, evento: dict, incidente: dict, user_email: str = None) -> list:
    tags = []

    start = evento.get("start", {})
    data_str = start.get("dateTime", start.get("date", ""))
    if data_str:
        try:
            if datetime.date.fromisoformat(data_str[:10]) == datetime.date.today():
                tags.append("encontro-hoje")
        except ValueError:
            pass

    if incident_type == "COHOST_ASSIGNMENT_FAILED":
        tags.append("email-externo")
        if user_email:
            dominio = user_email.split("@")[-1].lower()
            if dominio in _DOMINIOS_EXTERNOS:
                tags.append(dominio.split(".")[0])  # ex: hotmail, outlook
    elif incident_type == "MEET_SPACE_CONFIG_FAILED":
        tags.append("meet-falhou")

    if incidente.get("retries", 0) > 1:
        tags.append("retentativa")

    return tags


def processar_evento(calendar_service, meet_service, calendar_id, evento, cores_id, incident_store=None, notification_router=None, dry_run=False, avamec_gateway: "AvamecGateway | None" = None, gmail_service=None):
    event_id = evento["id"]
    titulo = evento.get("summary", "Evento sem titulo")
    logger.info("Processando evento: %s", titulo)

    convidados = obter_convidados(evento)

    # ── Enriquecimento via AVAMEC ─────────────────────────────────────────────
    avamec_info = None
    if avamec_gateway:
        try:
            avamec_info = avamec_gateway.buscar_evento(event_id)
        except (ConexaoError, ConsultaError) as e:
            logger.error("AVAMEC indisponível para evento '%s': %s. Prosseguindo sem enriquecimento.", titulo, e)

    if avamec_info and avamec_info.attendee_emails:
        # Campo estruturado da plataforma tem prioridade sobre regex na descrição
        emails_atuais_set = {c["email"].lower() for c in convidados}
        for email in avamec_info.attendee_emails:
            if email.lower() not in emails_atuais_set:
                convidados.append({"nome": email.split("@")[0], "email": email})
                emails_atuais_set.add(email.lower())
        logger.info("AVAMEC forneceu %d e-mail(s) estruturado(s) para '%s'.", len(avamec_info.attendee_emails), titulo)

    emails_da_descricao = extrair_emails_da_descricao(evento)
    emails_atuais = {c["email"].lower() for c in convidados}
    novos_emails = [e for e in emails_da_descricao if e.lower() not in emails_atuais]
    if novos_emails:
        if dry_run:
            logger.info("[DRY RUN] Adicionaria à lista de convidados: %s", novos_emails)
        else:
            evento = adicionar_convidados_ao_evento(calendar_service, calendar_id, event_id, evento, novos_emails)
        for email in novos_emails:
            convidados.append({"nome": email.split("@")[0], "email": email})

    # Se ainda sem co-host, usa o criador cadastrado no AVAMEC como fallback
    if not convidados and avamec_info and avamec_info.creator_email:
        logger.info(
            "Sem co-host no evento '%s' — usando criador do AVAMEC: %s",
            titulo, avamec_info.creator_email,
        )
        convidados.append({"nome": avamec_info.creator_nome, "email": avamec_info.creator_email})

    _resolver = with_backoff(max_attempts=3, base_delay=2.0)(resolver_nome_do_space_com_servico)
    _configurar = with_backoff(max_attempts=3, base_delay=2.0)(configurar_space)

    # Data real do evento (início da aula) — usada para busca de gravações
    _start = evento.get("start", {})
    event_date: str = (_start.get("dateTime") or _start.get("date") or "")[:10]

    space_name = None
    space_cfg: SpaceConfig = SpaceConfig()
    config_falhou = False
    try:
        space_name = _resolver(meet_service, evento)
        if dry_run:
            logger.info("[DRY RUN] Configuraria o Meet de '%s' (%s)", titulo, space_name)
        else:
            space_cfg = _configurar(meet_service, space_name)
            if not space_cfg.completa:
                logger.warning(
                    "Configuração parcial para '%s': gravação=%s, presença=%s. "
                    "Edição do Workspace pode não suportar esses recursos.",
                    titulo, space_cfg.gravacao_automatica, space_cfg.relatorio_presenca,
                )
    except Exception as e:
        err = str(e)
        is_permission = "403" in err or "PERMISSION_DENIED" in err
        logger.error("Nao foi possivel configurar o espaco do Meet para '%s': %s", titulo, e)
        config_falhou = True
        # Fallback: space gerado pelo Calendar não é gerenciável — cria um via API
        if is_permission and not dry_run:
            try:
                novo_space = criar_space(meet_service)
                space_name = novo_space["name"]
                logger.info("Space API criado para '%s': %s (%s)", titulo, space_name, novo_space.get("meetingUri"))
                substituir_conferencia_por_space_api(calendar_service, calendar_id, event_id, novo_space)
                logger.info("Conferência do evento '%s' atualizada para o novo space.", titulo)
                space_cfg = configurar_space(meet_service, space_name)
                config_falhou = False
                logger.info("Fallback bem-sucedido para '%s' — usando space API %s.", titulo, space_name)
            except Exception as fallback_err:
                logger.error("Fallback com space API falhou para '%s': %s", titulo, fallback_err)

        if config_falhou and incident_store is not None:
            severidade = "warning" if is_permission else "error"
            incidente = create_incident(
                store=incident_store,
                event_id=event_id,
                incident_type="MEET_SPACE_CONFIG_FAILED",
                summary=_gerar_summary("MEET_SPACE_CONFIG_FAILED", titulo, motivo=err),
                severity=severidade,
                user_email=None,
                metadata={"title": titulo, "reason": err},
            )
            tags = _gerar_tags("MEET_SPACE_CONFIG_FAILED", evento, incidente)
            if tags:
                incident_store.add_tags(incidente["id"], tags)
            if notification_router is not None and not is_permission:
                notification_router.send(incidente)

        if config_falhou and space_name is None:
            if not dry_run:
                atualizar_cor_do_evento(calendar_service, calendar_id, event_id, cores_id["falha_coorganizador_aviso"])
            if incident_store is not None:
                incident_store.log_processing(event_id, titulo, "falha_configuracao", dry_run=dry_run, event_date=event_date)
            return {"status": "falha_configuracao", "titulo": titulo, "falhados": convidados}

    if not convidados:
        if not dry_run:
            atualizar_cor_do_evento(calendar_service, calendar_id, event_id, cores_id["sucesso_sem_coorganizador"])
        if incident_store is not None:
            incident_store.log_processing(event_id, titulo, "sucesso_sem_coorganizador", dry_run=dry_run, event_date=event_date)
        return {"status": "sucesso_sem_coorganizador", "titulo": titulo, "falhados": []}

    if dry_run:
        logger.info("[DRY RUN] Adicionaria como co-org: %s", [c["email"] for c in convidados])
        return {"status": "sucesso_com_coorganizador", "titulo": titulo, "falhados": []}

    _, falhados = promover_convidados(meet_service, space_name, convidados)

    if falhados:
        if incident_store is not None:
            for convidado in falhados:
                email_falhou = convidado.get("email", "")
                motivo       = convidado.get("motivo") or ""
                incidente = create_incident(
                    store=incident_store,
                    event_id=event_id,
                    incident_type="COHOST_ASSIGNMENT_FAILED",
                    summary=_gerar_summary("COHOST_ASSIGNMENT_FAILED", titulo, email=email_falhou, motivo=motivo),
                    severity="warning",
                    user_email=email_falhou,
                    metadata={"title": titulo, "reason": motivo or "cohost_assignment_failed"},
                )
                tags = _gerar_tags("COHOST_ASSIGNMENT_FAILED", evento, incidente, user_email=email_falhou)
                if tags:
                    incident_store.add_tags(incidente["id"], tags)
                if notification_router is not None:
                    notification_router.send(incidente)

                # Notifica o criador só quando o domínio é claramente não-Google
                # (hotmail, outlook, yahoo…). Domínios institucionais (ex: ufpe.br)
                # podem usar Google Workspace — a falha nesses casos é de permissão,
                # não de conta inválida, então não avisamos o criador.
                _dominio = email_falhou.split("@")[-1].lower() if "@" in email_falhou else ""
                _email_externo = _dominio in _DOMINIOS_EXTERNOS
                if _email_externo and avamec_info and avamec_info.creator_email and gmail_service:
                    if not dry_run:
                        enviar_email_coorganizador(
                            gmail_service,
                            email_destinatario=avamec_info.creator_email,
                            nome_destinatario=avamec_info.creator_nome,
                            titulo_reuniao=titulo,
                            email_invalido=email_falhou,
                        )
        if not dry_run:
            atualizar_cor_do_evento(calendar_service, calendar_id, event_id, cores_id["falha_coorganizador_aviso"])
        status = "falha_parcial"
    else:
        if not dry_run:
            atualizar_cor_do_evento(calendar_service, calendar_id, event_id, cores_id["sucesso_com_coorganizador"])
        status = "sucesso_com_coorganizador"

    if incident_store is not None:
        incident_store.log_processing(
            event_id, titulo, status, dry_run=dry_run,
            event_date=event_date,
            config_flags=space_cfg.to_dict() if not dry_run else None,
        )
    return {"status": status, "titulo": titulo, "falhados": falhados, "config": space_cfg.to_dict()}


def rodar_bot(calendar_service, meet_service, gmail_service, config):
    try:
        avamec_gw = criar_gateway_avamec()
        if avamec_gw:
            logger.info("Integração AVAMEC ativa.")
    except ConfiguracaoError as e:
        logger.error("AVAMEC desativado — configuração inválida: %s", e)
        avamec_gw = None
    tz = ZoneInfo(getattr(config, "timezone", "America/Recife"))
    hoje = datetime.datetime.now(tz).date()
    data_inicio = hoje - datetime.timedelta(days=config.days_behind)
    data_fim = hoje + datetime.timedelta(days=config.days_ahead)

    incident_store = IncidentStore(getattr(config, "incidents_db_path", "incidents.db"))
    notification_router = _criar_router_notificacoes(
        gmail_service=gmail_service,
        webhook_url=getattr(config, "webhook_url", None),
        discord_webhook_url=getattr(config, "discord_webhook_url", None),
        google_chat_webhook_url=getattr(config, "google_chat_webhook_url", None),
    )

    logger.info("Buscando eventos entre %s e %s (fuso: %s)", data_inicio, data_fim, tz)
    eventos = listar_eventos_do_periodo(
        calendar_service, config.calendar_id, data_inicio, data_fim,
        timezone=getattr(config, "timezone", "America/Recife"),
    )
    logger.info("Encontrados %d eventos no periodo.", len(eventos))

    cores_id = {
        chave: resolver_color_id_por_nome(calendar_service, nome)
        for chave, nome in STATUS_NOMES.items()
    }

    eventos_manuais: list = []
    eventos_com_falha: list = []
    _lock = Lock()

    # Cores que indicam evento já processado — bot não toca de novo
    # None é excluído: cor ausente na paleta não deve bloquear eventos novos
    cores_ja_processadas = {
        c for c in [
            cores_id["sucesso_com_coorganizador"],
            cores_id["sucesso_sem_coorganizador"],
            cores_id["falha_coorganizador_aviso"],
        ] if c is not None
    }

    # Filtra apenas os eventos que precisam de processamento:
    # - sem cor (recém-criados pela plataforma) OU com cor "pendente" (Graphite)
    # - excluindo os já processados e os marcados para tratamento manual
    pendentes = []
    for evento in eventos:
        color_id_atual = evento.get("colorId")
        if color_id_atual in cores_ja_processadas:
            continue
        ignorar_id = cores_id["ignorar_manual"]
        if ignorar_id is not None and color_id_atual == ignorar_id:
            eventos_manuais.append(evento.get("summary", "Evento sem titulo"))
            continue
        if not evento_tem_meet(evento):
            continue
        pendentes.append(evento)

    dry_run = getattr(config, "dry_run", False)
    if dry_run:
        logger.info("*** MODO DRY RUN — nenhuma reunião será modificada ***")

    logger.info("Eventos pendentes para configurar: %d", len(pendentes))

    def _processar(evento):
        return processar_evento(
            calendar_service, meet_service, config.calendar_id,
            evento, cores_id,
            incident_store=incident_store,
            notification_router=notification_router,
            dry_run=dry_run,
            avamec_gateway=avamec_gw,
            gmail_service=gmail_service,
        )

    with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as executor:
        futuros = {executor.submit(_processar, ev): ev for ev in pendentes}
        for futuro in as_completed(futuros):
            try:
                resultado = futuro.result()
            except Exception as exc:
                titulo = futuros[futuro].get("summary", "Evento sem titulo")
                logger.error("Erro inesperado ao processar '%s': %s", titulo, exc)
                with _lock:
                    eventos_com_falha.append(titulo)
                if incident_store is not None:
                    create_incident(
                        store=incident_store,
                        event_id=futuros[futuro].get("id", "unknown"),
                        incident_type="MEET_SPACE_CONFIG_FAILED",
                        summary=f"Erro inesperado ao processar '{titulo}'",
                        severity="error",
                        metadata={"title": titulo, "reason": str(exc)},
                    )
                continue
            if resultado["status"] == "falha_configuracao":
                # Falha na configuração do Meet — problema técnico, não do e-mail do convidado.
                # Não envia e-mail para os convidados pois eles não têm culpa.
                with _lock:
                    eventos_com_falha.append(resultado["titulo"])
            elif resultado["status"] == "falha_parcial":
                with _lock:
                    eventos_com_falha.append(resultado["titulo"])

    if (eventos_manuais or eventos_com_falha) and config.report_email_override:
        enviar_relatorio(gmail_service, config.report_email_override, eventos_manuais, eventos_com_falha)

    n_falhas = len(eventos_com_falha)
    n_ok = len(pendentes) - n_falhas
    logger.info(
        "Processamento concluido. OK: %d. Falhas: %d. Ignorados (manual): %d.",
        n_ok, n_falhas, len(eventos_manuais),
    )
    return {
        "total": len(pendentes),
        "ok": n_ok,
        "falhas": n_falhas,
        "ignorados": len(eventos_manuais),
    }
