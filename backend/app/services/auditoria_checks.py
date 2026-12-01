"""Comprobaciones y evidencia real para las diez páginas del portal."""
import base64
from datetime import datetime, timezone
from time import perf_counter

import requests
from flask import current_app
from app import auditar
from app.db import transaction
from app.services.auditoria_catalogo import control, resultado
from app.services.auditoria_pruebas import peticion, probar_crud, probar_login
from app.services.auditoria_service import url_publica


def _consulta(check):
    with transaction() as cur:
        cur.execute("SET LOCAL statement_timeout='5s'")
        return check(cur)


def seguridad(actor):
    cfg = current_app.config
    _, _, headers = peticion("GET", "/health")
    denied, _, _ = peticion("GET", "/auth/usuarios")
    altered, _, _ = peticion("GET", "/auth/usuarios", "token-alterado")
    try:
        aes_valid = len(base64.b64decode(cfg["FIELD_ENCRYPTION_KEY"], validate=True)) == 32
    except (ValueError, TypeError):
        aes_valid = False
    checks = [
        control("api-sin-sesion", "La API rechaza consultas sin sesión", denied == 401, f"HTTP {denied}."),
        control("token-invalido", "La API rechaza un token alterado", altered == 401, f"HTTP {altered}."),
        control("cabeceras", "Cabeceras de protección presentes",
                headers.get("X-Frame-Options") == "DENY" and headers.get("X-Content-Type-Options") == "nosniff"
                and "frame-ancestors 'none'" in headers.get("Content-Security-Policy", ""),
                "Se revisaron las cabeceras devueltas por el servicio."),
        control("aes", "Clave de cifrado AES-256 válida", aes_valid, "Solo se verifica su formato y longitud; su valor no se incluye."),
        control("jwt", "Firma de sesiones configurada",
                len(cfg["JWT_SECRET"].encode()) >= 32 and "dev-only" not in cfg["JWT_SECRET"],
                "Comprobación de configuración sin revelar la clave."),
        control("cookie", "Cookie de sesión reservada a HTTPS", True if cfg["COOKIE_SECURE"] else None,
                "Activada en producción." if cfg["COOKIE_SECURE"] else "Entorno local HTTP. Verificar nuevamente al desplegar."),
    ]
    public = url_publica()
    tls, http, message = None, None, "No hay una URL HTTPS pública configurada en este entorno."
    if public and public.startswith("https://"):
        try:
            response = requests.get(public + "/api/health", timeout=(3, 5), allow_redirects=False)
            http = response.status_code
            tls = True
            message = f"Conexión HTTPS con validación de certificado y nombre del servidor; HTTP {http}."
        except requests.exceptions.SSLError:
            tls, message = False, "El certificado HTTPS no superó la validación."
        except requests.RequestException:
            message = "No se pudo completar la conexión pública. Repetir la comprobación."
    checks.append(control("https", "Certificado de la dirección pública", tls, message))
    with transaction() as cur:
        cur.execute("SELECT rolsuper,rolcreaterole,rolreplication FROM pg_roles WHERE rolname=current_user")
        privileges = cur.fetchone()
    checks.append(control("rol-bd", "Conexión de base de datos sin privilegios de superusuario o gestión de roles",
                          not any(privileges.values()), "Revisión de privilegios de la cuenta utilizada por esta aplicación."))
    return resultado(checks, {"cabeceras": {k: headers.get(k) for k in (
        "X-Frame-Options", "X-Content-Type-Options", "Content-Security-Policy", "Strict-Transport-Security",
        "Referrer-Policy", "Permissions-Policy")}, "https": {"url": public, "http": http}},
        notas=["Se revisa un conjunto definido de controles; este resultado no equivale a un escaneo exhaustivo de vulnerabilidades."])


