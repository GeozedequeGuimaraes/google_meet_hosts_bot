import json
import logging
import os
import secrets
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import bcrypt
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from src.infrastructure.persistence.user_repository import UserRepository
from src.infrastructure.persistence.access_log_repository import AccessLogRepository

_log = logging.getLogger(__name__)

_HERE = Path(__file__).parent
_STATIC_DIR = str(_HERE / "static")
_TEMPLATE_DIR = str(_HERE / "templates")

from src.infrastructure.google.auth import SCOPES
from src.application.incident_service import IncidentStore
from src.application.reprocessing_service import reprocessar_incidente
from src.presentation.api.schemas import (
    IncidentResponse,
    ReprocessJobResponse,
    SettingsRequest,
    SettingsResponse,
    TagsRequest,
)
from src.infrastructure.persistence.settings_repository import SettingsStore

_templates = Jinja2Templates(directory=_TEMPLATE_DIR)

# ── Brute force protection ─────────────────────────────────────────────────────
_MAX_ATTEMPTS   = 5
_LOCKOUT_MINUTES = 15
_login_attempts: dict = {}  # ip -> {"count": int, "locked_until": datetime | None}
_attempts_lock  = threading.Lock()


def _get_attempt_state(ip: str) -> dict:
    with _attempts_lock:
        return _login_attempts.get(ip, {"count": 0, "locked_until": None})


def _is_locked(ip: str) -> tuple[bool, int]:
    state = _get_attempt_state(ip)
    locked_until = state.get("locked_until")
    if locked_until and datetime.now(timezone.utc) < locked_until:
        remaining = int((locked_until - datetime.now(timezone.utc)).total_seconds() / 60) + 1
        return True, remaining
    return False, 0


def _record_failed(ip: str) -> None:
    with _attempts_lock:
        state = _login_attempts.get(ip, {"count": 0, "locked_until": None})
        count = state["count"] + 1
        locked_until = (
            datetime.now(timezone.utc) + timedelta(minutes=_LOCKOUT_MINUTES)
            if count >= _MAX_ATTEMPTS else None
        )
        _login_attempts[ip] = {"count": count, "locked_until": locked_until}


def _clear_attempts(ip: str) -> None:
    with _attempts_lock:
        _login_attempts.pop(ip, None)


# ── OTP (código de 6 dígitos) ─────────────────────────────────────────────────

_otp_store: dict = {}   # email -> {"code": str, "expires_at": datetime, "attempts": int}
_otp_rate:  dict = {}   # email -> [datetime, ...]
_otp_lock = threading.Lock()

_OTP_EXPIRY_MINUTES  = 10
_OTP_MAX_ATTEMPTS    = 5
_OTP_MAX_PER_WINDOW  = 3
_OTP_WINDOW_MINUTES  = 10


def _otp_mode() -> bool:
    return bool(os.getenv("DASHBOARD_ALLOWED_EMAILS", "").strip())


def _email_autorizado(email: str) -> bool:
    allowed = [e.strip().lower() for e in os.getenv("DASHBOARD_ALLOWED_EMAILS", "").split(",") if e.strip()]
    return email.strip().lower() in allowed


def _email_mascara(email: str) -> str:
    partes = email.split("@")
    local = partes[0]
    dominio = partes[1] if len(partes) > 1 else ""
    visivel = local[:2] if len(local) > 2 else local[0]
    return f"{visivel}{'*' * (len(local) - len(visivel))}@{dominio}"


def _gerar_otp(email: str) -> Optional[str]:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=_OTP_WINDOW_MINUTES)
    with _otp_lock:
        recentes = [t for t in _otp_rate.get(email, []) if t > cutoff]
        if len(recentes) >= _OTP_MAX_PER_WINDOW:
            return None
        code = f"{secrets.randbelow(1000000):06d}"
        _otp_store[email] = {"code": code, "expires_at": now + timedelta(minutes=_OTP_EXPIRY_MINUTES), "attempts": 0}
        _otp_rate[email] = recentes + [now]
        return code


