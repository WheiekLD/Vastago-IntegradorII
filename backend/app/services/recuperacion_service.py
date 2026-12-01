"""Recuperación por correo verificado: PIN de un uso, caducidad y límite persistente."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import uuid

from flask import current_app, g, request
from app.db import transaction
from app.repositories.analitica import AuditoriaRepository
from app.repositories.correo import CorreoRepository
from app.repositories.usuarios import SesionRepository, UsuarioRepository
from app.security import cifrar, hash_password, verify_password

MINUTOS = 15
INTENTOS = 5
ERROR_CODIGO = "Código incorrecto, vencido o ya utilizado. Solicita uno nuevo si es necesario."


class RecuperacionError(Exception):
    def __init__(self, mensaje, status=400):
        super().__init__(mensaje)
        self.status = status


def _configurada():
    if not current_app.config.get("RESEND_API_KEY") or not current_app.config.get("EMAIL_SCHEDULER_ENABLED"):
        raise RecuperacionError("El envío de recuperación no está habilitado. Configura Resend y activa el servicio de correo.", 503)


def _hash(solicitud, codigo):
    return hmac.new(current_app.config["JWT_SECRET"].encode(),
                    f"recuperacion:{solicitud}:{codigo}".encode(), hashlib.sha256).hexdigest()


def _preparar(proposito):
    identifier = str(uuid.uuid4())
    codigo = f"{secrets.randbelow(1000000):06d}"
    verbo = "verificar tu correo de recuperación" if proposito == "verificacion" else "restablecer tu contraseña"
    html = (f"<h2>Vástago y Co</h2><p>Tu código para {verbo} es:</p>"
            f"<p><strong>{codigo}</strong></p><p>Vence en {MINUTOS} minutos y solo puede usarse una vez. "
            "No compartas este código. Si no lo solicitaste, ignora este mensaje.</p>")
    # El trabajo criptográfico también se realiza cuando la cuenta no existe.
    return identifier, _hash(identifier, codigo), cifrar(html)


def _invalidar(cur, uid, proposito=None):
    cur.execute("UPDATE recuperacion_solicitudes SET usado_en=now() "
                "WHERE usuario_id=%s AND usado_en IS NULL AND (%s IS NULL OR proposito=%s) RETURNING id",
                (uid, proposito, proposito))
    ids = ["auth:" + str(r["id"]) for r in cur.fetchall()]
    if ids:
        cur.execute("UPDATE correo_envios SET contenido_cifrado=NULL,caduca_en=now(), "
                    "estado=CASE WHEN estado IN ('Pendiente','Procesando') THEN 'Fallido' ELSE estado END, "
                    "error=CASE WHEN estado IN ('Pendiente','Procesando') THEN 'Código sustituido o utilizado' ELSE error END "
                    "WHERE clave=ANY(%s)", (ids,))


def _crear(cur, user, destino, proposito, preparada):
    _invalidar(cur, user["id"], proposito)
    identifier, digest, html = preparada
    expira = datetime.now(timezone.utc) + timedelta(minutes=MINUTOS)
    cur.execute("INSERT INTO recuperacion_solicitudes(id,usuario_id,proposito,destino,codigo_hash,version_usuario,expira_en) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s)",
                (identifier, user["id"], proposito, destino, digest, user["token_version"], expira))
    asunto = "Vástago y Co: verifica tu correo de recuperación" if proposito == "verificacion" else "Vástago y Co: recupera tu cuenta"
    CorreoRepository(cur).encolar("auth:" + identifier, destino, asunto, "", proposito,
                                 contenido_cifrado=html, caduca_en=expira)


def solicitar(email):
    _configurada()
    preparada = _preparar("recuperacion")
    with transaction() as cur:
        user = UsuarioRepository(cur).find_by_email(email, bloquear=True)
        if user and user["activo"] and user["correo_recuperacion"] and user["recuperacion_verificada_en"]:
            _crear(cur, user, user["correo_recuperacion"], "recuperacion", preparada)
        # No se revela si el correo corporativo existe o tiene recuperación configurada.
        AuditoriaRepository(cur).registrar("RECUPERACION_SOLICITADA", ip=request.remote_addr)
    return preparada[0]


def configurar(uid, destino, actual):
    _configurada()
    preparada = _preparar("verificacion")
    with transaction() as cur:
        cur.execute("SELECT * FROM usuarios WHERE id=%s FOR UPDATE", (uid,))
        user = cur.fetchone()
        if not user or not user["activo"] or not verify_password(actual, user["password_hash"]):
            AuditoriaRepository(cur).registrar("CONTACTO_RECUPERACION_RECHAZADO", uid, ip=request.remote_addr, exito=False)
            error = RecuperacionError("La contraseña actual es incorrecta")
        else:
            _crear(cur, user, destino, "verificacion", preparada)
            AuditoriaRepository(cur).registrar("CONTACTO_RECUPERACION_SOLICITADO", uid, ip=request.remote_addr)
            error = None
    if error:
        raise error
    return preparada[0]


def contacto(uid):
    with transaction() as cur:
        cur.execute("SELECT correo_recuperacion AS correo,recuperacion_verificada_en IS NOT NULL AS verificado "
                    "FROM usuarios WHERE id=%s", (uid,))
        return cur.fetchone()


def _comprobar(cur, identifier, codigo, proposito, uid=None):
    # Mismo orden de bloqueos que login, refresh y cambios de contraseña.
    cur.execute("SELECT * FROM usuarios WHERE id=(SELECT usuario_id FROM recuperacion_solicitudes WHERE id=%s) FOR UPDATE", (identifier,))
    user = cur.fetchone()
    cur.execute("SELECT * FROM recuperacion_solicitudes WHERE id=%s FOR UPDATE", (identifier,))
    solicitud = cur.fetchone()
    if (not user or not solicitud or not user["activo"] or solicitud["proposito"] != proposito
            or (uid is not None and user["id"] != uid) or solicitud["usado_en"]
            or solicitud["expira_en"] <= datetime.now(timezone.utc) or solicitud["intentos"] >= INTENTOS
            or solicitud["version_usuario"] != user["token_version"]):
        return None, None
    cur.execute("UPDATE recuperacion_solicitudes SET intentos=intentos+1 WHERE id=%s", (identifier,))
    if not hmac.compare_digest(solicitud["codigo_hash"], _hash(identifier, codigo)):
        return None, None
    return user, solicitud


def verificar(identifier, codigo, uid):
    error = None
    with transaction() as cur:
        user, solicitud = _comprobar(cur, identifier, codigo, "verificacion", uid)
        if not user:
            error = RecuperacionError(ERROR_CODIGO)
            AuditoriaRepository(cur).registrar("CODIGO_RECUPERACION_RECHAZADO", uid, ip=request.remote_addr, exito=False)
        else:
            cur.execute("UPDATE usuarios SET correo_recuperacion=%s,recuperacion_verificada_en=now() WHERE id=%s",
                        (solicitud["destino"], uid))
            _invalidar(cur, uid)
            AuditoriaRepository(cur).registrar("CONTACTO_RECUPERACION_VERIFICADO", uid, ip=request.remote_addr)
    if error:
        raise error


def restablecer(identifier, codigo, nueva):
    error = None
    with transaction() as cur:
        user, solicitud = _comprobar(cur, identifier, codigo, "recuperacion")
        if not user:
            error = RecuperacionError(ERROR_CODIGO)
            AuditoriaRepository(cur).registrar("CODIGO_RECUPERACION_RECHAZADO", ip=request.remote_addr, exito=False)
        elif verify_password(nueva, user["password_hash"]):
            error = RecuperacionError("La nueva contraseña debe ser diferente")
        else:
            # La identidad se acaba de comprobar mediante su correo verificado.
            g.usuario = {"id": user["id"], "nombre": user["nombre"]}
            cur.execute("SELECT set_config('app.actor_id',%s,true)", (str(user["id"]),))
            UsuarioRepository(cur).cambiar_password(user["id"], hash_password(nueva))
            SesionRepository(cur).revocar_todas(user["id"])
            _invalidar(cur, user["id"])
            AuditoriaRepository(cur).registrar("PASSWORD_RECUPERADA", user["id"],
                                              detalle={"medio": "correo verificado"}, ip=request.remote_addr)
    # Confirmar intentos fallidos antes de devolver el error.
    if error:
        raise error