def base_datos(actor):
    source = _consulta(auditar.base_datos)["evidencia"]
    rules = [
        ("duplicados", "Correos duplicados", source["correos_duplicados"]),
        ("obligatorios", "Usuarios con datos obligatorios inválidos", source["usuarios_invalidos"]),
        ("cantidades", "Cantidades o costes inválidos", source["cantidades_invalidas"]),
        ("restricciones", "Restricciones pendientes de validar", source["restricciones_sin_validar"]),
    ]
    with transaction() as cur:
        cur.execute("SELECT count(*) AS n FROM usuarios u LEFT JOIN roles r ON r.id=u.rol_id WHERE r.id IS NULL")
        orphans = cur.fetchone()["n"]
        cur.execute("SELECT count(*) AS n FROM lotes_insumo l LEFT JOIN insumos i ON i.id=l.insumo_id WHERE i.id IS NULL")
        orphans += cur.fetchone()["n"]
    rules.append(("relaciones", "Referencias inexistentes en usuarios y lotes de insumos", orphans))
    return resultado([control(id_, label, count == 0, f"{count} registros o restricciones afectados.") for id_, label, count in rules],
                     {"reglas": [{"nombre": label, "cantidad": count} for _, label, count in rules],
                      "restricciones": source["restricciones"]},
                     [{"etiqueta": "Duplicados", "valor": source["correos_duplicados"]},
                      {"etiqueta": "Datos obligatorios inválidos", "valor": source["usuarios_invalidos"]},
                      {"etiqueta": "Referencias inexistentes", "valor": orphans}],
                     ["Se revisan las reglas enumeradas. Los campos opcionales pueden estar vacíos legítimamente.",
                      "La revisión informa los hallazgos; no elimina ni corrige datos automáticamente."])


def logs(actor):
    with transaction() as cur:
        cur.execute("SELECT a.id,a.fecha,a.usuario_id,a.actor_nombre,a.email,a.accion,a.entidad,a.ip,a.exito, "
                    "p.usuario_id IS NOT NULL AS prueba_auditoria FROM auditoria a "
                    "LEFT JOIN auditoria_cuentas_prueba p ON p.usuario_id=a.usuario_id "
                    "WHERE a.fecha>=now()-interval '7 days' ORDER BY a.id DESC LIMIT 100")
        events = cur.fetchall()
        cur.execute("SELECT ip,count(*) AS fallos,count(*) FILTER (WHERE usuario_id IN "
                    "(SELECT usuario_id FROM auditoria_cuentas_prueba)) AS de_prueba "
                    "FROM auditoria WHERE NOT exito AND ip IS NOT NULL AND fecha>=now()-interval '15 minutes' "
                    "GROUP BY ip HAVING count(*)>=5 ORDER BY count(*) DESC")
        alerts = cur.fetchall()
        cur.execute("SELECT count(*) AS n FROM pg_trigger WHERE tgrelid='auditoria'::regclass AND NOT tgisinternal AND tgenabled<>'D'")
        protected = cur.fetchone()["n"]
    checks = [
        control("eventos", "Actividad disponible para revisión", bool(events), f"{len(events)} eventos mostrados de los últimos siete días."),
        control("inmutabilidad", "Bitácora protegida contra modificación y vaciado", protected >= 2, f"{protected} defensas activas en la tabla."),
        control("deteccion", "Búsqueda de concentraciones de fallos ejecutada", True, f"{len(alerts)} agrupaciones con cinco o más fallos en quince minutos."),
    ]
    if alerts:
        checks.append(control("actividad-revisada", "Actividad señalada revisada por el administrador", None,
                              "Identifica si corresponde a pruebas autorizadas u otra actividad y registra la evidencia.", True))
    return resultado(checks, {"eventos": events, "alertas": alerts},
                     [{"etiqueta": "Eventos mostrados", "valor": len(events)},
                      {"etiqueta": "Agrupaciones para revisar", "valor": len(alerts)},
                      {"etiqueta": "Ventana de alertas", "valor": "15 minutos"}],
                     ["Las pruebas automáticas también generan actividad y permanecen identificadas en el historial.",
                      "Una agrupación de fallos requiere revisión y no confirma por sí misma una intrusión."])


