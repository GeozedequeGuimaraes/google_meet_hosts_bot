"""
Gateway de leitura do banco AVAMEC (MySQL/Redu).

Acesso somente leitura. Operações disponíveis:
  - buscar_evento      → criador + attendee_emails pelo external_id do Calendar
  - verificar_gravacao → se o seminar já tem gravação publicada

Configuração via variáveis de ambiente (todas obrigatórias quando AVAMEC_DB_HOST está definido):

  AVAMEC_DB_HOST      Endereço do servidor MySQL
  AVAMEC_DB_PORT      Porta (padrão: 3306)
  AVAMEC_DB_NAME      Nome do banco (padrão: redu_database)
  AVAMEC_DB_USER      Usuário com permissão SELECT
  AVAMEC_DB_PASSWORD  Senha do usuário

SSL (opcional, recomendado para conexões remotas):

  AVAMEC_DB_SSL_CA    Caminho para o certificado CA (.pem)
  AVAMEC_DB_SSL_CERT  Caminho para o certificado do cliente (.pem)
  AVAMEC_DB_SSL_KEY   Caminho para a chave do cliente (.pem)

  Se AVAMEC_DB_SSL_CA estiver definido, SSL é obrigatório na conexão.
  Se nenhuma variável SSL estiver definida, conecta sem SSL (apenas
  recomendado em redes internas confiáveis).

criar_gateway() retorna None e registra um aviso se AVAMEC_DB_HOST não
estiver configurado — o bot continua funcionando normalmente sem AVAMEC.
Se AVAMEC_DB_HOST estiver definido mas alguma variável obrigatória
estiver faltando, lança ConfiguracaoError imediatamente na inicialização.
"""

import logging
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Generator, List, Optional

import mysql.connector
from mysql.connector import Error as MySQLError
from mysql.connector import errorcode

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")


# ── Erros próprios ────────────────────────────────────────────────────────────

class ConfiguracaoError(RuntimeError):
    """Variáveis de ambiente incompletas ou inválidas."""

class ConexaoError(RuntimeError):
    """Falha ao conectar ou autenticar no banco."""

class ConsultaError(RuntimeError):
    """Erro durante execução de query (problema de SQL ou dados)."""


# ── Modelos de retorno ────────────────────────────────────────────────────────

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


# ── Helpers internos ──────────────────────────────────────────────────────────

def _parse_attendee_emails(raw: Optional[str]) -> List[str]:
    """Extrai e-mails do campo attendee_emails (CSV, JSON ou texto livre)."""
    if not raw:
        return []
    return list(dict.fromkeys(e.lower() for e in _EMAIL_RE.findall(raw)))


def _validar_config(cfg: dict) -> None:
    """Lança ConfiguracaoError se algum campo obrigatório estiver vazio."""
    obrigatorios = ["host", "user", "password", "database"]
    faltando = [k for k in obrigatorios if not cfg.get(k)]
    if faltando:
        raise ConfiguracaoError(
            f"Integração AVAMEC: variáveis obrigatórias não configuradas: "
            f"{', '.join('AVAMEC_DB_' + k.upper() for k in faltando)}. "
            f"Configure todas ou remova AVAMEC_DB_HOST para desativar a integração."
        )


# ── Gateway ───────────────────────────────────────────────────────────────────

