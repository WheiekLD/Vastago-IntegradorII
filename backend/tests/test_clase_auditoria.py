"""Requisitos de la exposición: recuperación propia, identidad, cambios y tiempos reales.

La entrega a Resend se sustituye en estas pruebas; no se envían correos reales.
"""
import json
import re
from uuid import uuid4

import pytest
from psycopg2 import errors
from app.db import transaction
from app.security import descifrar
from app.services import correo_service
from app.services import recuperacion_service as recovery
from conftest import PWD, login

CODIGO = "112233"
NUEVA = "CuentaRecuperada#2026"


@pytest.fixture
def cuenta(client, tokens, app, monkeypatch):
    monkeypatch.setitem(app.config, "RESEND_API_KEY", "clave-ficticia-solo-pruebas")
    monkeypatch.setitem(app.config, "EMAIL_SCHEDULER_ENABLED", True)
    monkeypatch.setattr(recovery.secrets, "randbelow", lambda n: int(CODIGO))
    email = f"recuperacion-{uuid4().hex[:12]}@example.com"
    r = client.post("/api/auth/usuarios", headers=tokens["admin"], json={
        "nombre": "Cuenta de prueba de recuperación", "email": email, "password": PWD, "rol": "Gerente"})
    assert r.status_code == 201
    uid = r.get_json()["id"]
    session = login(client, email).get_json()
    return {"id": uid, "email": email, "headers": {"Authorization": "Bearer " + session["access_token"]}}


def configurar(client, cuenta):
    r = client.post("/api/auth/recuperacion/contacto", headers=cuenta["headers"],
                    json={"email": "buzon-propio@example.com", "actual": PWD})
    assert r.status_code == 202
    return r.get_json()["solicitud_id"]


def verificar(client, cuenta):
    identifier = configurar(client, cuenta)
    r = client.post("/api/auth/recuperacion/verificar", headers=cuenta["headers"],
                    json={"solicitud_id": identifier, "codigo": CODIGO})
    assert r.status_code == 200


def solicitar(client, cuenta):
    r = client.post("/api/auth/recuperacion/solicitar", json={"email": cuenta["email"]})
    assert r.status_code == 202
    return r.get_json()["solicitud_id"]


def restablecer(client, identifier, codigo=CODIGO):
    return client.post("/api/auth/recuperacion/restablecer", json={
        "solicitud_id": identifier, "codigo": codigo, "nueva": NUEVA})


def test_recuperacion_requiere_correo_previamente_verificado(client, cuenta):
    unknown = client.post("/api/auth/recuperacion/solicitar", json={"email": "no-existe@example.com"})
    known = client.post("/api/auth/recuperacion/solicitar", json={"email": cuenta["email"]})
    assert unknown.status_code == known.status_code == 202
    assert unknown.get_json()["mensaje"] == known.get_json()["mensaje"]
    assert set(unknown.get_json()) == set(known.get_json()) == {"solicitud_id", "mensaje"}
    assert restablecer(client, known.get_json()["solicitud_id"]).status_code == 400
    with transaction() as cur:
        cur.execute("SELECT count(*) AS n FROM recuperacion_solicitudes WHERE usuario_id=%s", (cuenta["id"],))
        assert cur.fetchone()["n"] == 0


def test_contacto_no_cambia_sin_password_y_codigo_propio(client, cuenta, tokens):
    r = client.post("/api/auth/recuperacion/contacto", headers=cuenta["headers"],
                    json={"email": "otra@example.com", "actual": "incorrecta"})
    assert r.status_code == 400
    identifier = configurar(client, cuenta)
    r = client.post("/api/auth/recuperacion/verificar", headers=tokens["gerente"],
                    json={"solicitud_id": identifier, "codigo": CODIGO})
    assert r.status_code == 400
    assert client.get("/api/auth/recuperacion/contacto", headers=cuenta["headers"]).get_json()["verificado"] is False
    r = client.post("/api/auth/recuperacion/verificar", headers=cuenta["headers"],
                    json={"solicitud_id": identifier, "codigo": CODIGO})
    assert r.status_code == 200


def test_codigo_cifrado_no_se_expone_en_api_ni_historial(client, cuenta, tokens, app):
    identifier = configurar(client, cuenta)
    with transaction() as cur:
        cur.execute("SELECT s.codigo_hash,e.* FROM recuperacion_solicitudes s JOIN correo_envios e "
                    "ON e.clave='auth:'||s.id::text WHERE s.id=%s", (identifier,))
        row = cur.fetchone()
        assert row["contenido"] == ""
        assert len(row["codigo_hash"]) == 64 and CODIGO not in row["codigo_hash"]
        assert CODIGO.encode() not in bytes(row["contenido_cifrado"])
        with app.app_context():
            assert CODIGO in descifrar(row["contenido_cifrado"])
    response = client.get("/api/correo", headers=tokens["admin"]).get_data(as_text=True)
    assert "contenido_cifrado" not in response and "codigo_hash" not in response and CODIGO not in response


