"""
Gateway de leitura do banco AVAMEC (MySQL/Redu).

Acesso somente leitura. Fornece três operações:
  - buscar_evento: retorna criador e attendee_emails dado o external_id do Calendar
  - verificar_gravacao: retorna se o seminar já tem gravação publicada
  - criar_gateway: factory que retorna None se as variáveis não estiverem configuradas

Configuração via variáveis de ambiente:
  AVAMEC_DB_HOST, AVAMEC_DB_PORT, AVAMEC_DB_NAME, AVAMEC_DB_USER, AVAMEC_DB_PASSWORD
"""

import logging
import os
import re
from dataclasses import dataclass, field
from typing import List, Optional

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")


@dataclass
class AvamecEventoInfo:
    seminar_id: int
    creator_email: str
    creator_nome: str
    attendee_emails: List[str] = field(default_factory=list)


@dataclass
class AvamecGravacaoInfo:
    publicada: bool
    url: Optional[str] = None


def _parse_attendee_emails(raw: Optional[str]) -> List[str]:
    """Extrai e-mails do campo attendee_emails (pode ser CSV, JSON ou texto livre)."""
    if not raw:
        return []
    return list(dict.fromkeys(
        e.lower() for e in _EMAIL_RE.findall(raw)
    ))


class AvamecGateway:
    def __init__(self, host: str, port: int, db: str, user: str, password: str) -> None:
        self._cfg = dict(
            host=host, port=port, database=db, user=user, password=password,
            charset="utf8mb4", use_pure=True, connection_timeout=15,
        )

    def _connect(self):
        import mysql.connector
        return mysql.connector.connect(**self._cfg)

    def buscar_evento(self, external_id: str) -> Optional[AvamecEventoInfo]:
        """Busca criador e attendee_emails pelo external_id do Google Calendar."""
        sql = """
            SELECT
                gme.seminar_id,
                gme.attendee_emails,
                u.email          AS creator_email,
                CONCAT(u.first_name, ' ', u.last_name) AS creator_nome
            FROM google_meet_events gme
            JOIN seminars   s ON s.id  = gme.seminar_id
            JOIN lectures   l ON l.lectureable_type = 'Seminar'
                             AND l.lectureable_id   = s.id
            JOIN users      u ON u.id  = l.user_id
            WHERE gme.external_id = %s
              AND u.removed = 0
            ORDER BY l.id ASC
            LIMIT 1
        """
        try:
            conn = self._connect()
            cur = conn.cursor(dictionary=True)
            cur.execute(sql, (external_id,))
            row = cur.fetchone()
            cur.close()
            conn.close()
            if not row:
                logger.debug("Evento %s não encontrado no AVAMEC.", external_id)
                return None
            return AvamecEventoInfo(
                seminar_id=row["seminar_id"],
                creator_email=row["creator_email"] or "",
                creator_nome=(row["creator_nome"] or "").strip(),
                attendee_emails=_parse_attendee_emails(row["attendee_emails"]),
            )
        except Exception as e:
            logger.warning("AVAMEC buscar_evento falhou para %s: %s", external_id, e)
            return None

    def verificar_gravacao(self, seminar_id: int) -> AvamecGravacaoInfo:
        """Verifica se o seminar já tem gravação publicada."""
        sql = """
            SELECT published, external_resource_file_url, external_resource
            FROM seminars
            WHERE id = %s
        """
        try:
            conn = self._connect()
            cur = conn.cursor(dictionary=True)
            cur.execute(sql, (seminar_id,))
            row = cur.fetchone()
            cur.close()
            conn.close()
            if not row:
                return AvamecGravacaoInfo(publicada=False)
            url = row.get("external_resource_file_url") or row.get("external_resource")
            return AvamecGravacaoInfo(
                publicada=bool(row.get("published")),
                url=url or None,
            )
        except Exception as e:
            logger.warning("AVAMEC verificar_gravacao falhou para seminar %s: %s", seminar_id, e)
            return AvamecGravacaoInfo(publicada=False)


def criar_gateway() -> Optional[AvamecGateway]:
    """Retorna None se as variáveis de ambiente não estiverem configuradas."""
    host = os.getenv("AVAMEC_DB_HOST", "").strip()
    if not host:
        return None
    return AvamecGateway(
        host=host,
        port=int(os.getenv("AVAMEC_DB_PORT", "3306")),
        db=os.getenv("AVAMEC_DB_NAME", "redu_database"),
        user=os.getenv("AVAMEC_DB_USER", ""),
        password=os.getenv("AVAMEC_DB_PASSWORD", ""),
    )
