import json
import os
from typing import Any, Dict, Iterable, List

import requests


class NotificationChannel:
    def send(self, incident: Dict[str, Any]) -> bool:  # noqa: ARG002
        raise NotImplementedError


class EmailNotificationChannel(NotificationChannel):
    def __init__(self, gmail_service):
        self.gmail_service = gmail_service

    def send(self, incident: Dict[str, Any]) -> bool:
        if not self.gmail_service:
            return False
        try:
            email = incident.get("user_email") or os.getenv("NOTIFY_EMAIL", "")
            if not email:
                return False
            from src.infrastructure.google.gmail_gateway import _montar_mensagem

            subject = f"[Meet Bot] {incident['type']}"
            body = (
                f"Resumo: {incident.get('summary', '')}\n\n"
                f"Evento: {incident.get('event_id', '')}\n"
                f"Severidade: {incident.get('severity', '')}\n"
                f"Status: {incident.get('status', '')}\n"
            )
            payload = _montar_mensagem(email, subject, body)
            self.gmail_service.users().messages().send(userId="me", body=payload).execute()
            return True
        except Exception:
            return False


class WebhookNotificationChannel(NotificationChannel):
    def __init__(self, url: str):
        self.url = url

    def send(self, incident: Dict[str, Any]) -> bool:
        if not self.url:
            return False
        try:
            response = requests.post(
                self.url,
                data=json.dumps(incident),
                headers={"Content-Type": "application/json"},
                timeout=10,
            )
            return response.status_code in (200, 201, 202, 204)
        except Exception:
            return False


class GoogleChatNotificationChannel(NotificationChannel):
    def __init__(self, url: str):
        self.url = url

    @staticmethod
    def build_payload(incident: Dict[str, Any]) -> Dict[str, Any]:
        text = (
            f"⚠️ *{incident.get('type', 'INCIDENTE')}*\n"
            f"Severidade: {incident.get('severity', 'warning')}\n"
            f"Resumo: {incident.get('summary', '')}\n"
            f"Evento: {incident.get('event_id', '')}\n"
            f"Status: {incident.get('status', 'open')}"
        )
        return {"text": text}

    def send(self, incident: Dict[str, Any]) -> bool:
        if not self.url:
            return False
        try:
            response = requests.post(
                self.url,
                data=json.dumps(self.build_payload(incident)),
                headers={"Content-Type": "application/json"},
                timeout=10,
            )
            return response.status_code in (200, 201, 202, 204)
        except Exception:
            return False


class DiscordNotificationChannel(NotificationChannel):
    def __init__(self, url: str):
        self.url = url

    def send_gravacao(self, titulo_evento: str, link: str) -> bool:
        if not self.url:
            return False
        payload = {
            "username": "Meet Bot",
            "embeds": [
                {
                    "title": "🎥 Gravação disponível",
                    "description": (
                        f"A gravação da reunião **{titulo_evento}** já está no Drive.\n\n"
                        f"[Abrir gravação]({link})"
                    ),
                    "color": 5763719,  # verde
                    "footer": {"text": "Meet Bot · V-Lab"},
                    "timestamp": __import__("datetime").datetime.utcnow().isoformat(),
                }
            ],
        }
        try:
            response = requests.post(
                self.url,
                data=json.dumps(payload),
                headers={"Content-Type": "application/json"},
                timeout=10,
            )
            return response.status_code in (200, 201, 202, 204)
        except Exception:
            return False

    @staticmethod
    def build_payload(incident: Dict[str, Any]) -> Dict[str, Any]:
        import time
        incident_type = incident.get("type", "")
        metadata = incident.get("metadata", {})
        titulo = metadata.get("title") or incident.get("event_id", "")

        if incident_type == "COHOST_ASSIGNMENT_FAILED":
            email = incident.get("user_email", "")
            embed_title = "⚠️ Co-organizador não adicionado"
            descricao = (
                f"`{email}` não é um e-mail Google e foi rejeitado na reunião **{titulo}**.\n\n"
                f"O professor já foi notificado automaticamente pelo bot e pode atualizar o e-mail. "
                f"Quando isso acontecer, clique em **Reprocessar** no dashboard."
            )
            color = 16312092  # amarelo
        elif incident_type == "MEET_SPACE_CONFIG_FAILED":
            embed_title = "🚨 Falha na configuração do Meet"
            descricao = (
                f"Não foi possível configurar o Meet da reunião **{titulo}**.\n\n"
                f"Verifique a reunião no Google Meet. Se o erro persistir, clique em **Reprocessar** no dashboard."
            )
            color = 15158332  # vermelho
        else:
            embed_title = "⚠️ Incidente detectado"
            descricao = incident.get("summary", "Verifique o dashboard para mais detalhes.")
            color = 16312092

        return {
            "username": "Meet Bot",
            "embeds": [
                {
                    "title": embed_title,
                    "description": descricao,
                    "color": color,
                    "footer": {
                        "text": "Meet Bot · V-Lab",
                    },
                    "timestamp": incident.get("first_seen") or __import__("datetime").datetime.utcnow().isoformat(),
                }
            ],
        }

    def send(self, incident: Dict[str, Any]) -> bool:
        if not self.url:
            return False
        try:
            response = requests.post(
                self.url,
                data=json.dumps(self.build_payload(incident)),
                headers={"Content-Type": "application/json"},
                timeout=10,
            )
            return response.status_code in (200, 201, 202, 204)
        except Exception:
            return False


class NotificationRouter:
    def __init__(self, channels: Iterable[NotificationChannel]):
        self.channels = list(channels)

    def send(self, incident: Dict[str, Any]) -> List[bool]:
        return [channel.send(incident) for channel in self.channels]