class AvamecGateway:
    def __init__(self, cfg: dict) -> None:
        """
        Recebe o dicionário de configuração já validado por criar_gateway().
        Não conecta no __init__ — a conexão é aberta e fechada por operação.
        """
        self._cfg = cfg

    @contextmanager
    def _conexao(self) -> Generator:
        """Context manager que abre, cede e fecha a conexão com tratamento de erro."""
        conn = None
        try:
            conn = mysql.connector.connect(**self._cfg)
            yield conn
        except MySQLError as e:
            if e.errno == errorcode.ER_ACCESS_DENIED_ERROR:
                raise ConexaoError(
                    "AVAMEC: acesso negado — verifique AVAMEC_DB_USER e AVAMEC_DB_PASSWORD."
                ) from e
            if e.errno == errorcode.ER_BAD_DB_ERROR:
                raise ConexaoError(
                    f"AVAMEC: banco '{self._cfg.get('database')}' não encontrado."
                ) from e
            raise ConexaoError(f"AVAMEC: falha na conexão — {e}") from e
        finally:
            if conn and conn.is_connected():
                conn.close()

    def buscar_evento(self, external_id: str) -> Optional[AvamecEventoInfo]:
        """
        Busca criador e attendee_emails pelo external_id do Google Calendar.
        Retorna None se o evento não existir no AVAMEC ou se a consulta falhar.
        """
        sql = """
            SELECT
                gme.seminar_id,
                gme.attendee_emails,
                u.email                                AS creator_email,
                CONCAT(u.first_name, ' ', u.last_name) AS creator_nome
            FROM google_meet_events gme
            JOIN seminars s ON s.id = gme.seminar_id
            JOIN lectures l ON l.lectureable_type = 'Seminar'
                           AND l.lectureable_id   = s.id
            JOIN users    u ON u.id = l.user_id
            WHERE gme.external_id = %s
              AND u.removed = 0
            ORDER BY l.id ASC
            LIMIT 1
        """
        try:
            with self._conexao() as conn:
                cur = conn.cursor(dictionary=True)
                cur.execute(sql, (external_id,))
                row = cur.fetchone()
                cur.close()
            if not row:
                logger.debug("AVAMEC: evento %s não encontrado.", external_id)
                return None
            return AvamecEventoInfo(
                seminar_id=row["seminar_id"],
                creator_email=row["creator_email"] or "",
                creator_nome=(row["creator_nome"] or "").strip(),
                attendee_emails=_parse_attendee_emails(row["attendee_emails"]),
            )
        except ConexaoError:
            raise
        except MySQLError as e:
            raise ConsultaError(f"AVAMEC: erro ao buscar evento {external_id}: {e}") from e
        except Exception as e:
            logger.warning("AVAMEC buscar_evento falhou para %s: %s", external_id, e)
            return None

    def verificar_gravacao(self, seminar_id: int) -> AvamecGravacaoInfo:
        """
        Verifica se o seminar já tem gravação publicada.
        Retorna AvamecGravacaoInfo(publicada=False) em caso de falha.
        """
        sql = """
            SELECT published, external_resource_file_url, external_resource
            FROM seminars
            WHERE id = %s
        """
        try:
            with self._conexao() as conn:
                cur = conn.cursor(dictionary=True)
                cur.execute(sql, (seminar_id,))
                row = cur.fetchone()
                cur.close()
            if not row:
                return AvamecGravacaoInfo(publicada=False)
            url = row.get("external_resource_file_url") or row.get("external_resource")
            return AvamecGravacaoInfo(publicada=bool(row.get("published")), url=url or None)
        except ConexaoError:
            raise
        except MySQLError as e:
            raise ConsultaError(f"AVAMEC: erro ao verificar gravação {seminar_id}: {e}") from e
        except Exception as e:
            logger.warning("AVAMEC verificar_gravacao falhou para seminar %s: %s", seminar_id, e)
            return AvamecGravacaoInfo(publicada=False)


# ── Factory ───────────────────────────────────────────────────────────────────

def criar_gateway() -> Optional[AvamecGateway]:
    """
    Lê variáveis de ambiente e retorna um AvamecGateway configurado.

    - Se AVAMEC_DB_HOST não estiver definido: retorna None silenciosamente
      (integração desativada — bot funciona normalmente sem AVAMEC).
    - Se AVAMEC_DB_HOST estiver definido mas faltar alguma variável
      obrigatória: lança ConfiguracaoError para evitar falha silenciosa
      em produção.
    """
    host = os.getenv("AVAMEC_DB_HOST", "").strip()
    if not host:
        return None

    cfg: dict = {
        "host":     host,
        "port":     int(os.getenv("AVAMEC_DB_PORT", "3306")),
        "database": os.getenv("AVAMEC_DB_NAME", "redu_database"),
        "user":     os.getenv("AVAMEC_DB_USER", "").strip(),
        "password": os.getenv("AVAMEC_DB_PASSWORD", "").strip(),
        "charset":  "utf8mb4",
        "connection_timeout": 15,
    }

    _validar_config(cfg)

    # SSL — só ativa se CA estiver definida; sem CA não força nem proíbe
    ssl_ca   = os.getenv("AVAMEC_DB_SSL_CA", "").strip()
    ssl_cert = os.getenv("AVAMEC_DB_SSL_CERT", "").strip()
    ssl_key  = os.getenv("AVAMEC_DB_SSL_KEY", "").strip()

    if ssl_ca:
        cfg["ssl_ca"]       = ssl_ca
        cfg["ssl_verify_cert"] = True
        if ssl_cert:
            cfg["ssl_cert"] = ssl_cert
        if ssl_key:
            cfg["ssl_key"]  = ssl_key
        logger.info("AVAMEC: SSL ativo (CA: %s).", ssl_ca)
    else:
        logger.warning(
            "AVAMEC: conexão sem SSL. Recomendado apenas em redes internas confiáveis. "
            "Configure AVAMEC_DB_SSL_CA para habilitar."
        )

    return AvamecGateway(cfg)
