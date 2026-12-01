"""Auditoría técnica por CLI. Uso: python -m app.auditar --url https://servicio.onrender.com"""
import argparse
import base64
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import statistics
import time
from urllib.parse import urlsplit, urlunsplit

import psycopg2
from psycopg2.extras import RealDictCursor
import requests

from app.config import Config


def one(cur, query, params=()):
    cur.execute(query, params)
    return dict(cur.fetchone())


def result(category, status, evidence, recommendation):
    return {"categoria": category, "estado": status, "evidencia": evidence, "recomendacion": recommendation}


def accesos(cur):
    cur.execute("SELECT password_hash FROM usuarios")
    hashes = [row["password_hash"] for row in cur.fetchall()]
    valid = [bool(re.fullmatch(r"\$2[aby]\$(1[2-6])\$[./A-Za-z0-9]{53}", value)) for value in hashes]
    counts = one(cur, "SELECT count(*) FILTER (WHERE u.activo AND r.nombre='Administrador') AS administradores, "
                 "count(*) FILTER (WHERE u.rol_id IS NULL OR r.id IS NULL) AS sin_rol "
                 "FROM usuarios u LEFT JOIN roles r ON r.id=u.rol_id")
    limiter = one(cur, "SELECT to_regclass('public.auth_limites') IS NOT NULL AS persistente")
    counts.update(usuarios=len(hashes), hashes_bcrypt_coste_minimo_12=sum(valid), limite_login_persistente=limiter["persistente"])
    counts["recuperacion"] = one(cur, "SELECT count(*) FILTER (WHERE activo AND correo_recuperacion IS NOT NULL "
        "AND recuperacion_verificada_en IS NOT NULL) AS cuentas_preparadas FROM usuarios")
    counts["recuperacion"]["correo_habilitado"] = bool(Config.RESEND_API_KEY) and Config.EMAIL_SCHEDULER_ENABLED
    approved = bool(hashes) and all(valid) and counts["administradores"] > 0 and counts["sin_rol"] == 0 and limiter["persistente"]
    ready = counts["recuperacion"]["correo_habilitado"] and counts["recuperacion"]["cuentas_preparadas"] > 0
    return result("accesos", "Hallazgo" if not approved else "Cumple" if ready else "Pendiente", counts,
                  "Comprobar permisos por rol y verificar el correo de recuperación de cada cuenta que se demostrará. El hash no revela la calidad de una contraseña existente.")


def seguridad(cur):
    try:
        encryption_valid = len(base64.b64decode(Config.FIELD_ENCRYPTION_KEY, validate=True)) == 32
    except (ValueError, TypeError):
        encryption_valid = False
    evidence = {
        "modo": Config.ENV,
        "cookie_secure_configurada": Config.COOKIE_SECURE,
        "jwt_secreto_longitud_valida": len(Config.JWT_SECRET.encode()) >= 32 and "dev-only" not in Config.JWT_SECRET,
        "aes256_clave_valida": encryption_valid,
        "limite_intentos_habilitado": Config.RATELIMIT_ENABLED,
    }
    rol_bd = one(cur, "SELECT rolsuper,rolcreaterole,rolreplication FROM pg_roles WHERE rolname=current_user")
    evidence["rol_bd_sin_superusuario"] = not any(rol_bd.values())
    approved = all(evidence[k] for k in evidence if k != "modo") and Config.ENV == "production"
    status = "Cumple" if approved else "Pendiente" if Config.ENV != "production" else "Hallazgo"
    return result("seguridad", status, evidence,
                  "Usar secretos privados, HTTPS y modo production en el servicio publicado. Revisar también dependencias y permisos de infraestructura.")


