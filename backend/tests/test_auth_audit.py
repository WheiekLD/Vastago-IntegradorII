"""Regresiones de autenticación detectadas en la revisión de auditoría."""
import time
from uuid import uuid4

import jwt

from app.db import transaction
from app.extensions import limitar_login
from conftest import login


def test_login_rechaza_payloads_no_objeto_sin_error_interno(client):
    for value in ([1], "texto", {"email": [1], "password": "clave"}):
        assert client.post("/api/auth/login", json=value).status_code == 401


def test_crear_usuario_valida_tipos_y_no_trunca_campos(client, tokens):
    for payload in ([1], {"nombre": "A" * 101, "email": "long@example.com", "rol": "Gerente", "password": "ClaveValida#2026"}):
        assert client.post("/api/auth/usuarios", json=payload, headers=tokens["admin"]).status_code == 400


def test_jwt_con_sujeto_no_numerico_no_produce_500(client, app):
    token = jwt.encode({"sub": "texto", "rol": "Administrador", "exp": time.time() + 60},
                       app.config["JWT_SECRET"], algorithm="HS256")
    assert client.get("/api/auth/usuarios", headers={"Authorization": "Bearer " + token}).status_code == 401


def test_contador_login_compartido_y_atomicamente_incrementado(app):
    # Contextos separados simulan distintos workers compartiendo PostgreSQL.
    old = app.config["RATELIMIT_ENABLED"]
    app.config["RATELIMIT_ENABLED"] = True
    original_secret = app.config["JWT_SECRET"]
    app.config["JWT_SECRET"] = uuid4().hex

    @limitar_login
    def example():
        return "ok"

    try:
        for _ in range(10):
            with app.test_request_context(environ_base={"REMOTE_ADDR": "203.0.113.81"}):
                assert example() == "ok"
        with app.test_request_context(environ_base={"REMOTE_ADDR": "203.0.113.81"}):
            response = example()
            assert response.status_code == 429
            assert 1 <= int(response.headers["Retry-After"]) <= 60
        with app.test_request_context(environ_base={"REMOTE_ADDR": "203.0.113.82"}):
            assert example() == "ok"
    finally:
        app.config["RATELIMIT_ENABLED"] = old
        app.config["JWT_SECRET"] = original_secret


def test_reutilizacion_refresh_se_registra(client):
    first = login(client, "gerente@vastagoyco.pe")
    cookie = first.headers["Set-Cookie"].split(";")[0]
    headers = {"X-Requested-With": "vastago-web"}
    assert client.post("/api/auth/refresh", headers=headers).status_code == 200
    attacker = client.application.test_client(use_cookies=False)
    assert attacker.post("/api/auth/refresh", headers={**headers, "Cookie": cookie}).status_code == 401
    with transaction() as cur:
        cur.execute("SELECT count(*) AS n FROM auditoria WHERE accion='REFRESH_RECHAZADO' AND NOT exito")
        assert cur.fetchone()["n"] >= 1
