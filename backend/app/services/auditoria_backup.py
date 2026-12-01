"""Respaldo real y comparación contra el mismo snapshot exportado a pg_dump."""
import hashlib
import json
from pathlib import Path
import tempfile
from time import perf_counter

import psycopg2
from psycopg2 import sql
from flask import current_app
from app import respaldo
from app.services.auditoria_catalogo import control, resultado


def huellas(cur):
    cur.execute("SET LOCAL TIME ZONE 'UTC'")
    cur.execute("SET LOCAL statement_timeout='15s'")
    cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name")
    tables = [row[0] for row in cur.fetchall()]
    rows = {}
    for table in tables:
        cur.execute(sql.SQL('SELECT to_jsonb(t)::text FROM {} t ORDER BY to_jsonb(t)::text COLLATE "C"').format(sql.Identifier(table)))
        digest, count = hashlib.sha256(), 0
        while True:
            batch = cur.fetchmany(500)
            if not batch:
                break
            for row in batch:
                digest.update(row[0].encode("utf-8") + b"\n")
                count += 1
        rows[table] = {"filas": count, "huella": digest.hexdigest()}
    return rows


def verificar_restauracion(file, target, tables):
    """Restaura y lee datos reales dentro de una transacción que siempre se revierte.

    El destino debe ser distinto y estar vacío. No usa DROP, --clean ni modifica
    el origen. Así la misma base de verificación sirve para la siguiente prueba.
    """
    respaldo.validar_destino(target)
    raw, manifest = respaldo.descifrar_archivo(file)
    with tempfile.TemporaryDirectory(prefix="vastago-verificar-") as temporary:
        root = Path(temporary)
        dump, restored, script = root / "base.dump", root / "restauracion.sql", root / "verificar.sql"
        dump.write_bytes(raw)
        respaldo.run_client("pg_restore", ["--no-owner", "--no-acl", "--file", str(restored), str(dump)], target)
        with psycopg2.connect(target) as connection:
            selects = []
            for table in tables:
                query = sql.SQL("SELECT {name} AS tabla, count(*) AS filas, "
                    "encode(sha256(convert_to(coalesce(string_agg(to_jsonb(t)::text || chr(10), '' "
                    "ORDER BY to_jsonb(t)::text COLLATE \"C\"), ''), 'UTF8')), 'hex') AS huella FROM public.{table} t"
                ).format(name=sql.Literal(table), table=sql.Identifier(table))
                selects.append(query)
            fingerprints = sql.SQL("SELECT 'VASTAGO_VERIFICACION:' || jsonb_agg(r)::text FROM ({}) r").format(
                sql.SQL(" UNION ALL ").join(selects)).as_string(connection) + ";"
        # psql maneja COPY y las órdenes de protección del archivo de pg_restore.
        script.write_bytes(b"BEGIN;\nSET LOCAL TIME ZONE 'UTC';\nSET LOCAL statement_timeout='60s';\n" +
                           restored.read_bytes() + b"\n" + fingerprints.encode("utf-8") + b"\nROLLBACK;\n")
        output = respaldo.run_client("psql", ["--no-psqlrc", "--set=ON_ERROR_STOP=1", "--quiet",
                                              "--tuples-only", "--no-align", "--file", str(script)], target)
        lines = [line for line in output.decode("utf-8").splitlines() if line.startswith("VASTAGO_VERIFICACION:")]
        if len(lines) != 1:
            raise ValueError("No se obtuvo la comparación de la restauración.")
        try:
            rows = json.loads(lines[0].split(":", 1)[1])
        except json.JSONDecodeError as exc:
            raise RuntimeError("El cliente no devolvió una comparación JSON válida") from exc
    # Verificar también el resultado de ROLLBACK antes de informar conformidad.
    respaldo.validar_destino(target)
    return {row["tabla"]: {"filas": row["filas"], "huella": row["huella"]} for row in rows}, manifest


def archivos(nombre):
    root = Path(current_app.config["AUDIT_BACKUP_DIR"]).resolve()
    file = (root / nombre).resolve()
    if file.parent != root or not file.name.endswith(".dump.aes"):
        raise ValueError("Ruta de respaldo inválida")
    return file, file.with_suffix(".json")