def base_datos(cur):
    evidence = one(cur, "SELECT "
        "(SELECT count(*) FROM (SELECT lower(email) FROM usuarios GROUP BY lower(email) HAVING count(*)>1) d) AS correos_duplicados, "
        "(SELECT count(*) FROM usuarios WHERE trim(nombre)='' OR email !~ '^[^@[:space:]]+@[^@[:space:]]+\\.[^@[:space:]]+$') AS usuarios_invalidos, "
        "(SELECT count(*) FROM insumos WHERE stock_actual<0 OR stock_minimo<0 OR costo_unitario<0 "
        "OR stock_actual='NaN'::numeric OR stock_minimo='NaN'::numeric OR costo_unitario='NaN'::numeric) AS cantidades_invalidas, "
        "(SELECT count(*) FROM pg_constraint WHERE connamespace='public'::regnamespace AND NOT convalidated) AS restricciones_sin_validar")
    evidence["restricciones"] = one(cur, "SELECT count(*) FILTER (WHERE contype='p') AS primarias, "
        "count(*) FILTER (WHERE contype='f') AS foraneas, count(*) FILTER (WHERE contype='c') AS checks "
        "FROM pg_constraint WHERE connamespace='public'::regnamespace")
    approved = all(evidence[k] == 0 for k in ("correos_duplicados", "usuarios_invalidos", "cantidades_invalidas", "restricciones_sin_validar"))
    return result("base_datos", "Cumple" if approved else "Hallazgo", evidence,
                  "Investigar cada registro inválido antes de corregirlo; conservar restricciones y claves en las migraciones.")


def logs(cur):
    evidence = one(cur, "SELECT count(*) AS eventos_7d, count(*) FILTER (WHERE accion='LOGIN_FALLIDO') AS accesos_fallidos, "
        "count(*) FILTER (WHERE accion='LOGIN_LIMITADO') AS limites_activados, "
        "count(*) FILTER (WHERE accion='ACCESO_DENEGADO') AS permisos_denegados, "
        "count(*) FILTER (WHERE accion='REFRESH_RECHAZADO') AS refresh_rechazados "
        "FROM auditoria WHERE fecha >= now()-interval '7 days'")
    evidence["concentraciones_sospechosas"] = one(cur, "SELECT count(*) AS total FROM (SELECT ip FROM auditoria "
        "WHERE fecha >= now()-interval '7 days' AND NOT exito AND ip IS NOT NULL GROUP BY ip HAVING count(*)>=5) s")["total"]
    status = "Pendiente" if evidence["eventos_7d"] == 0 else "Hallazgo" if evidence["concentraciones_sospechosas"] else "Cumple"
    return result("logs", status, evidence,
                  "Revisar agrupaciones de errores por IP y correlacionarlas con pruebas autorizadas. Los contadores señalan eventos, no confirman una intrusión.")


def cambios(cur):
    evidence = one(cur, "SELECT count(*) AS eventos, max(fecha) AS ultimo_cambio FROM auditoria WHERE accion LIKE %s", ("DATOS_%",))
    evidence["tablas_con_trigger"] = one(cur, "SELECT count(*) AS n FROM pg_trigger "
        "WHERE tgname='trg_cambios_datos' AND tgenabled<>'D'")["n"]
    evidence["ultimo_despliegue"] = one(cur, "SELECT revision,commit_git,responsable,registrado_en FROM sistema_despliegues "
        "ORDER BY registrado_en DESC LIMIT 1") if one(cur, "SELECT count(*) AS n FROM sistema_despliegues")["n"] else None
    identificado = bool(evidence["ultimo_despliegue"] and evidence["ultimo_despliegue"]["responsable"] not in ("", "no identificado"))
    evidence["responsable_despliegue_identificado"] = identificado
    evidence["cambios_con_valores_y_responsable"] = one(cur, "SELECT count(*) AS n FROM auditoria "
        "WHERE actor_nombre IS NOT NULL AND detalle->'cambios' <> '{}'::jsonb")['n']
    return result("cambios", "Cumple" if evidence["tablas_con_trigger"] >= 15 and identificado else "Pendiente",
                  evidence, "Conservar commits y revisiones del despliegue. Los cambios de secretos en Render requieren además evidencia del panel y un responsable.")