def test_quinto_codigo_erroneo_inutiliza_solicitud_y_confirma_contador(client, cuenta):
    verificar(client, cuenta)
    identifier = solicitar(client, cuenta)
    for _ in range(5):
        assert restablecer(client, identifier, "000000").status_code == 400
    assert restablecer(client, identifier).status_code == 400
    with transaction() as cur:
        cur.execute("SELECT intentos FROM recuperacion_solicitudes WHERE id=%s", (identifier,))
        assert cur.fetchone()["intentos"] == 5
    assert restablecer(client, solicitar(client, cuenta)).status_code == 200


@pytest.mark.parametrize("causa", ["vencido", "version", "inactivo", "sustituido"])
def test_codigo_invalido_no_modifica_password(client, cuenta, causa):
    verificar(client, cuenta)
    identifier = solicitar(client, cuenta)
    with transaction() as cur:
        if causa == "vencido":
            cur.execute("UPDATE recuperacion_solicitudes SET expira_en=now()-interval '1 second' WHERE id=%s", (identifier,))
        elif causa == "version":
            cur.execute("UPDATE usuarios SET token_version=token_version+1 WHERE id=%s", (cuenta["id"],))
        elif causa == "inactivo":
            cur.execute("UPDATE usuarios SET activo=false WHERE id=%s", (cuenta["id"],))
    if causa == "sustituido":
        solicitar(client, cuenta)
    assert restablecer(client, identifier).status_code == 400


def test_recuperar_desbloquea_revoca_sesiones_y_codigo_no_reutilizable(client, cuenta):
    verificar(client, cuenta)
    identifier = solicitar(client, cuenta)
    cookie = client.get_cookie("vastago_rt", path="/api/auth").value
    with transaction() as cur:
        cur.execute("UPDATE usuarios SET bloqueado_hasta=now()+interval '15 minutes',intentos_fallidos=5 WHERE id=%s", (cuenta["id"],))
    assert restablecer(client, identifier).status_code == 200
    assert restablecer(client, identifier).status_code == 400
    assert client.get("/api/reportes?tipo=inventario", headers=cuenta["headers"]).status_code == 401
    other = client.application.test_client(use_cookies=False)
    assert other.post("/api/auth/refresh", headers={"Cookie": "vastago_rt=" + cookie, "X-Requested-With": "vastago-web"}).status_code == 401
    assert login(client, cuenta["email"], NUEVA).status_code == 200
    with transaction() as cur:
        cur.execute("SELECT intentos_fallidos,bloqueado_hasta FROM usuarios WHERE id=%s", (cuenta["id"],))
        assert cur.fetchone() == {"intentos_fallidos": 0, "bloqueado_hasta": None}


def test_recuperacion_no_disimula_falta_de_configuracion(client, cuenta, app, monkeypatch):
    monkeypatch.setitem(app.config, "RESEND_API_KEY", "")
    for email in (cuenta["email"], "no-existe@example.com"):
        assert client.post("/api/auth/recuperacion/solicitar", json={"email": email}).status_code == 503


def test_correo_codigo_vencido_no_se_envia_ni_reintenta(client, cuenta, monkeypatch):
    identifier = configurar(client, cuenta)
    with transaction() as cur:
        cur.execute("UPDATE correo_envios SET caduca_en=now()-interval '1 second' WHERE clave=%s RETURNING id", ("auth:" + identifier,))
        job_id = cur.fetchone()["id"]
        # Aislar la reclamación para que no procese solicitudes de otras pruebas.
        cur.execute("UPDATE correo_envios SET estado='Fallido' WHERE estado IN ('Pendiente','Procesando') AND id<>%s", (job_id,))
    monkeypatch.setattr(correo_service.requests, "post", lambda *a, **kw: pytest.fail("No debe contactar al proveedor"))
    assert correo_service.procesar_uno() is False
    from app.repositories.correo import CorreoRepository
    assert CorreoRepository().reintentar(job_id) is None
    with transaction() as cur:
        cur.execute("SELECT contenido_cifrado,estado FROM correo_envios WHERE id=%s", (job_id,))
        assert cur.fetchone() == {"contenido_cifrado": None, "estado": "Fallido"}