def ejecutar_respaldo(run_id, actor):
    checks, comparisons, notes = [], [], [
        "La copia se cifra con la clave del servicio. Conserva esa clave de forma separada para poder recuperar el archivo.",
        "Descarga la copia: el almacenamiento temporal de un servicio Render gratuito no garantiza su conservación.",
        "La restauración se realiza en una transacción del destino independiente y vacío; se compara el contenido y se revierte al terminar. No borra ni reemplaza datos."
    ]
    start = perf_counter()
    with psycopg2.connect(current_app.config["DATABASE_URL"], connect_timeout=5) as source:
        source.set_session(isolation_level="REPEATABLE READ", readonly=True)
        with source.cursor() as cur:
            cur.execute("SELECT pg_export_snapshot()")
            snapshot = cur.fetchone()[0]
            before = huellas(cur)
            manifest = respaldo.crear(current_app.config["AUDIT_BACKUP_DIR"], snapshot=snapshot)
    file, meta = archivos(manifest["archivo"])
    manifest["responsable"] = actor["nombre"]
    meta.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    from app.db import transaction
    with transaction() as cur:
        cur.execute("UPDATE sistema_respaldos SET responsable=%s WHERE id=%s", (actor["nombre"], manifest["id"]))
    valid = file.is_file() and hashlib.sha256(file.read_bytes()).hexdigest() == manifest["sha256"]
    checks.append(control("archivo", "Respaldo cifrado generado y archivo verificado", valid,
                          f"{manifest['bytes']} bytes; huella SHA-256 coincidente."))
    target = current_app.config.get("AUDIT_RESTORE_DATABASE_URL", "").strip()
    restore_ms = None
    if target:
        restore_start = perf_counter()
        try:
            after, _ = verificar_restauracion(file, target, list(before))
            comparisons = [{"tabla": name, "origen": before.get(name, {}).get("filas"),
                            "restaurado": after.get(name, {}).get("filas"),
                            "coincide": name in before and name in after and before[name] == after[name]}
                           for name in sorted(before.keys() | after.keys())]
            checks.append(control("restauracion", "Restauración y contenido comprobados",
                                  bool(comparisons) and all(r["coincide"] for r in comparisons),
                                  f"{sum(r['coincide'] for r in comparisons)} de {len(comparisons)} tablas coinciden en filas y contenido."))
            if comparisons and all(r["coincide"] for r in comparisons):
                with transaction() as cur:
                    cur.execute("UPDATE sistema_respaldos SET estado='Restaurado',restaurado_en=now() WHERE id=%s", (manifest["id"],))
        except ValueError as exc:
            checks.append(control("restauracion", "Restauración en destino independiente", None, str(exc)))
        except Exception:
            current_app.logger.exception("No se pudo verificar la restauración de la auditoría")
            checks.append(control("restauracion", "Restauración en destino independiente", None,
                                  "La restauración no pudo confirmarse. Revisa conexión, permisos, clave y versión del cliente PostgreSQL."))
        restore_ms = round((perf_counter()-restore_start)*1000, 3)
    else:
        checks.append(control("restauracion", "Restauración en destino independiente", None,
                              "Configura AUDIT_RESTORE_DATABASE_URL con una base distinta y vacía para verificar la restauración."))
    checks.append(control("copia-conservada", "Copia descargada y conservada fuera del servicio", None,
                          "Descarga el archivo ZIP, conserva la copia y registra dónde quedó guardada.", True))
    return resultado(checks, {"respaldo": {"id": manifest["id"], "archivo": manifest["archivo"], "bytes": manifest["bytes"],
                                         "sha256": manifest["sha256"], "formato": manifest["formato"]},
                             "comparacion": comparisons, "restauracion_ms": restore_ms,
                             "modo_restauracion": "Restauración real de prueba con ROLLBACK; destino conservado vacío" if comparisons else "Restauración pendiente de verificación en esta ejecución",
                             "duracion_ms": round((perf_counter()-start)*1000, 3)},
                     [{"etiqueta": "Tamaño del archivo cifrado", "valor": f"{manifest['bytes']/1024:.1f} KB"},
                      {"etiqueta": "Tablas verificadas", "valor": f"{sum(r['coincide'] for r in comparisons)} / {len(comparisons)}"}], notes,
                     "pg_dump cifrado AES-256-GCM. La comparación y el respaldo utilizan el mismo snapshot consistente.")