def integridad(cur):
    evidence = one(cur, "SELECT "
        "(SELECT count(*) FROM insumos i WHERE i.stock_actual <> coalesce((SELECT sum(l.cantidad_disponible) FROM lotes_insumo l WHERE l.insumo_id=i.id),0)) AS diferencias_stock_lotes, "
        "(SELECT count(*) FROM movimientos_inventario m JOIN lotes_insumo l ON l.id=m.lote_insumo_id WHERE m.insumo_id<>l.insumo_id) AS movimientos_lote_incorrecto, "
        "(SELECT count(*) FROM etapa_consumos c LEFT JOIN movimientos_inventario m ON m.id=c.movimiento_id "
        "WHERE m.id IS NULL OR m.tipo<>'SALIDA' OR m.lote_insumo_id<>c.lote_insumo_id OR m.cantidad<>c.cantidad) AS consumos_inconsistentes")
    evidence["triggers_proteccion"] = one(cur, "SELECT count(*) AS n FROM pg_trigger WHERE NOT tgisinternal AND tgenabled<>'D' "
        "AND tgname IN ('trg_movimiento_contabilizado','trg_movimiento_pt_contabilizado','trg_consumo_movimiento_coherente',"
        "'trg_auditoria_no_truncate','trg_movimiento_no_truncate','trg_movimiento_pt_no_truncate')")["n"]
    approved = all(evidence[k] == 0 for k in ("diferencias_stock_lotes", "movimientos_lote_incorrecto", "consumos_inconsistentes")) and evidence["triggers_proteccion"] == 6
    return result("integridad", "Cumple" if approved else "Hallazgo", evidence,
                  "Corregir diferencias con movimientos compensatorios. Los movimientos contabilizados se conservan; el CRUD de maestros requiere validación y trazabilidad.")


def cumplimiento(cur):
    return result("cumplimiento", "Pendiente", {
        "referencia": "ISO/IEC 27001:2022",
        "controles_tecnicos_revisados": ["acceso", "registro de actividad", "cambios", "respaldo"],
        "correspondencia_orientativa_anexo_A": {
            "A.5.15 y A.5.18": "Control de accesos y revisión de permisos",
            "A.8.13": "Respaldo y prueba de recuperación",
            "A.8.15 y A.8.16": "Logs y revisión de eventos",
            "A.8.32": "Trazabilidad de cambios",
        },
        "evidencia_organizacional_requerida": ["alcance del SGSI", "evaluación y tratamiento de riesgos", "políticas y responsables", "revisión y seguimiento"],
    }, "Adjuntar procedimientos y evidencias de la organización. Estas comprobaciones técnicas no certifican el cumplimiento integral de ISO 27001.")


def rendimiento(cur):
    cur.execute("EXPLAIN (ANALYZE, FORMAT JSON) SELECT id,stock_actual,stock_minimo FROM insumos ORDER BY id LIMIT 1000")
    plan = cur.fetchone()["QUERY PLAN"][0]
    evidence = {"consulta": "inventario hasta 1000 filas", "ejecucion_ms": plan["Execution Time"],
                "planificacion_ms": plan["Planning Time"], "filas": plan["Plan"]["Actual Rows"]}
    evidence["operaciones_web_24h"] = one(cur, "SELECT count(*) AS muestras, "
        "round(avg(duracion_ms),3) AS promedio_ms, "
        "percentile_cont(0.95) WITHIN GROUP(ORDER BY duracion_ms) AS p95_ms "
        "FROM mediciones_operaciones WHERE creado_en>=now()-interval '1 day'")
    cur.execute("SELECT ruta,metodo,count(*) AS muestras,round(avg(duracion_ms),3) AS promedio_ms, "
                "max(duracion_ms) AS maximo_ms FROM mediciones_operaciones WHERE creado_en>=now()-interval '1 day' "
                "GROUP BY ruta,metodo ORDER BY avg(duracion_ms) DESC LIMIT 5")
    evidence["operaciones_mas_lentas"] = [dict(row) for row in cur.fetchall()]
    return result("rendimiento", "Cumple" if evidence["ejecucion_ms"] < 500 else "Hallazgo", evidence,
                  "Umbral de referencia 500 ms para esta consulta. La interfaz muestra los tiempos de petición y del navegador. Revisar las rutas más lentas; las muestras no sustituyen una prueba de carga.")


