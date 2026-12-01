"""Pruebas controladas sobre las rutas reales de la aplicación en este servidor.

No ejecuta pytest ni reconstruye la base de datos. Solo utiliza una cuenta nueva
por ejecución, marcada en la misma transacción de creación y dada de baja al terminar.
"""
from contextlib import contextmanager
import secrets
from time import perf_counter
from uuid import uuid4

from flask import current_app, g
from app.db import transaction
from app.repositories.usuarios import UsuarioRepository, SesionRepository
from app.security import PERMISOS, crear_access_token
from app.services.auditoria_catalogo import control, resultado
from app.services.auditoria_service import AuditoriaError

METODO = "Solicitudes WSGI internas a las mismas rutas de la API de este servicio, con datos de prueba en su base real."


def peticion(method, path, token=None, data=None, run_id=None):
    actor = getattr(g, "usuario", None)
    headers = {"X-Requested-With": "vastago-web"}
    if token:
        headers["Authorization"] = "Bearer " + token
    environment = {"REMOTE_ADDR": "127.0.0.1"}
    if run_id:
        environment["vastago.auditoria_ejecucion"] = run_id
    try:
        # Cada petición comienza sin identidad, igual que una petición externa.
        g.usuario = {}
        client = current_app.test_client(use_cookies=False)
        start = perf_counter()
        response = client.open("/api" + path, method=method, headers=headers,
                               json=data, environ_overrides=environment)
        timing = dict(response.headers)
        timing["X-Audit-Internal-Ms"] = round((perf_counter() - start) * 1000, 3)
        return response.status_code, response.get_json(silent=True), timing
    finally:
        g.usuario = actor


@contextmanager
def cuenta_prueba(run_id, actor):
    admin = UsuarioRepository().get_con_rol(actor["id"])
    token = crear_access_token(admin)
    email = "auditoria-" + uuid4().hex + "@auditoria.invalid"
    password = "Aud#9" + secrets.token_urlsafe(18)
    code, user, headers = peticion("POST", "/auth/usuarios", token,
                             {"nombre": "Cuenta de auditoría " + run_id[:8], "email": email,
                              "password": password, "rol": "Operario"}, run_id)
    if code != 201 or not isinstance(user, dict) or not user.get("id"):
        raise AuditoriaError("La creación de la cuenta de auditoría fue rechazada. Revisa las validaciones y vuelve a intentarlo.")
    try:
        yield {"id": user["id"], "email": email, "nombre": user["nombre"], "password": password,
               "admin_token": token, "http_creacion": code, "creacion_ms": headers["X-Audit-Internal-Ms"]}
    finally:
        with transaction() as cur:
            UsuarioRepository(cur).cambiar_estado(user["id"], False)
            SesionRepository(cur).revocar_todas(user["id"])