def cambios(actor):
    with transaction() as cur:
        cur.execute("SELECT id,fecha,usuario_id,actor_nombre,entidad,detalle->'clave' AS clave,detalle->'cambios' AS cambios,ip "
                    "FROM auditoria WHERE accion IN ('DATOS_UPDATE','DATOS_INSERT','DATOS_DELETE') "
                    "AND detalle->'cambios'<>'{}'::jsonb ORDER BY id DESC LIMIT 30")
        rows = cur.fetchall()
        cur.execute("SELECT id,commit_git,responsable,revision,registrado_en,configuracion FROM sistema_despliegues ORDER BY id DESC LIMIT 5")
        revisions = cur.fetchall()
        cur.execute("SELECT count(*) AS n FROM pg_trigger WHERE tgname='trg_cambios_datos' AND tgenabled<>'D'")
        covered = cur.fetchone()["n"]
    named = sum(bool(r["actor_nombre"]) for r in rows)
    last = revisions[0] if revisions else None
    return resultado([
        control("trazabilidad", "Registro de cambios activo en las tablas de negocio", covered >= 15, f"{covered} tablas con seguimiento."),
        control("antes-despues", "Valores anteriores y nuevos disponibles", True if rows else None, f"{len(rows)} cambios mostrados."),
        control("identidad", "Responsable identificado en cambios de aplicación", True if named else None,
                f"{named} cambios mostrados con nombre registrado; los cambios directos de base de datos se distinguen."),
        control("version", "Revisión del programa registrada", True if last else None,
                "Revisión y configuración operativa consultables." if last else "Registrar la revisión durante el despliegue."),
        control("responsable-despliegue", "Responsabilidad del despliegue contrastada", None,
                "Contrasta el commit y el responsable declarado con la evidencia de GitHub y Render.", True),
    ], {"cambios": rows, "despliegues": revisions},
        [{"etiqueta": "Cambios mostrados", "valor": len(rows)}, {"etiqueta": "Con nombre registrado", "valor": named},
         {"etiqueta": "Tablas con seguimiento", "valor": covered}],
        ["Los nombres y valores anteriores están disponibles desde que se implementó su registro; no se reconstruye evidencia histórica.",
         "El responsable configurado del despliegue es una declaración que debe contrastarse con su evidencia."])


def integridad(run_id, actor):
    steps = probar_crud(run_id, actor)
    source = _consulta(auditar.integridad)["evidencia"]
    checks = [control("crud-" + str(i), step["paso"], step["correcto"], step["detalle"]) for i, step in enumerate(steps)]
    checks.extend([
        control("stock-lotes", "Stock de insumos coherente con sus lotes", source["diferencias_stock_lotes"] == 0,
                f"{source['diferencias_stock_lotes']} diferencias."),
        control("consumos", "Consumos y movimientos coherentes",
                source["movimientos_lote_incorrecto"] == 0 and source["consumos_inconsistentes"] == 0,
                f"{source['consumos_inconsistentes']} consumos inconsistentes; {source['movimientos_lote_incorrecto']} movimientos con lote incorrecto."),
        control("movimientos", "Movimientos contabilizados protegidos", source["triggers_proteccion"] == 6,
                f"{source['triggers_proteccion']} defensas verificadas."),
    ])
    return resultado(checks, {"pasos": steps, "integridad": source},
                     [{"etiqueta": "Pasos CRUD correctos", "valor": f"{sum(s['correcto'] for s in steps)} / {len(steps)}"},
                      {"etiqueta": "Diferencias de stock", "valor": source["diferencias_stock_lotes"]}],
                     ["La baja de usuarios es lógica: se desactiva la cuenta y se conserva su historial.",
                      "Se utilizó una cuenta exclusiva para esta ejecución y quedó inactiva."],
                     "Operaciones en las rutas internas de la API del servicio y consultas de consistencia en su base de datos.")