def _verificar_otp(email: str, code: str) -> bool:
    now = datetime.now(timezone.utc)
    with _otp_lock:
        data = _otp_store.get(email)
        if not data:
            return False
        if now > data["expires_at"]:
            del _otp_store[email]
            return False
        data["attempts"] += 1
        if data["attempts"] > _OTP_MAX_ATTEMPTS:
            del _otp_store[email]
            return False
        if secrets.compare_digest(data["code"], code.strip()):
            del _otp_store[email]
            return True
        return False


def _logo_b64() -> str:
    try:
        import base64 as _b64
        logo_path = Path(__file__).parent / "static" / "assets" / "vlab-logo.jpg"
        return _b64.b64encode(logo_path.read_bytes()).decode()
    except Exception:
        return ""


def _enviar_otp(email: str, code: str, credentials_path: str, token_path: str) -> bool:
    try:
        from src.infrastructure.google.auth import construir_servicos
        from src.infrastructure.google.gmail_gateway import _montar_mensagem_html
        _, _, gmail_svc, _ = construir_servicos(credentials_path, token_path)
        assunto = "Seu código de acesso ao Bot V-Lab"
        digitos = " ".join(code)
        logo = _logo_b64()
        logo_tag = f'<img src="data:image/jpeg;base64,{logo}" alt="V-Lab UFPE" width="130" style="display:block;margin:0 auto;border-radius:12px;" />' if logo else '<span style="font-size:22px;font-weight:700;color:#10201c;">Bot V-Lab</span>'
        html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="UTF-8"/></head>
<body style="margin:0;padding:0;background:#f4f4f4;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f4;padding:40px 0;">
    <tr><td align="center">
      <table width="520" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:12px;overflow:hidden;">

        <!-- Header -->
        <tr>
          <td style="background:#ffffff;padding:28px 40px;text-align:center;border-bottom:1px solid #e2e8f0;">
            {logo_tag}
          </td>
        </tr>

        <!-- Corpo -->
        <tr>
          <td style="padding:40px 40px 24px;">
            <h1 style="font-size:24px;font-weight:600;color:#10201c;margin:0 0 12px;">Olá</h1>
            <p style="font-size:15px;color:#475569;line-height:1.6;margin:0 0 28px;">
              Use o código abaixo para acessar o dashboard do Bot V-Lab.
            </p>

            <!-- Código -->
            <div style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:10px;padding:28px;text-align:center;margin-bottom:28px;">
              <span style="font-size:42px;font-weight:700;letter-spacing:0.25em;color:#10201c;font-variant-numeric:tabular-nums;">{digitos}</span>
              <p style="font-size:13px;color:#6b7280;margin:12px 0 0;">
                Válido por <strong>{_OTP_EXPIRY_MINUTES} minutos</strong>
              </p>
            </div>

            <!-- Avisos de segurança -->
            <table width="100%" cellpadding="0" cellspacing="0">
              <tr>
                <td style="padding:0 0 14px;">
                  <p style="font-size:13px;font-weight:600;color:#1e293b;margin:0 0 4px;">Este código é de uso único</p>
                  <p style="font-size:13px;color:#6b7280;margin:0;line-height:1.5;">Ele expira após ser usado ou após {_OTP_EXPIRY_MINUTES} minutos.</p>
                </td>
              </tr>
              <tr>
                <td style="padding:0 0 14px;">
                  <p style="font-size:13px;font-weight:600;color:#1e293b;margin:0 0 4px;">Não compartilhe este código</p>
                  <p style="font-size:13px;color:#6b7280;margin:0;line-height:1.5;">Se você não solicitou esse código, ignore este e-mail.</p>
                </td>
              </tr>
            </table>
          </td>
        </tr>

        <!-- Footer -->
        <tr>
          <td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:20px 40px;text-align:center;">
            <p style="font-size:12px;color:#94a3b8;margin:0;">Bot V-Lab · V-Lab UFPE</p>
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""
        texto = f"Seu código de acesso ao Bot V-Lab: {code}\n\nVálido por {_OTP_EXPIRY_MINUTES} minutos. Não compartilhe.\n\nBot V-Lab · V-Lab UFPE"
        payload = _montar_mensagem_html(email, assunto, html, texto)
        gmail_svc.users().messages().send(userId="me", body=payload).execute()
        return True
    except Exception as e:
        import logging
        logging.getLogger(__name__).error("Erro ao enviar OTP para %s: %s", email, e)
        return False