def respaldos(cur):
    evidence = one(cur, "SELECT count(*) AS creados, count(*) FILTER (WHERE estado='Restaurado') AS restaurados, "
        "max(creado_en) AS ultimo_respaldo, max(restaurado_en) AS ultima_restauracion FROM sistema_respaldos")
    evidence["copia_externa_verificada"] = False
    return result("respaldos", "Pendiente", evidence,
                  "Ejecutar el respaldo y comprobar una restauración en una base separada. Conservar una copia externa y documentar retención, RPO y RTO.")


def disponibilidad(conn, url, muestras):
    if not url:
        return result("disponibilidad", "Pendiente", {"muestras_http": 0}, "Indicar --url para comprobar /api/health del servicio publicado.")
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("--url debe ser HTTP/HTTPS sin credenciales")
    service = urlunsplit((parsed.scheme, parsed.netloc, "/api/health", "", ""))
    observations = []
    for _ in range(muestras):
        start = time.perf_counter()
        code = None
        ok = False
        try:
            response = requests.get(service, timeout=5, allow_redirects=False)
            code = response.status_code
            ok = code == 200 and response.json() == {"status": "ok"}
        except (requests.RequestException, ValueError):
            pass
        duration = round((time.perf_counter()-start)*1000, 2)
        observations.append({"disponible": ok, "duracion_ms": duration, "http": code})
        with conn.cursor() as cur:
            cur.execute("INSERT INTO sistema_observaciones(servicio,disponible,duracion_ms,http) VALUES(%s,%s,%s,%s)",
                        (service, ok, duration, code))
        conn.commit()
    times = sorted(row["duracion_ms"] for row in observations)
    evidence = {"url": service, "muestras": observations, "p50_ms": statistics.median(times),
                "p95_ms": times[math.ceil(.95*len(times))-1], "periodo": "medición puntual"}
    return result("disponibilidad", "Cumple" if all(row["disponible"] for row in observations) else "Hallazgo", evidence,
                  "Estas muestras indican el estado actual. Programar sondeos externos para justificar disponibilidad mensual y detectar suspensión o caídas.")


def ejecutar(url=None, muestras=5):
    parsed = urlsplit(Config.DATABASE_URL)
    rows = []
    with psycopg2.connect(Config.DATABASE_URL, cursor_factory=RealDictCursor, connect_timeout=5) as conn:
        for check in (accesos, seguridad, base_datos, logs, cambios, integridad, cumplimiento, rendimiento, respaldos):
            try:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL statement_timeout = '5000ms'")
                    row = check(cur)
                conn.commit()
                rows.append(row)
            except psycopg2.Error:
                conn.rollback()
                rows.append(result(check.__name__, "Pendiente", {"error": "Consulta no disponible; comprobar migraciones y permisos"},
                                   "Aplicar las migraciones antes de auditar y revisar el log del servidor."))
        rows.append(disponibilidad(conn, url, muestras))
    return {"fecha": datetime.now(timezone.utc).isoformat(),
            "base": {"host": parsed.hostname, "nombre": parsed.path.lstrip("/")},
            "resultados": rows, "alcance": "Controles técnicos y medición puntual; revisar la evidencia de cada categoría."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--url", help="URL del servicio a comprobar, sin credenciales")
    parser.add_argument("--muestras", type=int, choices=range(1, 21), default=5)
    args = parser.parse_args()
    try:
        report = ejecutar(args.url, args.muestras)
    except (psycopg2.Error, ValueError):
        parser.exit(2, "No se pudo ejecutar la auditoría. Comprueba la URL, la conexión y las migraciones.\n")
    data = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(data, encoding="utf-8")
    print(data)


if __name__ == "__main__":
    main()
