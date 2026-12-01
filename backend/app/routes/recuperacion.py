import re
import uuid
from flask import Blueprint, current_app, g, jsonify, make_response, request
from app.extensions import limitar_solicitudes
from app.security import login_required, validar_politica_password
from app.services import recuperacion_service as svc

bp = Blueprint("recuperacion", __name__, url_prefix="/api/auth")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[^@\s]{2,}$")


@bp.errorhandler(svc.RecuperacionError)
def error_recuperacion(error):
    return jsonify(error=str(error)), error.status


def _email(value):
    if not isinstance(value, str) or len(value) > 120 or not EMAIL_RE.fullmatch(value.strip()):
        raise svc.RecuperacionError("Ingresa un correo válido")
    return value.strip().lower()


def _datos_codigo(data):
    if not isinstance(data, dict) or not isinstance(data.get("codigo"), str) or not re.fullmatch(r"[0-9]{6}", data["codigo"]):
        raise svc.RecuperacionError("Ingresa el código de seis dígitos del correo")
    try:
        identifier = str(uuid.UUID(str(data.get("solicitud_id", ""))))
    except ValueError as exc:
        raise svc.RecuperacionError(svc.ERROR_CODIGO) from exc
    return identifier, data["codigo"]


@bp.get("/politica")
def politica():
    return jsonify(min_caracteres=10, max_bytes=72, mayuscula=True, minuscula=True, numero=True, simbolo=True,
                   max_intentos=current_app.config["MAX_LOGIN_ATTEMPTS"],
                   bloqueo_minutos=current_app.config["LOCKOUT_MINUTES"], codigo_minutos=svc.MINUTOS)


@bp.post("/recuperacion/solicitar")
@limitar_solicitudes("recuperacion-solicitar", 3)
def solicitar():
    data = request.get_json(silent=True)
    email = _email(data.get("email") if isinstance(data, dict) else None)
    identifier = svc.solicitar(email)
    return jsonify(solicitud_id=identifier, mensaje="Si tu cuenta tiene un correo de recuperación verificado, recibirás un código. Revisa también la carpeta de spam."), 202


@bp.post("/recuperacion/restablecer")
@limitar_solicitudes("recuperacion-codigo", 10)
def restablecer():
    data = request.get_json(silent=True)
    identifier, codigo = _datos_codigo(data)
    nueva = data.get("nueva")
    if not isinstance(nueva, str):
        raise svc.RecuperacionError("Ingresa tu nueva contraseña")
    errores = validar_politica_password(nueva)
    if errores:
        raise svc.RecuperacionError("Contraseña débil: " + ", ".join(errores))
    svc.restablecer(identifier, codigo, nueva)
    response = make_response(jsonify(ok=True))
    response.delete_cookie("vastago_rt", path="/api/auth")
    return response


@bp.get("/recuperacion/contacto")
@login_required()
def contacto():
    return jsonify(svc.contacto(g.usuario["id"]))


@bp.post("/recuperacion/contacto")
@login_required()
@limitar_solicitudes("recuperacion-contacto", 3)
def configurar():
    data = request.get_json(silent=True)
    destino = _email(data.get("email") if isinstance(data, dict) else None)
    actual = data.get("actual")
    if not isinstance(actual, str) or not actual or len(actual.encode()) > 72:
        raise svc.RecuperacionError("Ingresa tu contraseña actual")
    identifier = svc.configurar(g.usuario["id"], destino, actual)
    return jsonify(solicitud_id=identifier, mensaje="Solicitud de código registrada. Revisa tu nuevo correo en unos instantes. Vence en 15 minutos."), 202


@bp.post("/recuperacion/verificar")
@login_required()
@limitar_solicitudes("recuperacion-verificar", 10)
def verificar():
    identifier, codigo = _datos_codigo(request.get_json(silent=True))
    svc.verificar(identifier, codigo, g.usuario["id"])
    return jsonify(ok=True)