def cumplimiento(run_id, actor):
    # Una cuenta o un registro existente no demuestra que un control funcione.
    # Cada práctica queda vinculada a comprobaciones ejecutadas en esta revisión.
    with transaction() as cur:
        cur.execute("SELECT revision,entorno FROM auditoria_ejecuciones WHERE id=%s", (run_id,))
        this_run = cur.fetchone()
        cur.execute("SELECT DISTINCT ON (categoria) id,categoria,iniciado_en FROM auditoria_ejecuciones "
                    "WHERE estado='Completada' AND categoria<>'cumplimiento' AND revision IS NOT DISTINCT FROM %s "
                    "AND entorno=%s AND iniciado_en>=now()-interval '24 hours' ORDER BY categoria,iniciado_en DESC",
                    (this_run["revision"], this_run["entorno"]))
        sources = {r["categoria"]: r for r in cur.fetchall()}
    mappings = [
        ("iso-accesos", "A.5.15 y A.5.18", "Control y revisión de accesos", "login", ["permisos-api"]),
        ("iso-autenticacion", "A.8.5", "Autenticación segura", "login", ["password-politica", "hashes", "bloqueo", "recuperacion-finalizada"]),
        ("iso-cifrado", "A.8.24", "Uso de criptografía en campos y transporte", "seguridad", ["aes", "https"]),
        ("iso-validacion", "A.8.26", "Validación de datos de entrada y referencias", "base-datos", ["duplicados", "obligatorios", "cantidades", "restricciones", "relaciones"]),
        ("iso-logs", "A.8.15 y A.8.16", "Registro y revisión de actividad", "logs", ["eventos", "inmutabilidad", "deteccion"]),
        ("iso-cambios", "A.8.32", "Gestión de cambios", "cambios", ["trazabilidad", "antes-despues", "identidad", "version", "responsable-despliegue"]),
        ("iso-respaldo", "A.8.13", "Respaldo y recuperación", "respaldo", ["archivo", "restauracion", "copia-conservada"]),
        ("iso-capacidad", "A.8.6", "Medición para la gestión de capacidad", "rendimiento", ["consulta-db", "medicion-navegador", "medicion-crud"]),
    ]
    from app.services.auditoria_service import obtener
    checks, rows = [], []
    for id_, reference, practice, category, required in mappings:
        source, ok = sources.get(category), None
        evidence, summary = None, "Pendiente: ejecuta este apartado para la misma revisión de código y repite la evaluación ISO."
        if source:
            evidence = obtener(source["id"])
            selected = [c for c in evidence["resultado"]["comprobaciones"] if c["id"] in required]
            ok = False if any(c["estado"] == "Hallazgo" for c in selected) else True if len(selected) == len(required) and all(c["estado"] == "Cumple" for c in selected) else None
            summary = f"{sum(c['estado']=='Cumple' for c in selected)} de {len(required)} comprobaciones conformes. Evidencia: ejecución {source['id']}."
        item = control(id_, practice, ok, summary)
        checks.append(item)
        rows.append({"control": reference, "practica": practice, "evidencia": summary, "estado": item["estado"],
                     "ejecucion_id": str(source["id"]) if source else None, "apartado": category,
                     "fecha": source["iniciado_en"] if source else None})
    checks.extend([
        control("iso-alcance", "Alcance, riesgos y responsables definidos", None,
                "Referencia el procedimiento o evidencia del equipo para el alcance de esta evaluación académica.", True),
        control("iso-procedimientos", "Procedimientos y evidencias revisados", None,
                "Contrasta las prácticas seleccionadas con sus evidencias y documenta las limitaciones.", True),
    ])
    return resultado(checks, {"matriz_iso": rows},
                     [{"etiqueta": "Prácticas técnicas revisadas", "valor": len(rows)},
                      {"etiqueta": "Revisiones manuales", "valor": 2}],
                     ["Correspondencia orientativa de prácticas con ISO/IEC 27001:2022, limitada al alcance indicado por el equipo.",
         "Cada fila utiliza la última ejecución completada de las últimas 24 horas, en el mismo entorno y revisión de código. Repite esta evaluación después de ejecutar las otras auditorías o completar su evidencia.",
                      "Las comprobaciones técnicas y las declaraciones manuales no constituyen una certificación ISO."])