def probar_login(run_id, actor):
    cfg = current_app.config
    matrix, checks = [], []
    with cuenta_prueba(run_id, actor) as probe:
        # Valor deliberadamente inválido para comprobar el rechazo; no es una credencial de cuenta.
        weak, _, _ = peticion("POST", "/auth/usuarios", probe["admin_token"],
                              {"nombre": "Prueba de clave débil", "email": "debil-" + uuid4().hex + "@auditoria.invalid",
                               "password": "abc", "rol": "Operario"})  # nosec B105
        checks.append(control("password-politica", "Contraseñas débiles rechazadas por la API", weak == 400,
                              f"Respuesta HTTP {weak} ante una contraseña que no cumple la política."))
        endpoints = [
            ("Usuarios", "/auth/usuarios", "usuarios:gestionar", "GET"),
            ("Inventario", "/inventario", "inventario:ver", "GET"),
            ("Producción", "/produccion", "produccion:ver", "GET"),
            ("Producto terminado", "/producto-terminado", "pt:ver", "GET"),
            ("Analítica", "/forecast", "analitica:ver", "GET"),
            ("Bitácora", "/auth/auditoria", "auditoria:ver", "GET"),
            ("Portal de auditoría", "/auditorias", None, "GET"),
            ("Crear usuario", "/auth/usuarios", "usuarios:gestionar", "POST"),
            ("Crear orden", "/produccion", "produccion:escribir", "POST"),
            ("Movimiento de inventario", "/inventario/0/movimientos", "inventario:escribir", "POST"),
        ]
        for role in ("Administrador", "Jefe de Producción", "Almacenero", "Gerente", "Operario"):
            status, _, _ = peticion("PUT", f"/auth/usuarios/{probe['id']}", probe["admin_token"],
                                    {"nombre": probe["nombre"], "email": probe["email"], "rol": role, "telefono": ""})
            if status != 200:
                checks.append(control("rol-" + role, "Preparar el perfil " + role, False, f"HTTP {status}"))
                continue
            token = crear_access_token(UsuarioRepository().get_con_rol(probe["id"]))
            cells = []
            for label, path, permission, method in endpoints:
                # El acceso al portal se contrasta con la regla solicitada, de forma
                # independiente del mapa de permisos utilizado por la aplicación.
                expected = role == "Administrador" if permission is None else role in PERMISOS[permission]
                status, _, _ = peticion(method, path, token, {} if method == "POST" else None)
                cells.append({"nombre": label, "ruta": path, "esperado": "Permitido" if expected else "Denegado",
                              "metodo": method, "http": status,
                              "correcto": status == ((400 if method == "POST" else 200) if expected else 403)})
            matrix.append({"rol": role, "comprobaciones": cells})
        checks.append(control("permisos-api", "Los permisos configurados se aplican en la API",
                              len(matrix) == 5 and all(c["correcto"] for r in matrix for c in r["comprobaciones"]),
                              f"{sum(c['correcto'] for r in matrix for c in r['comprobaciones'])} respuestas coinciden con los permisos configurados."))
        valid, _, _ = peticion("POST", "/auth/login", data={"email": probe["email"], "password": probe["password"]})
        checks.append(control("login-valido", "Ingreso con credenciales válidas", valid == 200, f"Respuesta HTTP {valid}."))
        statuses = []
        for _ in range(min(cfg["MAX_LOGIN_ATTEMPTS"], 10)):
            # Contraseña incorrecta por diseño: solo se envía contra la cuenta temporal.
            status, _, _ = peticion("POST", "/auth/login", data={"email": probe["email"], "password": "Incorrecta#"})  # nosec B105
            statuses.append(status)
            if status == 429:
                break
        blocked, _, _ = peticion("POST", "/auth/login", data={"email": probe["email"], "password": probe["password"]})
        with transaction() as cur:
            cur.execute("SELECT intentos_fallidos,bloqueado_hasta FROM usuarios WHERE id=%s", (probe["id"],))
            lock = cur.fetchone()
            cur.execute("SELECT correo_recuperacion,recuperacion_verificada_en FROM usuarios WHERE id=%s", (actor["id"],))
            recovery = cur.fetchone()
            cur.execute("SELECT count(*) AS total,count(*) FILTER (WHERE password_hash ~ %s) AS protegidos FROM usuarios",
                        (r"^\$2[aby]\$(1[2-6])\$",))
            hashes = cur.fetchone()
        limited = 429 in statuses or blocked == 429
        checks.append(control("bloqueo", "Bloqueo temporal por intentos fallidos",
                              None if limited else blocked == 423 and lock["bloqueado_hasta"] is not None,
                              "El límite por IP se activó; espera un minuto y repite esta comprobación." if limited else
                              f"HTTP {blocked}; {lock['intentos_fallidos']} fallos; bloqueo hasta {lock['bloqueado_hasta']}."))
        checks.append(control("hashes", "Contraseñas almacenadas con bcrypt de coste mínimo 12",
                              hashes["total"] > 0 and hashes["total"] == hashes["protegidos"],
                              f"{hashes['protegidos']} de {hashes['total']} cuentas con formato y coste válidos; no permite deducir su fortaleza original."))
        ready = bool(cfg["RESEND_API_KEY"] and cfg["EMAIL_SCHEDULER_ENABLED"] and
                     recovery["correo_recuperacion"] and recovery["recuperacion_verificada_en"])
        checks.extend([
            control("recuperacion-config", "Recuperación por correo preparada para tu cuenta", True if ready else None,
                    "Correo verificado y servicio de envío habilitado." if ready else "Verifica tu correo de recuperación y configura Resend antes de la demostración."),
            control("recuperacion-correo", "Recepción del correo verificada por una persona", None,
                    "Recibe el código y adjunta una captura del correo, ocultando el código si todavía está vigente.", True),
            control("recuperacion-finalizada", "Restablecimiento de contraseña contrastado con el servidor", None,
                    "Completa la recuperación, vuelve a ingresar y pulsa «Comprobar recuperación completada» para vincular el evento registrado."),
        ])
    return resultado(checks, {"matriz": matrix, "bloqueo": lock, "correo_recuperacion": recovery["correo_recuperacion"],
                             "politica": {"minimo": 10, "maximo_bytes": 72, "intentos": cfg["MAX_LOGIN_ATTEMPTS"], "minutos": cfg["LOCKOUT_MINUTES"]}},
                     [{"etiqueta": "Perfiles comprobados", "valor": len(matrix)},
                      {"etiqueta": "Bloqueo configurado", "valor": f"{cfg['LOCKOUT_MINUTES']} minutos"}],
                     ["Solo se utilizó una cuenta temporal de auditoría, que queda inactiva. Las cuentas demo conservan sus datos.",
                      "La matriz contrasta los permisos configurados con las respuestas reales de las rutas; su adecuación al negocio requiere revisión.",
                      "Las escrituras de la matriz envían datos vacíos: HTTP 400 acredita acceso con rechazo de validación; HTTP 403 acredita denegación. No se crean órdenes ni movimientos.",
                      "Con onboarding@resend.dev, la recepción de la demostración debe realizarse en el correo de tu cuenta de Resend."], METODO)