def test_adaptador_envia_codigo_y_borra_cuerpo_cifrado_al_aceptar(client, cuenta, monkeypatch, app):
    identifier = configurar(client, cuenta)
    with transaction() as cur:
        cur.execute("UPDATE correo_envios SET estado='Fallido' WHERE estado IN ('Pendiente','Procesando') AND clave<>%s", ("auth:" + identifier,))
    recibidos = []

    def proveedor(url, **kw):
        recibidos.append(kw["json"])
        return type("Respuesta", (), {"status_code": 200, "json": lambda self: {"id": "envio-de-prueba"}})()

    monkeypatch.setattr(correo_service.requests, "post", proveedor)
    with app.app_context():
        assert correo_service.procesar_uno()
    assert len(recibidos) == 1 and CODIGO in recibidos[0]["html"]
    assert recibidos[0]["to"] == ["buzon-propio@example.com"]
    with transaction() as cur:
        cur.execute("SELECT contenido_cifrado,estado FROM correo_envios WHERE clave=%s", ("auth:" + identifier,))
        assert cur.fetchone() == {"contenido_cifrado": None, "estado": "Aceptado"}


def test_bitacora_identifica_nombre_y_valor_anterior_nuevo_sin_secretos(client, cuenta, tokens):
    data = {"nombre": "Nombre corregido", "email": cuenta["email"], "rol": "Almacenero", "telefono": ""}
    assert client.put(f"/api/auth/usuarios/{cuenta['id']}", headers=tokens["admin"], json=data).status_code == 200
    rows = client.get("/api/auth/auditoria", headers=tokens["admin"]).get_json()
    row = next(r for r in rows if r["accion"] == "DATOS_UPDATE" and r["entidad"] == "usuarios" and r["detalle"]["clave"].get("id") == cuenta["id"])
    assert row["actor_nombre"] == "Arnold Lujan Aderiano"
    assert row["detalle"]["cambios"]["nombre"] == {"antes": "Cuenta de prueba de recuperación", "despues": "Nombre corregido"}
    assert "password_hash" not in row["detalle"]["cambios"] and "telefono_cifrado" not in row["detalle"]["cambios"]
    assert row["fecha"] and row["ip"]


def test_metrica_corresponde_peticion_real_identidad_ruta_y_resultado(client, tokens):
    response = client.get("/api/auth/usuarios?dato=secreto-no-registrar", headers=tokens["admin"])
    assert response.status_code == 200
    duration = float(re.fullmatch(r"app;dur=([\d.]+)", response.headers["Server-Timing"])[1])
    assert duration >= 0
    with transaction() as cur:
        cur.execute("SELECT actor_nombre,ruta,http,duracion_ms FROM mediciones_operaciones WHERE id=%s", (response.headers["X-Request-ID"],))
        row = cur.fetchone()
        assert row["actor_nombre"] == "Arnold Lujan Aderiano" and row["ruta"] == "/api/auth/usuarios"
        assert row["http"] == 200 and float(row["duracion_ms"]) == duration
    denied = client.get("/api/auth/usuarios", headers=tokens["gerente"])
    assert denied.status_code == 403 and "Server-Timing" in denied.headers


def test_politica_publica_concuerda_con_bloqueo_configurado(client, app):
    policy = client.get("/api/auth/politica").get_json()
    assert policy["max_intentos"] == app.config["MAX_LOGIN_ATTEMPTS"]
    assert policy["bloqueo_minutos"] == app.config["LOCKOUT_MINUTES"]
    assert policy["min_caracteres"] == 10 and policy["max_bytes"] == 72


def test_al_caducar_bloqueo_comienza_nuevo_grupo_de_intentos(client, cuenta):
    with transaction() as cur:
        cur.execute("UPDATE usuarios SET bloqueado_hasta=now()-interval '1 second',intentos_fallidos=5 WHERE id=%s", (cuenta["id"],))
    assert login(client, cuenta["email"], "contraseña-incorrecta").status_code == 401
    with transaction() as cur:
        cur.execute("SELECT intentos_fallidos,bloqueado_hasta FROM usuarios WHERE id=%s", (cuenta["id"],))
        assert cur.fetchone() == {"intentos_fallidos": 1, "bloqueado_hasta": None}


def test_solicitud_recuperacion_tiene_limite_compartido_por_ip(client, cuenta, app, monkeypatch):
    monkeypatch.setitem(app.config, "RATELIMIT_ENABLED", True)
    monkeypatch.setitem(app.config, "JWT_SECRET", uuid4().hex)
    for _ in range(3):
        assert client.post("/api/auth/recuperacion/solicitar", json={"email": cuenta["email"]}).status_code == 202
    r = client.post("/api/auth/recuperacion/solicitar", json={"email": cuenta["email"]})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0


@pytest.mark.parametrize("statement", [
    "UPDATE usuarios SET nombre='   ' WHERE id=1",
    "UPDATE productos SET lleva_centro=true,centro_por_unidad=NULL,centro_etapa=1 WHERE id=1",
])
def test_base_rechaza_obligatorios_vacios_e_inconsistencias_aun_sin_interfaz(client, statement):
    with pytest.raises(errors.CheckViolation):
        with transaction() as cur:
            cur.execute(statement)
