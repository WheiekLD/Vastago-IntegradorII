"""Portal administrativo: autorización, pruebas reales, persistencia y evidencias."""
import hashlib
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile
from io import BytesIO
from PIL import Image

import pytest
from psycopg2 import errors
from app.db import transaction
from app.services.auditoria_catalogo import CATALOGO


@pytest.fixture
def portal(app, monkeypatch, tmp_path):
    monkeypatch.setitem(app.config, "AUDIT_RUN_INLINE", True)
    monkeypatch.setitem(app.config, "AUDIT_PUBLIC_URL", "http://127.0.0.1:8000")
    monkeypatch.setitem(app.config, "AUDIT_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setitem(app.config, "AUDIT_RESTORE_DATABASE_URL", "")


def ejecutar(client, tokens, slug, key=None):
    response = client.post(f"/api/auditorias/{slug}/ejecutar", headers=tokens["admin"],
                           json={"solicitud_id": key or str(uuid4())})
    assert response.status_code == 202, response.get_json()
    return client.get("/api/auditorias/ejecuciones/" + response.get_json()["id"], headers=tokens["admin"]).get_json()


@pytest.fixture
def backup_adapter(monkeypatch):
    # Sustituir pg_dump en la prueba del transporte del archivo. La restauración
    # real se verifica aparte contra una base local independiente.
    from app import respaldo

    def crear(directory, snapshot=None):
        assert snapshot
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        identifier = str(uuid4())
        name = "prueba-" + identifier + ".dump.aes"
        content = b"archivo-de-prueba-del-adaptador"
        (root / name).write_bytes(content)
        manifest = {"id": identifier, "archivo": name, "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(), "formato": "Adaptador de prueba"}
        (root / name).with_suffix(".json").write_text(json.dumps(manifest), encoding="utf-8")
        return manifest
    monkeypatch.setattr(respaldo, "crear", crear)


def test_catalogo_solo_administrador_y_diez_apartados(client, tokens, portal):
    assert client.get("/api/auditorias").status_code == 401
    for role in ("jefe", "almacen", "gerente", "op1"):
        assert client.get("/api/auditorias", headers=tokens[role]).status_code == 403
    data = client.get("/api/auditorias", headers=tokens["admin"]).get_json()
    assert len(data) == 10 and [r["slug"] for r in data] == [r["slug"] for r in CATALOGO]


@pytest.mark.parametrize("slug", [r["slug"] for r in CATALOGO])
def test_diez_auditorias_devuelven_evidencias_del_entorno(client, tokens, portal, backup_adapter, slug):
    job = ejecutar(client, tokens, slug)
    assert job["estado"] == "Completada", job.get("error")
    assert job["resultado"]["comprobaciones"] and job["resultado"]["metodo"]
    assert job["responsable"] == "Arnold Lujan Aderiano" and job["entorno"] == "Local"
    assert job["duracion_ms"] >= 0 and job["iniciado_en"] and job["finalizado_en"]
    payload = json.dumps(job)
    assert "access_token" not in payload and "password_hash" not in payload and "solo-pruebas-sin-envios" not in payload
    if slug == "login":
        assert len(job["resultado"]["visual"]["matriz"]) == 5
        assert all(c["correcto"] for r in job["resultado"]["visual"]["matriz"] for c in r["comprobaciones"])
        assert job["resultado"]["visual"]["bloqueo"]["bloqueado_hasta"]
    if slug == "integridad":
        assert all(row["correcto"] for row in job["resultado"]["visual"]["pasos"])


def test_inicio_repetido_es_idempotente_y_no_duplica_ejecucion(client, tokens, portal):
    key = str(uuid4())
    first = ejecutar(client, tokens, "base-datos", key)
    second = ejecutar(client, tokens, "base-datos", key)
    assert first["id"] == second["id"]
    assert client.post("/api/auditorias/logs/ejecutar", headers=tokens["admin"],
                       json={"solicitud_id": key}).status_code == 409


def test_cuentas_de_auditoria_inactivas_y_seis_demo_sin_modificar(client, tokens, portal):
    with transaction() as cur:
        cur.execute("SELECT id,nombre,email,rol_id,activo,password_hash,token_version FROM usuarios "
                    "WHERE email IN ('admin@vastagoyco.pe','gerente@vastagoyco.pe','jefe.produccion@vastagoyco.pe',"
                    "'almacen@vastagoyco.pe','operario1@vastagoyco.pe','operario2@vastagoyco.pe') ORDER BY id")
        before = cur.fetchall()
    job = ejecutar(client, tokens, "login")
    with transaction() as cur:
        cur.execute("SELECT id,nombre,email,rol_id,activo,password_hash,token_version FROM usuarios "
                    "WHERE email IN ('admin@vastagoyco.pe','gerente@vastagoyco.pe','jefe.produccion@vastagoyco.pe',"
                    "'almacen@vastagoyco.pe','operario1@vastagoyco.pe','operario2@vastagoyco.pe') ORDER BY id")
        assert cur.fetchall() == before and len(before) == 6
        cur.execute("SELECT u.activo,u.nombre FROM usuarios u JOIN auditoria_cuentas_prueba p ON p.usuario_id=u.id WHERE p.ejecucion_id=%s", (job["id"],))
        rows = cur.fetchall()
        assert rows and all(not r["activo"] for r in rows)
        cur.execute("SELECT a.actor_nombre FROM auditoria a JOIN auditoria_cuentas_prueba p ON p.usuario_id=a.usuario_id "
                    "WHERE p.ejecucion_id=%s AND a.accion='LOGIN_FALLIDO'", (job["id"],))
        assert all(r["actor_nombre"] == rows[0]["nombre"] for r in cur.fetchall())


@pytest.mark.parametrize("method,path,data", [
    ("GET", "", None), ("POST", "/login/ejecutar", {"solicitud_id": str(uuid4())}),
    ("GET", "/ejecuciones/{id}", None), ("GET", "/ejecuciones/{id}/reporte", None),
    ("GET", "/ejecuciones/{id}/respaldo", None),
    ("GET", "/login/historial", None), ("GET", "/ejecuciones/{id}/reporte.pdf", None),
    ("GET", "/ejecuciones/{id}/evidencias/" + str(uuid4()), None),
    ("POST", "/ejecuciones/{id}/evidencias", None),
    ("POST", "/ejecuciones/{id}/verificar-recuperacion", None),
    ("POST", "/ejecuciones/{id}/confirmar", {"control": "iso-alcance", "observacion": "Descripción de ejemplo"}),
    ("POST", "/ejecuciones/{id}/muestras", {"tipo": "disponibilidad", "muestras": []}),
])
def test_todas_las_acciones_y_archivos_rechazan_otros_perfiles(client, tokens, portal, method, path, data):
    path = "/api/auditorias" + path.replace("{id}", str(uuid4()))
    assert client.open(path, method=method, json=data).status_code == 401
    assert client.open(path, method=method, json=data, headers=tokens["gerente"]).status_code == 403


def test_confirmacion_manual_no_puede_sustituir_control_tecnico(client, tokens, portal):
    job = ejecutar(client, tokens, "cumplimiento")
    url = f"/api/auditorias/ejecuciones/{job['id']}/confirmar"
    assert client.post(url, headers=tokens["admin"], json={"control": "iso-accesos", "observacion": "Texto de verificación manual"}).status_code == 409
    note = {"control": "iso-alcance", "observacion": "Alcance y responsables contrastados con el procedimiento del equipo."}
    assert client.post(url, headers=tokens["admin"], json=note).status_code == 400
    file = adjuntar_png(client, tokens, job)
    response = client.post(url, headers=tokens["admin"], json={**note, "archivo_id": file["id"]})
    assert response.status_code == 200
    data = response.get_json()
    assert data["confirmaciones"][-1]["responsable"] == "Arnold Lujan Aderiano"
    assert next(c for c in data["resultado"]["comprobaciones"] if c["id"] == "iso-alcance")["confirmacion"]
    with pytest.raises(errors.RaiseException):
        with transaction() as cur:
            cur.execute("DELETE FROM auditoria_confirmaciones WHERE ejecucion_id=%s", (job["id"],))


def png():
    stream = BytesIO()
    Image.new("RGB", (20, 20), "white").save(stream, format="PNG")
    return stream.getvalue()


def adjuntar_png(client, tokens, job, control="iso-alcance"):
    response = client.post(f"/api/auditorias/ejecuciones/{job['id']}/evidencias", headers=tokens["admin"],
                           data={"control": control, "archivo": (BytesIO(png()), "captura.png")})
    assert response.status_code == 201, response.get_json()
    return response.get_json()["archivos"][-1]


def test_adjuntos_cifrados_inmutables_descargables_y_sin_datos_crudos_en_json(client, tokens, portal):
    job = ejecutar(client, tokens, "cumplimiento")
    file = adjuntar_png(client, tokens, job)
    base = f"/api/auditorias/ejecuciones/{job['id']}"
    response = client.get(base + "/evidencias/" + file["id"], headers=tokens["admin"])
    assert response.status_code == 200 and response.data == png()
    assert "attachment" in response.headers["Content-Disposition"] and response.headers["X-Content-Type-Options"] == "nosniff"
    payload = client.get(base, headers=tokens["admin"]).get_json()
    assert "contenido_cifrado" not in json.dumps(payload)
    assert payload["archivos"][0]["sha256"] == hashlib.sha256(png()).hexdigest()
    with transaction() as cur:
        cur.execute("SELECT contenido_cifrado FROM auditoria_archivos WHERE id=%s", (file["id"],))
        encrypted = bytes(cur.fetchone()["contenido_cifrado"])
    assert encrypted != png() and b"PNG" not in encrypted
    with pytest.raises(errors.RaiseException):
        with transaction() as cur:
            cur.execute("DELETE FROM auditoria_archivos WHERE id=%s", (file["id"],))


@pytest.mark.parametrize("raw,name", [(b"<script>alert(1)</script>", "captura.png"), (b"%PDF-falso", "informe.pdf"), (b"x" * (2 * 1024 * 1024 + 1), "grande.jpg")])
def test_rechaza_archivos_invalidos_y_demasiado_grandes(client, tokens, portal, raw, name):
    job = ejecutar(client, tokens, "cumplimiento")
    response = client.post(f"/api/auditorias/ejecuciones/{job['id']}/evidencias", headers=tokens["admin"],
                           data={"control": "iso-alcance", "archivo": (BytesIO(raw), name)})
    assert response.status_code == 400


def test_adjuntos_no_acreditan_otro_control_ni_otra_ejecucion(client, tokens, portal):
    job = ejecutar(client, tokens, "cumplimiento")
    file = adjuntar_png(client, tokens, job)
    other = ejecutar(client, tokens, "cumplimiento")
    for run_id, control_id in [(job["id"], "iso-procedimientos"), (other["id"], "iso-alcance")]:
        response = client.post(f"/api/auditorias/ejecuciones/{run_id}/confirmar", headers=tokens["admin"],
                               json={"control": control_id, "observacion": "Revisión que no debe aceptarse", "archivo_id": file["id"]})
        assert response.status_code == 400
    assert client.get(f"/api/auditorias/ejecuciones/{other['id']}/evidencias/{file['id']}", headers=tokens["admin"]).status_code == 404


def test_historial_y_pdf_usan_la_ejecucion_guardada(client, tokens, portal):
    first = ejecutar(client, tokens, "base-datos")
    second = ejecutar(client, tokens, "base-datos")
    history = client.get("/api/auditorias/base-datos/historial", headers=tokens["admin"]).get_json()
    assert history[0]["id"] == second["id"] and first["id"] in {r["id"] for r in history}
    response = client.get(f"/api/auditorias/ejecuciones/{first['id']}/reporte.pdf", headers=tokens["admin"])
    assert response.status_code == 200 and response.mimetype == "application/pdf" and response.data.startswith(b"%PDF-")


def test_permisos_de_escritura_y_portal_exclusivo_no_crean_datos_de_negocio(client, tokens, portal):
    job = ejecutar(client, tokens, "login")
    matrix = job["resultado"]["visual"]["matriz"]
    assert len(matrix) == 5 and all(len(r["comprobaciones"]) == 10 for r in matrix)
    for row in matrix:
        portal_cell = next(c for c in row["comprobaciones"] if c["nombre"] == "Portal de auditoría")
        assert portal_cell["http"] == (200 if row["rol"] == "Administrador" else 403)
        assert all(c["http"] in (400, 403) for c in row["comprobaciones"] if c["metodo"] == "POST")


def test_rendimiento_mide_crud_real_y_deja_cuenta_inactiva(client, tokens, portal):
    job = ejecutar(client, tokens, "rendimiento")
    rows = job["resultado"]["visual"]["operaciones_crud"]
    assert len(rows) == 4 and all(r["correcto"] and r["duracion_ms"] >= 0 for r in rows)
    with transaction() as cur:
        cur.execute("SELECT u.activo FROM usuarios u JOIN auditoria_cuentas_prueba p ON p.usuario_id=u.id WHERE p.ejecucion_id=%s", (job["id"],))
        assert cur.fetchall() == [{"activo": False}]


def test_matriz_iso_referencia_resultados_ejecutados_y_no_aprueba_sin_evidencia(client, tokens, portal):
    source = ejecutar(client, tokens, "base-datos")
    job = ejecutar(client, tokens, "cumplimiento")
    rows = job["resultado"]["visual"]["matriz_iso"]
    assert len(rows) == 8
    database = next(r for r in rows if r["apartado"] == "base-datos")
    assert database["ejecucion_id"] == source["id"] and database["estado"] == "Cumple"
    backup = next(r for r in rows if r["apartado"] == "respaldo")
    assert backup["estado"] == "Pendiente"
    assert "últimas 24 horas" in " ".join(job["resultado"]["notas"])


def test_recuperacion_solo_se_acredita_con_evento_del_mismo_usuario_posterior(client, tokens, portal):
    from app.repositories.analitica import AuditoriaRepository
    job = ejecutar(client, tokens, "login")
    url = f"/api/auditorias/ejecuciones/{job['id']}/verificar-recuperacion"
    assert client.post(url, headers=tokens["admin"]).status_code == 409
    with transaction() as cur:
        cur.execute("SELECT id FROM usuarios WHERE email='gerente@vastagoyco.pe'")
        other_id = cur.fetchone()["id"]
        AuditoriaRepository(cur).registrar("PASSWORD_RECUPERADA", other_id, detalle={"medio": "correo verificado"})
    assert client.post(url, headers=tokens["admin"]).status_code == 409
    with transaction() as cur:
        AuditoriaRepository(cur).registrar("PASSWORD_RECUPERADA", job["usuario_id"], detalle={"medio": "correo verificado"})
    response = client.post(url, headers=tokens["admin"])
    assert response.status_code == 200
    report = response.get_json()["resultado"]
    assert next(c for c in report["comprobaciones"] if c["id"] == "recuperacion-finalizada")["estado"] == "Cumple"
    assert next(c for c in report["comprobaciones"] if c["id"] == "recuperacion-correo")["estado"] == "Pendiente"


def test_mediciones_navegador_se_correlacionan_con_peticion_autenticada(client, tokens, portal):
    job = ejecutar(client, tokens, "rendimiento")
    r = client.get("/api/inventario", headers=tokens["admin"])
    request_id = r.headers["X-Request-ID"]
    url = f"/api/auditorias/ejecuciones/{job['id']}/muestras"
    assert client.post(url, headers=tokens["admin"], json={"tipo": "rendimiento", "muestras": [{"id": str(uuid4()), "total_ms": 20}]}).status_code == 400
    response = client.post(url, headers=tokens["admin"], json={"tipo": "rendimiento", "muestras": [{"id": request_id, "total_ms": 25}]})
    assert response.status_code == 200
    sample = response.get_json()["resultado"]["visual"]["muestras_navegador"][0]
    assert sample["id"] == request_id and sample["ruta"] == "/api/inventario"
    assert sample["servidor_ms"] == float(r.headers["Server-Timing"].split("=")[1])
    with pytest.raises(errors.RaiseException):
        with transaction() as cur:
            cur.execute("DELETE FROM auditoria_observaciones WHERE ejecucion_id=%s", (job["id"],))


def test_sondeos_no_se_confunden_con_disponibilidad_historica(client, tokens, portal):
    job = ejecutar(client, tokens, "disponibilidad")
    url = f"/api/auditorias/ejecuciones/{job['id']}/muestras"
    assert client.post(url, headers=tokens["admin"], json={"tipo": "disponibilidad", "muestras": [
        {"http": 500, "correcta": True, "fecha": job["iniciado_en"], "total_ms": 12}]}).status_code == 400
    response = client.post(url, headers=tokens["admin"], json={"tipo": "disponibilidad", "muestras": [
        {"http": 200, "correcta": True, "fecha": job["iniciado_en"], "total_ms": 12},
        {"http": 0, "correcta": False, "fecha": job["iniciado_en"], "total_ms": 5000}]})
    assert response.status_code == 200
    data = response.get_json()
    assert data["resultado"]["estado"] == "Hallazgo"
    assert data["resultado"]["indicadores"][1]["valor"] == "50.0 %"
    assert "mensual" in " ".join(data["resultado"]["notas"])


def test_descarga_reporte_y_zip_sin_rutas_arbitrarias(client, tokens, portal, backup_adapter):
    job = ejecutar(client, tokens, "respaldo")
    base = f"/api/auditorias/ejecuciones/{job['id']}"
    response = client.get(base + "/reporte", headers=tokens["admin"])
    assert response.status_code == 200 and "attachment" in response.headers["Content-Disposition"]
    assert response.get_json()["id"] == job["id"]
    response = client.get(base + "/respaldo", headers=tokens["admin"])
    assert response.status_code == 200
    with ZipFile(BytesIO(response.data)) as archive:
        assert len(archive.namelist()) == 2
        assert all("/" not in name and "\\" not in name for name in archive.namelist())
    assert client.post("/api/auditorias/base-datos/ejecutar", headers=tokens["admin"], json={"solicitud_id": "../archivo"}).status_code == 400


def test_fallo_limpia_la_cuenta_temporal_y_no_filtra_detalle_interno(client, tokens, portal, monkeypatch):
    from app.services import auditoria_checks, auditoria_pruebas

    def broken(run_id, actor):
        with auditoria_pruebas.cuenta_prueba(run_id, actor):
            raise RuntimeError("detalle privado que no debe aparecer en el reporte")
    monkeypatch.setattr(auditoria_checks, "probar_login", broken)
    job = ejecutar(client, tokens, "login")
    assert job["estado"] == "Fallida" and "detalle privado" not in job["error"]
    with transaction() as cur:
        cur.execute("SELECT count(*) AS n FROM usuarios u JOIN auditoria_cuentas_prueba p ON p.usuario_id=u.id WHERE p.ejecucion_id=%s AND u.activo", (job["id"],))
        assert cur.fetchone()["n"] == 0


def test_evidencias_manual_y_navegador_no_admiten_vaciado(client):
    for table in ("auditoria_confirmaciones", "auditoria_observaciones", "auditoria_archivos", "auditoria_vinculos"):
        with pytest.raises(errors.RaiseException):
            with transaction() as cur:
                # Nombres fijos de tablas del propio esquema, sin entrada de usuarios.
                from psycopg2 import sql
                cur.execute(sql.SQL("TRUNCATE {} CASCADE").format(sql.Identifier(table)))
