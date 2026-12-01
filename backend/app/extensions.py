from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from datetime import datetime, timezone
from functools import wraps
import hashlib
import hmac
from flask import current_app, jsonify, request
from app.db import transaction

limiter = Limiter(key_func=get_remote_address, default_limits=["300 per minute"], storage_uri="memory://")


def limitar_solicitudes(ambito, limite):
    """Contador por IP y operación compartido por todos los workers."""
    def decorate(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not current_app.config["RATELIMIT_ENABLED"]:
                return fn(*args, **kwargs)
            address = request.remote_addr or "desconocida"
            material = f"{ambito}:{address}".encode()
            key = hmac.new(current_app.config["JWT_SECRET"].encode(), material, hashlib.sha256).hexdigest()
            with transaction() as cur:
                cur.execute("DELETE FROM auth_limites WHERE ventana < now() - interval '1 day'")
                cur.execute("INSERT INTO auth_limites(clave,ventana,intentos) "
                            "VALUES(%s,date_trunc('minute',now()),1) "
                            "ON CONFLICT(clave,ventana) DO UPDATE SET intentos=auth_limites.intentos+1 "
                            "RETURNING intentos", (key,))
                attempts = cur.fetchone()["intentos"]
            if attempts > limite:
                from app.repositories.analitica import AuditoriaRepository
                accion = "LOGIN_LIMITADO" if ambito == "login" else "AUDITORIA_LIMITADA" if ambito == "auditorias" else "RECUPERACION_LIMITADA"
                AuditoriaRepository().registrar(accion,
                                                ip=address, exito=False, detalle={"operacion": ambito})
                response = jsonify(error="Demasiados intentos. Espera un minuto antes de volver a intentar.")
                response.status_code = 429
                response.headers["Retry-After"] = str(60 - datetime.now(timezone.utc).second)
                return response
            return fn(*args, **kwargs)
        return wrapper
    return decorate


limitar_login = limitar_solicitudes("login", 10)