def probar_crud(run_id, actor, comprobar_login=True):
    steps = []
    with cuenta_prueba(run_id, actor) as probe:
        steps.append({"paso": "Crear", "http": probe["http_creacion"], "duracion_ms": probe["creacion_ms"], "correcto": True, "detalle": f"Cuenta de prueba #{probe['id']} creada."})
        code, users, headers = peticion("GET", "/auth/usuarios", probe["admin_token"])
        row = next((u for u in users if u["id"] == probe["id"]), None) if isinstance(users, list) else None
        steps.append({"paso": "Consultar", "http": code, "correcto": code == 200 and row is not None and row["email"] == probe["email"],
                      "duracion_ms": headers["X-Audit-Internal-Ms"], "detalle": "Se verifica que la cuenta guardada pueda consultarse."})
        new_name = "Cuenta verificada por auditoría " + run_id[:8]
        code, _, headers = peticion("PUT", f"/auth/usuarios/{probe['id']}", probe["admin_token"],
                              {"nombre": new_name, "email": probe["email"], "rol": "Operario", "telefono": ""})
        after = UsuarioRepository().get_con_rol(probe["id"])
        steps.append({"paso": "Actualizar", "http": code, "correcto": code == 200 and after["nombre"] == new_name,
                      "duracion_ms": headers["X-Audit-Internal-Ms"], "detalle": "Nombre anterior: " + probe["nombre"] + ". Nombre nuevo: " + after["nombre"] + "."})
        code, _, headers = peticion("PATCH", f"/auth/usuarios/{probe['id']}", probe["admin_token"], {"activo": False})
        login_status = None
        if comprobar_login:
            login_status, _, _ = peticion("POST", "/auth/login", data={"email": probe["email"], "password": probe["password"]})
        after = UsuarioRepository().get_con_rol(probe["id"])
        steps.append({"paso": "Baja lógica", "http": code, "duracion_ms": headers["X-Audit-Internal-Ms"],
                      "correcto": code == 200 and not after["activo"] and (not comprobar_login or login_status == 401),
                      "detalle": "Cuenta inactiva y su historial conservado." + (f" Ingreso rechazado con HTTP {login_status}." if comprobar_login else "")})
    return steps