# ── Auth helpers ───────────────────────────────────────────────────────────────

def _auth_configured() -> bool:
    return _otp_mode() or bool(os.getenv("DASHBOARD_USERNAME") and os.getenv("DASHBOARD_PASSWORD"))


def _allow_anonymous() -> bool:
    return os.getenv("DASHBOARD_ALLOW_ANONYMOUS", "").lower() in {"1", "true", "yes"}


def _verify_session(request: Request):
    if not _auth_configured():
        if _allow_anonymous():
            return "anonymous"
        raise HTTPException(status_code=403, detail="Dashboard não configurado.")
    if not request.session.get("authenticated"):
        raise HTTPException(status_code=401, detail="Não autenticado.")
    return request.session.get("username", "user")


def _get_or_404(store: IncidentStore, incident_id: str) -> dict:
    try:
        return store.get_by_id(incident_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Incidente não encontrado") from exc


def _construir_executar(base_config, settings):
    from src.shared.config import apply_db_settings
    from src.infrastructure.google.auth import construir_servicos
    from src.application.orchestrator import rodar_bot
    config = apply_db_settings(base_config, settings)
    cal_svc, meet_svc, gmail_svc, _ = construir_servicos(config.credentials_path, config.token_path)
    def executar():
        rodar_bot(cal_svc, meet_svc, gmail_svc, apply_db_settings(base_config, settings))
    return executar


_bg_scheduler = None
_scheduler_lock = threading.Lock()


def _parse_horarios(raw) -> list:
    if not raw:
        return []
    if isinstance(raw, list):
        return [h.strip() for h in raw if h.strip()]
    return [h.strip() for h in str(raw).split(",") if h.strip()]


def _reiniciar_scheduler(base_config, settings):
    global _bg_scheduler
    from src.shared.scheduler import iniciar_agendador_background
    with _scheduler_lock:
        if _bg_scheduler is not None:
            try:
                _bg_scheduler.shutdown(wait=False)
            except Exception:
                pass
            _bg_scheduler = None
        timezone = settings.get("timezone") or base_config.timezone
        jobs = []
        horarios = _parse_horarios(settings.get("schedule") or base_config.schedule)
        if horarios:
            executar = _construir_executar(base_config, settings)
            jobs.append((horarios, executar, "principal"))
        horarios_rec = _parse_horarios(settings.get("recording_schedule") or base_config.recording_schedule)
        if horarios_rec:
            from src.shared.config import apply_db_settings
            from src.infrastructure.google.auth import construir_servicos
            from src.application.recording_service import rodar_gravacoes
            from src.infrastructure.avamec.gateway import criar_gateway as _criar_avamec
            config = apply_db_settings(base_config, settings)
            _, _, gmail_svc, drive_svc = construir_servicos(config.credentials_path, config.token_path)
            def executar_gravacoes():
                rodar_gravacoes(drive_svc, gmail_svc, apply_db_settings(base_config, settings), avamec_gateway=_criar_avamec())
            jobs.append((horarios_rec, executar_gravacoes, "gravacoes"))
        if not jobs:
            return
        try:
            _bg_scheduler = iniciar_agendador_background(jobs, timezone=timezone)
        except Exception as e:
            import logging
            logging.getLogger(__name__).error("Erro ao iniciar agendador: %s", e)


def _bootstrap_admin(user_repo: UserRepository) -> None:
    """Cria o primeiro admin se o banco ainda não tem nenhum usuário."""
    if user_repo.count() > 0:
        return
    admin_user = os.getenv("ADMIN_USERNAME", "admin")
    admin_pass = os.getenv("ADMIN_PASSWORD", "")
    if not admin_pass:
        admin_pass = secrets.token_urlsafe(14)
        _log.warning(
            "\n\n  *** PRIMEIRO ACESSO — GUARDE ESSA SENHA ***\n"
            "  Usuário: %s\n"
            "  Senha:   %s\n"
            "  Ela não será exibida novamente.\n",
            admin_user, admin_pass,
        )
    pw_hash = bcrypt.hashpw(admin_pass.encode(), bcrypt.gensalt()).decode()
    user_repo.create(admin_user, pw_hash, "admin", created_by="system")
    _log.info("Admin '%s' criado com sucesso.", admin_user)


def create_app(
    *,
    store: Optional[IncidentStore] = None,
    settings_store: Optional[SettingsStore] = None,
):
    _db = os.getenv("INCIDENTS_DB", "data/incidents.db")

    from src.shared.config import load_config, apply_db_settings
    _base_config = load_config()

    _user_repo = UserRepository(_db)
    _access_log_repo = AccessLogRepository(_db)
    _bootstrap_admin(_user_repo)

    def _auth_configured() -> bool:
        return _otp_mode() or _user_repo.count() > 0

    def _get_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _reiniciar_scheduler(_base_config, (_settings or SettingsStore(_db)).get_all())
        yield
        if _bg_scheduler is not None:
            try:
                _bg_scheduler.shutdown(wait=False)
            except Exception:
                pass

    app = FastAPI(title="Meet Operations Dashboard", lifespan=lifespan)
    app.add_middleware(
        SessionMiddleware,
        secret_key=os.getenv("SESSION_SECRET", secrets.token_hex(32)),
        session_cookie="vlab_session",
        max_age=86400,  # 24h
        same_site="strict",
        https_only=os.getenv("RENDER", "") != "",  # Secure só em produção
    )
    incident_store = store or IncidentStore(_db)
    _settings = settings_store or SettingsStore(_db)
    app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")

    # ── Login / Logout ────────────────────────────────────────────────────

    def _login_ctx(**kwargs):
        return {"mode": "otp" if _otp_mode() else "password", **kwargs}

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, sent: str = "", expired: str = "", email: str = ""):
        if not _auth_configured() and _allow_anonymous():
            return RedirectResponse("/", status_code=302)
        if request.session.get("authenticated"):
            return RedirectResponse("/", status_code=302)
        return _templates.TemplateResponse(request, "login.html", _login_ctx(
            sent=bool(sent), expired=bool(expired),
            email=email, mascara=_email_mascara(email) if email else "",
            error=False, lockout=False, lockout_minutes=0,
        ))

    @app.post("/login")
    async def login_submit(request: Request, email: str = Form(default=""), username: str = Form(default=""), password: str = Form(default="")):
        ip = request.client.host if request.client else "unknown"

        # ── Modo OTP ─────────────────────────────────────────────────────
        if _otp_mode():
            email_lower = email.strip().lower()
            code = _gerar_otp(email_lower)
            if code and _email_autorizado(email_lower):
                _enviar_otp(email_lower, code, _base_config.credentials_path, _base_config.token_path)
            from urllib.parse import quote
            return RedirectResponse(f"/login?sent=1&email={quote(email_lower)}", status_code=303)

        # ── Modo usuário/senha (DB) ──────────────────────────────────────
        locked, remaining = _is_locked(ip)
        if locked:
            return _templates.TemplateResponse(request, "login.html", _login_ctx(error=False, lockout=True, lockout_minutes=remaining), status_code=429)

        user = _user_repo.get_by_username(username.strip())
        if (
            user is not None
            and user.is_active
            and bcrypt.checkpw(password.encode(), user.password_hash.encode())
        ):
            _clear_attempts(ip)
            _access_log_repo.log(user.username, ip, "login_ok", user.id)
            request.session["authenticated"] = True
            request.session["username"] = user.username
            request.session["user_id"] = user.id
            request.session["role"] = user.role
            return RedirectResponse("/", status_code=302)

        _access_log_repo.log(username.strip() or "?", ip, "login_fail")
        _record_failed(ip)
        locked, remaining = _is_locked(ip)
        return _templates.TemplateResponse(request, "login.html", _login_ctx(
            error=not locked, lockout=locked, lockout_minutes=remaining,
            sent=False, expired=False, email="", mascara="",
        ), status_code=401)

    @app.post("/login/verify-code")
    async def login_verify_code(request: Request, email: str = Form(...), code: str = Form(...)):
        if _verificar_otp(email, code):
            request.session["authenticated"] = True
            request.session["username"] = email
            return RedirectResponse("/", status_code=303)
        from urllib.parse import quote
        return _templates.TemplateResponse(request, "login.html", _login_ctx(
            sent=True, expired=False,
            email=email, mascara=_email_mascara(email),
            error=True, lockout=False, lockout_minutes=0,
        ), status_code=401)

    @app.get("/logout")
    def logout(request: Request):
        user_id = request.session.get("user_id")
        username = request.session.get("username", "?")
        ip = _get_ip(request)
        if username != "anonymous":
            _access_log_repo.log(username, ip, "logout", user_id)
        request.session.clear()
        return RedirectResponse("/login", status_code=302)

    def _auth(request: Request):
        if not _auth_configured():
            if _allow_anonymous():
                return "anonymous"
            raise HTTPException(status_code=403, detail="Dashboard não configurado.")
        if not request.session.get("authenticated"):
            raise HTTPException(status_code=401, detail="Não autenticado.")
        return request.session.get("username", "user")

    def _require_admin(request: Request, user: str = Depends(_auth)):
        if request.session.get("role") != "admin" and user != "anonymous":
            raise HTTPException(status_code=403, detail="Acesso restrito ao administrador.")

    @app.get("/")
    def index(request: Request):
        if _auth_configured() and not request.session.get("authenticated"):
            return RedirectResponse("/login", status_code=302)
        return FileResponse(_TEMPLATE_DIR + "/index.html")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/me")
    def me(request: Request, user: str = Depends(_auth)):
        return {
            "username": user,
            "role": request.session.get("role", "member"),
        }

    # ── Admin: usuários ───────────────────────────────────────────────────

    @app.get("/admin/users")
    def admin_list_users(_=Depends(_require_admin)):
        users = _user_repo.list_all()
        return [
            {
                "id": u.id,
                "username": u.username,
                "role": u.role,
                "is_active": u.is_active,
                "created_at": u.created_at,
                "created_by": u.created_by,
            }
            for u in users
        ]

    @app.post("/admin/users", status_code=201)
    async def admin_create_user(request: Request, _=Depends(_require_admin)):
        body = await request.json()
        username = (body.get("username") or "").strip()
        password = (body.get("password") or "").strip()
        role = body.get("role", "member")
        if not username or not password:
            raise HTTPException(400, "username e password são obrigatórios.")
        if role not in ("admin", "member"):
            raise HTTPException(400, "role deve ser 'admin' ou 'member'.")
        if _user_repo.get_by_username(username):
            raise HTTPException(409, "Usuário já existe.")
        pw_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
        created_by = request.session.get("username")
        user = _user_repo.create(username, pw_hash, role, created_by=created_by)
        return {"id": user.id, "username": user.username, "role": user.role}

    @app.patch("/admin/users/{user_id}/deactivate")
    def admin_deactivate_user(user_id: str, request: Request, _=Depends(_require_admin)):
        if user_id == request.session.get("user_id"):
            raise HTTPException(400, "Você não pode desativar sua própria conta.")
        user = _user_repo.get_by_id(user_id)
        if not user:
            raise HTTPException(404, "Usuário não encontrado.")
        _user_repo.set_active(user_id, False)
        return {"ok": True}

    @app.patch("/admin/users/{user_id}/activate")
    def admin_activate_user(user_id: str, _=Depends(_require_admin)):
        user = _user_repo.get_by_id(user_id)
        if not user:
            raise HTTPException(404, "Usuário não encontrado.")
        _user_repo.set_active(user_id, True)
        return {"ok": True}

    @app.delete("/admin/users/{user_id}")
    def admin_delete_user(user_id: str, request: Request, _=Depends(_require_admin)):
        if user_id == request.session.get("user_id"):
            raise HTTPException(400, "Você não pode excluir sua própria conta.")
        user = _user_repo.get_by_id(user_id)
        if not user:
            raise HTTPException(404, "Usuário não encontrado.")
        if user.role == "admin":
            remaining_admins = sum(1 for u in _user_repo.list_all() if u.role == "admin" and u.id != user_id)
            if remaining_admins == 0:
                raise HTTPException(400, "Não é possível excluir o único admin.")
        _user_repo.delete(user_id)
        return {"ok": True}

    @app.patch("/admin/users/{user_id}/password")
    async def admin_reset_password(user_id: str, request: Request, _=Depends(_require_admin)):
        body = await request.json()
        password = (body.get("password") or "").strip()
        if not password:
            raise HTTPException(400, "password é obrigatório.")
        user = _user_repo.get_by_id(user_id)
        if not user:
            raise HTTPException(404, "Usuário não encontrado.")
        new_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
        _user_repo.update_password(user_id, new_hash)
        return {"ok": True}

    # ── Admin: histórico de acesso ────────────────────────────────────────

    @app.get("/admin/access-logs")
    def admin_access_logs(_=Depends(_require_admin)):
        entries = _access_log_repo.list_all(limit=500)
        return [
            {
                "id": e.id,
                "username": e.username,
                "ip": e.ip,
                "action": e.action,
                "timestamp": e.timestamp,
            }
            for e in entries
        ]

    # ── Incidentes ────────────────────────────────────────────────────────

    @app.get("/incidents", response_model=List[IncidentResponse])
    def list_incidents(
        severity: Optional[str] = Query(default=None),
        status: Optional[str] = Query(default=None),
        event_id: Optional[str] = Query(default=None),
        tag: Optional[str] = Query(default=None),
        include_resolved: bool = Query(default=True),
        _: str = Depends(_auth),
    ):
        rows = incident_store.list_incidents(
            include_resolved=include_resolved,
            severity=severity,
            status=status,
            event_id=event_id,
            tag=tag,
        )
        return [IncidentResponse.from_dict(r) for r in rows]

    @app.get("/incidents/open", response_model=List[IncidentResponse])
    def list_open_incidents(_: str = Depends(_auth)):
        return [IncidentResponse.from_dict(r) for r in incident_store.list_open_incidents()]

    @app.get("/incidents/{incident_id}", response_model=IncidentResponse)
    def get_incident(incident_id: str, _: str = Depends(_auth)):
        return IncidentResponse.from_dict(_get_or_404(incident_store, incident_id))

    @app.post("/incidents/{incident_id}/reprocess", response_model=IncidentResponse)
    def reprocess_incident(
        incident_id: str,
        background_tasks: BackgroundTasks,
        _: str = Depends(_auth),
    ):
        _get_or_404(incident_store, incident_id)
        updated = incident_store.request_manual_reprocess(incident_id)
        event_id = updated.get("event_id")
        if event_id:
            current_config = apply_db_settings(_base_config, _settings.get_all())
            background_tasks.add_task(
                reprocessar_incidente,
                incident_id=incident_id,
                event_id=event_id,
                db_path=_db,
                credentials_path=_base_config.credentials_path,
                token_path=_base_config.token_path,
                config=current_config,
            )
        return IncidentResponse.from_dict(updated)

    @app.delete("/incidents/{incident_id}")
    def delete_incident(incident_id: str, _: str = Depends(_auth)):
        _get_or_404(incident_store, incident_id)
        incident_store.delete_incident(incident_id)
        return {"deleted": incident_id}

    @app.post("/incidents/{incident_id}/reopen")
    def reopen_incident(incident_id: str, _: str = Depends(_auth)):
        _get_or_404(incident_store, incident_id)
        updated = incident_store.reopen_incident(incident_id)
        return {"id": updated["id"], "status": updated["status"]}

    @app.post("/incidents/{incident_id}/resolve")
    @app.post("/incidents/{incident_id}/close")
    def resolve_incident(incident_id: str, _: str = Depends(_auth)):
        _get_or_404(incident_store, incident_id)
        updated = incident_store.resolve_incident(incident_id)
        return {
            "id": updated["id"],
            "status": updated["status"],
            "resolved_at": updated["resolved_at"],
            "summary": updated["summary"],
        }

    @app.post("/incidents/{incident_id}/tags")
    def add_tags(
        incident_id: str,
        body: TagsRequest,
        _: str = Depends(_auth),
    ):
        _get_or_404(incident_store, incident_id)
        updated = incident_store.add_tags(incident_id, body.tags)
        return {"id": updated["id"], "tags": updated["metadata"].get("tags", [])}

    # ── Reprocessamento ───────────────────────────────────────────────────

    @app.get("/reprocess-jobs", response_model=List[ReprocessJobResponse])
    def list_reprocess_jobs(
        job_status: Optional[str] = Query(default=None, alias="status"),
        _: str = Depends(_auth),
    ):
        return incident_store.list_reprocess_jobs(status=job_status)

    # ── Disparo manual do bot ─────────────────────────────────────────────

    _bot_state: dict = {"status": "idle", "message": "Aguardando disparo.", "last_run": None, "results": None}
    _bot_lock = threading.Lock()

    @app.post("/run")
    def rodar_agora(_: str = Depends(_auth)):
        if not _bot_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="Bot já está rodando.")

        def _executar():
            try:
                _bot_state["status"] = "running"
                _bot_state["message"] = "Autenticando com o Google..."
                from src.infrastructure.google.auth import construir_servicos
                from src.shared.config import apply_db_settings
                config = apply_db_settings(_base_config, _settings.get_all())
                cal_svc, meet_svc, gmail_svc, _drive_svc = construir_servicos(
                    config.credentials_path, config.token_path
                )
                _bot_state["message"] = "Processando eventos do calendário..."
                from src.application.orchestrator import rodar_bot
                results = rodar_bot(cal_svc, meet_svc, gmail_svc, config)
                _bot_state["status"] = "done"
                _bot_state["message"] = "Concluído com sucesso."
                _bot_state["results"] = results
            except Exception as exc:
                _bot_state["status"] = "error"
                _bot_state["message"] = str(exc)
            finally:
                _bot_state["last_run"] = datetime.now(timezone.utc).isoformat()
                _bot_lock.release()

        threading.Thread(target=_executar, daemon=True).start()
        return {"status": "started"}

    @app.get("/run/status")
    def status_bot(_: str = Depends(_auth)):
        return _bot_state

    # ── Stats ─────────────────────────────────────────────────────────────

    @app.get("/stats")
    def get_stats(_: str = Depends(_auth)):
        return incident_store.get_stats()

    # ── Configurações ──────────────────────────────────────────────────────

    @app.get("/config", response_model=SettingsResponse)
    def get_config(_: str = Depends(_auth)):
        return _settings.get_all()

    @app.post("/config", response_model=SettingsResponse)
    def save_config(body: SettingsRequest, _: str = Depends(_auth)):
        saved = _settings.set_all(body.model_dump())
        _reiniciar_scheduler(_base_config, saved)
        return saved

    # ── Setup de credenciais Google ────────────────────────────────────────

    _oauth_state: dict = {}

    @app.get("/setup/status")
    def setup_status(_: str = Depends(_auth)):
        return {
            "credentials": os.path.exists(_base_config.credentials_path),
            "token": os.path.exists(_base_config.token_path),
        }

    @app.get("/setup/account")
    def setup_account(_: str = Depends(_auth)):
        if not os.path.exists(_base_config.token_path):
            return {"email": None}
        try:
            from src.infrastructure.google.auth import construir_servicos
            cal_svc, _, _, _ = construir_servicos(_base_config.credentials_path, _base_config.token_path)
            cal = cal_svc.calendars().get(calendarId="primary").execute()
            return {"email": cal.get("id")}
        except Exception as exc:
            return {"email": None, "error": str(exc)}

    @app.post("/setup/credentials")
    async def upload_credentials(
        file: UploadFile = File(...),
        _: str = Depends(_auth),
    ):
        content = await file.read()
        try:
            data = json.loads(content)
        except Exception:
            raise HTTPException(status_code=400, detail="Arquivo inválido: não é um JSON válido.")
        if "installed" not in data and "web" not in data:
            raise HTTPException(status_code=400, detail="Arquivo inválido: não parece um credentials.json do Google.")
        path = _base_config.credentials_path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        return {"ok": True}

    @app.get("/setup/debug")
    def setup_debug(_: str = Depends(_auth)):
        import json as _json
        from google_auth_oauthlib.flow import Flow as _Flow
        if not os.path.exists(_base_config.credentials_path):
            return {"error": "credentials.json não encontrado", "path": _base_config.credentials_path}
        with open(_base_config.credentials_path) as f:
            creds_data = _json.load(f)
        client_conf = creds_data.get("web", creds_data.get("installed", {}))
        redirect_uri = client_conf.get("redirect_uris", [""])[0]
        if not os.getenv("RENDER"): os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
        flow = _Flow.from_client_secrets_file(
            _base_config.credentials_path,
            scopes=SCOPES,
            redirect_uri=redirect_uri,
        )
        auth_url, _ = flow.authorization_url(prompt="consent", access_type="offline")
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(auth_url)
        params = parse_qs(parsed.query)
        return {
            "credentials_path": _base_config.credentials_path,
            "client_type": "web" if "web" in creds_data else "installed",
            "client_id": client_conf.get("client_id"),
            "redirect_uris_no_arquivo": client_conf.get("redirect_uris", []),
            "redirect_uri_enviado_ao_google": params.get("redirect_uri", [""])[0],
            "auth_url_completa": auth_url,
        }

    @app.get("/setup/authorize")
    def setup_authorize(request: Request, _: str = Depends(_auth)):
        import json as _json
        from google_auth_oauthlib.flow import Flow
        if not os.path.exists(_base_config.credentials_path):
            raise HTTPException(status_code=400, detail="credentials.json não encontrado.")
        if not os.getenv("RENDER"): os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
        with open(_base_config.credentials_path) as f:
            creds_data = _json.load(f)
        client_conf = creds_data.get("web", creds_data.get("installed", {}))
        redirect_uris = client_conf.get("redirect_uris", [])
        if not redirect_uris:
            raise HTTPException(status_code=400, detail="Nenhum redirect_uri encontrado no credentials.json.")
        redirect_uri = redirect_uris[0]
        flow = Flow.from_client_secrets_file(
            _base_config.credentials_path,
            scopes=SCOPES,
            redirect_uri=redirect_uri,
        )
        auth_url, state = flow.authorization_url(prompt="consent", access_type="offline")
        _oauth_state.update({"state": state, "redirect_uri": redirect_uri, "flow": flow})
        return RedirectResponse(auth_url)

    @app.get("/setup/callback")
    def setup_callback(
        request: Request,
        code: Optional[str] = Query(default=None),
        state: Optional[str] = Query(default=None),
        error: Optional[str] = Query(default=None),
    ):
        if error:
            return RedirectResponse(f"/?setup_error={error}")
        stored_state = _oauth_state.get("state")
        stored_flow = _oauth_state.get("flow")
        if not stored_state or state != stored_state or stored_flow is None:
            raise HTTPException(status_code=400, detail="Estado OAuth inválido ou sessão expirada.")
        if not os.getenv("RENDER"): os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
        stored_flow.fetch_token(authorization_response=str(request.url))
        creds = stored_flow.credentials
        token_path = _base_config.token_path
        os.makedirs(os.path.dirname(os.path.abspath(token_path)), exist_ok=True)
        with open(token_path, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
        _oauth_state.clear()
        return RedirectResponse("/")

    return app


app = create_app()