def rendimiento(run_id, actor):
    writes = probar_crud(run_id, actor, comprobar_login=False)
    with transaction() as cur:
        cur.execute("EXPLAIN (ANALYZE,FORMAT JSON) SELECT id,stock_actual,stock_minimo FROM insumos ORDER BY id LIMIT 1000")
        plan = cur.fetchone()["QUERY PLAN"][0]
        cur.execute("SELECT ruta,metodo,count(*) AS muestras,round(avg(duracion_ms),3) AS promedio_ms,max(duracion_ms) AS maximo_ms "
                    "FROM mediciones_operaciones WHERE creado_en>=now()-interval '24 hours' AND ruta NOT LIKE '/api/auditorias%' "
                    "GROUP BY ruta,metodo ORDER BY avg(duracion_ms) DESC LIMIT 6")
        slow = cur.fetchall()
    return resultado([
        control("consulta-db", "Consulta de inventario medida", True,
                f"{plan['Plan']['Actual Rows']} filas; ejecución {plan['Execution Time']:.3f} ms."),
        control("medicion-navegador", "Peticiones medidas desde este navegador", None,
                "Se completará con peticiones reales desde la página y se correlacionará su identificador con el servidor."),
        control("medicion-crud", "Operaciones de lectura y escritura medidas en el servicio", all(s["correcto"] for s in writes),
                "Crear, consultar, editar y dar de baja una cuenta temporal; tiempos internos de la API, sin incluir la red del navegador."),
    ], {"consulta": {"filas": plan["Plan"]["Actual Rows"], "ejecucion_ms": plan["Execution Time"],
                    "planificacion_ms": plan["Planning Time"]}, "rutas_lentas": slow, "muestras_navegador": [], "operaciones_crud": writes},
        [{"etiqueta": "Consulta de inventario", "valor": f"{plan['Execution Time']:.3f} ms"},
         {"etiqueta": "Rutas con mediciones recientes", "valor": len(slow)}],
        ["El tiempo del servidor y el total hasta el navegador son mediciones diferentes.",
         "Esta medición no es una prueba de carga. Se muestran valores observados sin inventar un umbral de aprobación."])


def disponibilidad(actor):
    start = perf_counter()
    healthy, message = False, "No se pudo comprobar la conexión de base de datos."
    try:
        with transaction() as cur:
            cur.execute("SET LOCAL statement_timeout='2s'")
            cur.execute("SELECT to_regclass('public.usuarios') IS NOT NULL AS disponible")
            healthy = cur.fetchone()["disponible"]
        message = "Conexión y tabla necesaria disponibles." if healthy else "Falta la tabla necesaria del sistema."
    except Exception:
        current_app.logger.warning("No se pudo verificar la base de datos en la auditoría de disponibilidad")
    return resultado([
        control("base-disponible", "Base de datos disponible", healthy, message),
        control("sondeos-externos", "Sondeos del servicio desde el navegador", None,
                "Se efectuarán cinco comprobaciones de /api/health desde esta página."),
    ], {"base_datos_ms": round((perf_counter()-start)*1000, 3), "muestras_navegador": []},
        notas=["El muestreo corresponde a esta ejecución; no demuestra disponibilidad mensual.",
               "Para detectar caídas mientras el servicio está apagado se necesita un monitor externo que continúe funcionando."])


def ejecutar(slug, run_id, actor):
    if slug == "login":
        return probar_login(run_id, actor)
    if slug == "integridad":
        return integridad(run_id, actor)
    if slug == "respaldo":
        from app.services.auditoria_backup import ejecutar_respaldo
        return ejecutar_respaldo(run_id, actor)
    if slug == "rendimiento":
        return rendimiento(run_id, actor)
    if slug == "cumplimiento":
        return cumplimiento(run_id, actor)
    return {"seguridad": seguridad, "base-datos": base_datos, "logs": logs, "cambios": cambios,
            "disponibilidad": disponibilidad}[slug](actor)
