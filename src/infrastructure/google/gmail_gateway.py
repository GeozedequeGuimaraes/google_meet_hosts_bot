"""
Envio de e-mails via Gmail API.

A logica de negocio (quando enviar, para quem, o texto) e a mesma da v1;
a unica mudanca e que o servico Gmail agora compartilha a mesma sessao
OAuth2 usada para Calendar e Meet (ver src/google_auth.py), em vez de ter
um fluxo de autenticacao proprio e separado.
"""

import base64
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

logger = logging.getLogger(__name__)


def _montar_mensagem(destinatario: str, assunto: str, corpo: str) -> dict:
    mensagem = MIMEText(corpo, "plain", "utf-8")
    mensagem["to"] = destinatario
    mensagem["subject"] = assunto
    raw = base64.urlsafe_b64encode(mensagem.as_bytes()).decode("utf-8")
    return {"raw": raw}


def _montar_mensagem_html(destinatario: str, assunto: str, corpo_html: str, corpo_texto: str) -> dict:
    msg = MIMEMultipart("alternative")
    msg["to"] = destinatario
    msg["subject"] = assunto
    msg.attach(MIMEText(corpo_texto, "plain", "utf-8"))
    msg.attach(MIMEText(corpo_html, "html", "utf-8"))
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    return {"raw": raw}


def _saudacao(nome: str) -> str:
    """Retorna o nome se parece um nome real (tem espaço), senão usa saudação genérica."""
    nome = (nome or "").strip()
    if " " in nome:
        return f"Prezada(o) {nome}"
    return "Prezada(o) professor(a)"


def enviar_email_coorganizador(
    gmail_service,
    email_destinatario: str,
    nome_destinatario: str,
    titulo_reuniao: str = "",
    email_invalido: str = "",
) -> bool:
    """Notifica o criador da reunião que o e-mail de co-host não é compatível com o Google Meet."""
    saudacao = _saudacao(nome_destinatario)
    assunto = "Configuração de reunião no Google Meet — AVAMEC Interativo"

    # ── Texto simples (fallback) ──────────────────────────────────────────
    info_reuniao = f'"{titulo_reuniao}"' if titulo_reuniao else "sua reunião"
    info_email   = f" ({email_invalido})" if email_invalido else ""
    corpo_texto = (
        f"{saudacao},\n\n"
        f"Identificamos que não foi possível configurar o e-mail{info_email} "
        f"como coorganizador(a) da reunião {info_reuniao} no Google Meet.\n\n"
        "Isso ocorre porque o endereço informado não é vinculado a uma conta "
        "Google (Gmail ou Google Workspace). Para que o coorganizador tenha "
        "acesso às opções de gravação e controle da sala, pedimos que informe "
        "um e-mail Gmail ou Google Workspace ao responsável pelo encontro.\n\n"
        "Atenciosamente,\nEquipe de Assessoria Pedagógica — V-Lab UFPE"
    )

    # ── HTML ─────────────────────────────────────────────────────────────
    detalhe_email  = f'<p style="margin:0;font-size:13px;color:#64748b;">E-mail informado: <strong style="color:#1e293b;">{email_invalido}</strong></p>' if email_invalido else ""
    detalhe_titulo = f'<p style="margin:0 0 6px;font-size:15px;font-weight:600;color:#0f172a;">{titulo_reuniao}</p>' if titulo_reuniao else ""

    corpo_html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="UTF-8"/></head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f1f5f9;padding:40px 0;">
    <tr><td align="center">
      <table width="520" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:12px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,.08);">

        <!-- Cabeçalho -->
        <tr>
          <td style="padding:28px 36px 24px;border-bottom:1px solid #e2e8f0;">
            <p style="margin:0;font-size:13px;font-weight:700;color:#0d7661;letter-spacing:0.08em;text-transform:uppercase;">V-Lab UFPE</p>
            <p style="margin:4px 0 0;font-size:11px;color:#94a3b8;">AVAMEC Interativo</p>
          </td>
        </tr>

        <!-- Corpo -->
        <tr>
          <td style="padding:32px 36px 24px;">
            <p style="margin:0 0 20px;font-size:15px;color:#334155;line-height:1.6;">{saudacao},</p>

            <p style="margin:0 0 16px;font-size:15px;color:#334155;line-height:1.6;">
              Identificamos que não foi possível configurar o e-mail abaixo como
              <strong>coorganizador(a)</strong> da sua reunião no Google Meet.
            </p>

            <!-- Card da reunião -->
            <table width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-left:3px solid #0d7661;border-radius:8px;margin-bottom:20px;">
              <tr>
                <td style="padding:16px 18px;">
                  {detalhe_titulo}
                  {detalhe_email}
                </td>
              </tr>
            </table>

            <p style="margin:0 0 16px;font-size:15px;color:#334155;line-height:1.6;">
              Isso acontece porque o endereço informado não está vinculado a uma conta
              <strong>Google (Gmail ou Google Workspace)</strong>. Sem isso, não é possível
              dar acesso às funções de coorganização e gravação da sala.
            </p>

            <p style="margin:0 0 8px;font-size:15px;color:#334155;line-height:1.6;">
              Para resolver, basta informar ao responsável pelo encontro um e-mail
              <strong>Gmail</strong> ou <strong>Google Workspace</strong> válido.
            </p>
          </td>
        </tr>

        <!-- Rodapé -->
        <tr>
          <td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:20px 36px;">
            <p style="margin:0;font-size:12px;color:#94a3b8;line-height:1.6;">
              Equipe de Assessoria Pedagógica · V-Lab UFPE<br/>
              Esta mensagem foi enviada automaticamente pelo sistema de gestão de reuniões do AVAMEC Interativo.
            </p>
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

    corpo_mensagem = _montar_mensagem_html(email_destinatario, assunto, corpo_html, corpo_texto)
    try:
        gmail_service.users().messages().send(userId="me", body=corpo_mensagem).execute()
        logger.info("E-mail de aviso enviado para %s", email_destinatario)
        return True
    except Exception as e:
        logger.error("Falha ao enviar e-mail para %s: %s", email_destinatario, e)
        return False


def enviar_relatorio(gmail_service, email_destinatario, eventos_manuais, eventos_com_falha):
    if not eventos_manuais and not eventos_com_falha:
        return True

    assunto = "Relatorio de Eventos - Bot Meet v2"
    linhas = ["Resumo dos eventos processados:", ""]
    if eventos_manuais:
        linhas.append("Eventos marcados para tratamento manual:")
        linhas.extend([" - " + e for e in eventos_manuais])
        linhas.append("")
    if eventos_com_falha:
        linhas.append("Eventos com falha ao adicionar coorganizador:")
        linhas.extend([" - " + e for e in eventos_com_falha])
        linhas.append("")
    linhas.append("Atenciosamente,\nBot de Configuracao do Google Meet v2")
    corpo = "\n".join(linhas)

    corpo_mensagem = _montar_mensagem(email_destinatario, assunto, corpo)
    try:
        gmail_service.users().messages().send(userId="me", body=corpo_mensagem).execute()
        logger.info("Relatorio enviado para %s", email_destinatario)
        return True
    except Exception as e:
        logger.error("Falha ao enviar relatorio: %s", e)
        return False
