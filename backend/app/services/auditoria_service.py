"""Ejecuciones persistentes, idempotentes y restringidas al administrador."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
import json
import os
from threading import Thread
from time import perf_counter
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import psycopg2
from flask import current_app, g
from app.db import transaction
from app.repositories.analitica import AuditoriaRepository
from app.repositories.usuarios import UsuarioRepository, SesionRepository
from app.services.auditoria_catalogo import POR_SLUG, estado


class AuditoriaError(Exception):
    def __init__(self, mensaje, status=400):
        super().__init__(mensaje)
        self.status = status


def identifier(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise AuditoriaError("Identificador de auditoría inválido") from exc


def normalizar(value):
    def encode(obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, Decimal):
            return float(obj)
        raise TypeError("Tipo de dato no permitido en el reporte")
    return json.loads(json.dumps(value, default=encode, ensure_ascii=False))


def url_publica():
    value = current_app.config.get("AUDIT_PUBLIC_URL", "").strip()
    parsed = urlsplit(value)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment):
        return None
    if current_app.config["ENV"] == "production" and parsed.scheme != "https":
        return None
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", "")).rstrip("/")


def _expirar(cur):
    cur.execute("UPDATE auditoria_ejecuciones SET estado='Fallida',finalizado_en=now(), "
                "error='La ejecución se interrumpió o superó el tiempo disponible; vuelve a ejecutarla.' "
                "WHERE estado='En curso' AND iniciado_en<now()-interval '5 minutes'")
    # Una interrupción no debe dejar activa una cuenta creada para la prueba.
    cur.execute("UPDATE usuarios u SET activo=false,token_version=token_version+1 FROM auditoria_cuentas_prueba p "
                "JOIN auditoria_ejecuciones e ON e.id=p.ejecucion_id "
                "WHERE u.id=p.usuario_id AND u.activo AND e.estado<>'En curso'")


def iniciar(slug, solicitud_id, actor, ip):
    if slug not in POR_SLUG:
        raise AuditoriaError("Apartado de auditoría no encontrado", 404)
    solicitud_id = identifier(solicitud_id)
    new_id = str(uuid4())
    with transaction() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(730202620)")
        _expirar(cur)
        cur.execute("SELECT id,categoria FROM auditoria_ejecuciones WHERE usuario_id=%s AND solicitud_id=%s",
                    (actor["id"], solicitud_id))
        prior = cur.fetchone()
        if prior:
            if prior["categoria"] != slug:
                raise AuditoriaError("La solicitud ya corresponde a otro apartado", 409)
            return str(prior["id"])
        cur.execute("SELECT id FROM auditoria_ejecuciones WHERE estado='En curso' LIMIT 1")
        if cur.fetchone():
            raise AuditoriaError("Hay una auditoría en curso. Espera a que termine antes de iniciar otra.", 409)
        cur.execute("SELECT commit_git,revision FROM sistema_despliegues ORDER BY id DESC LIMIT 1")
        revision = cur.fetchone() or {}
        cur.execute("INSERT INTO auditoria_ejecuciones(id,solicitud_id,categoria,usuario_id,responsable,entorno,url,version,revision) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (new_id, solicitud_id, slug, actor["id"], actor["nombre"],
                     "Render" if os.environ.get("RENDER", "").lower() == "true" else "Local",
                     url_publica(), os.environ.get("RENDER_GIT_COMMIT") or revision.get("commit_git"),
                     revision.get("revision")))
        AuditoriaRepository(cur).registrar("AUDITORIA_INICIADA", actor["id"], entidad="auditoria_ejecuciones",
                                          detalle={"id": new_id, "apartado": slug}, ip=ip)
    app = current_app._get_current_object()
    if app.testing and app.config.get("AUDIT_RUN_INLINE"):
        _ejecutar(app, new_id, slug, dict(actor), ip)
    else:
        Thread(target=_ejecutar, args=(app, new_id, slug, dict(actor), ip),
               name="auditoria-" + new_id[:8], daemon=True).start()
    return new_id


def _ejecutar(app, run_id, slug, actor, ip):
    with app.app_context():
        g.usuario, g.auditoria_ip = actor, ip
        start = perf_counter()
        try:
            user = UsuarioRepository().get_con_rol(actor["id"])
            if not user or not user["activo"] or user["rol"] != "Administrador":
                raise AuditoriaError("El administrador ya no tiene acceso para ejecutar esta revisión.", 403)
            from app.services.auditoria_checks import ejecutar
            report = normalizar(ejecutar(slug, run_id, actor))
            with transaction() as cur:
                cur.execute("UPDATE auditoria_ejecuciones SET estado='Completada',finalizado_en=now(),duracion_ms=%s, "
                            "resultado=%s::jsonb WHERE id=%s AND estado='En curso'",
                            (round((perf_counter()-start)*1000, 3), json.dumps(report, ensure_ascii=False), run_id))
                AuditoriaRepository(cur).registrar("AUDITORIA_COMPLETADA", actor["id"], entidad="auditoria_ejecuciones",
                                                  detalle={"id": run_id, "apartado": slug}, ip=ip)
        except Exception as exc:
            app.logger.exception("No se pudo completar la auditoría %s", run_id)
            message = str(exc) if isinstance(exc, AuditoriaError) else "No se pudo completar la revisión. Comprueba la conexión y la configuración del servicio."
            with transaction() as cur:
                cur.execute("UPDATE auditoria_ejecuciones SET estado='Fallida',finalizado_en=now(),duracion_ms=%s,error=%s "
                            "WHERE id=%s AND estado='En curso'", (round((perf_counter()-start)*1000, 3), message[:250], run_id))
                AuditoriaRepository(cur).registrar("AUDITORIA_FALLIDA", actor["id"], entidad="auditoria_ejecuciones",
                                                  detalle={"id": run_id, "apartado": slug}, ip=ip, exito=False)
        finally:
            with transaction() as cur:
                cur.execute("SELECT usuario_id FROM auditoria_cuentas_prueba WHERE ejecucion_id=%s", (run_id,))
                for row in cur.fetchall():
                    UsuarioRepository(cur).cambiar_estado(row["usuario_id"], False)
                    SesionRepository(cur).revocar_todas(row["usuario_id"])


def obtener(run_id):
    run_id = identifier(run_id)
    with transaction() as cur:
        _expirar(cur)
        cur.execute("SELECT * FROM auditoria_ejecuciones WHERE id=%s", (run_id,))
        job = cur.fetchone()
        if not job:
            raise AuditoriaError("Ejecución no encontrada", 404)
        cur.execute("SELECT control,observacion,responsable,registrada_en,archivo_id FROM auditoria_confirmaciones "
                    "WHERE ejecucion_id=%s ORDER BY id", (run_id,))
        confirmations = cur.fetchall()
        cur.execute("SELECT tipo,datos,responsable,registrada_en FROM auditoria_observaciones WHERE ejecucion_id=%s ORDER BY id", (run_id,))
        observations = cur.fetchall()
        cur.execute("SELECT id,control,nombre,tipo,bytes,sha256,responsable,registrada_en FROM auditoria_archivos "
                    "WHERE ejecucion_id=%s ORDER BY registrada_en,id", (run_id,))
        files = cur.fetchall()
        cur.execute("SELECT v.control,v.evento_id,a.actor_nombre AS responsable,a.fecha FROM auditoria_vinculos v "
                    "JOIN auditoria a ON a.id=v.evento_id WHERE v.ejecucion_id=%s ORDER BY v.id", (run_id,))
        links = cur.fetchall()
    report = deepcopy(job["resultado"] or {})
    if report:
        for link in links:
            for item in report["comprobaciones"]:
                if item["id"] == link["control"] == "recuperacion-finalizada" and not item.get("manual"):
                    item.update(estado="Cumple", detalle=f"Restablecimiento por correo verificado en el servidor; evento {link['evento_id']}.")
                    report["visual"]["recuperacion_completada"] = link
        for proof in confirmations:
            for item in report["comprobaciones"]:
                linked = next((f for f in files if str(f["id"]) == str(proof["archivo_id"]) and f["control"] == proof["control"]), None)
                if item["id"] == proof["control"] and item.get("manual") and linked:
                    item.update(estado="Cumple", detalle="Confirmación manual: " + proof["observacion"],
                                confirmacion={"responsable": proof["responsable"], "fecha": proof["registrada_en"], "archivo_id": proof["archivo_id"]})
        for observation in observations:
            values = observation["datos"]
            report["visual"]["muestras_navegador"] = values
            if observation["tipo"] == "disponibilidad":
                passed = sum(s["correcta"] for s in values)
                for item in report["comprobaciones"]:
                    if item["id"] == "sondeos-externos":
                        item.update(estado="Cumple" if passed == len(values) else "Hallazgo",
                                    detalle=f"{passed} de {len(values)} sondeos correctos desde el navegador; medición puntual.")
                report["indicadores"] = [
                    {"etiqueta": "Sondeos correctos", "valor": f"{passed} / {len(values)}"},
                    {"etiqueta": "Disponibilidad observada", "valor": f"{passed/len(values)*100:.1f} %"},
                    {"etiqueta": "Periodo", "valor": "Muestreo de esta ejecución"}]
            else:
                for item in report["comprobaciones"]:
                    if item["id"] == "medicion-navegador":
                        item.update(estado="Cumple", detalle=f"{len(values)} peticiones medidas desde el navegador y correlacionadas con el servidor.")
                report["indicadores"].append({"etiqueta": "Mayor tiempo hasta navegador", "valor": f"{max(v['total_ms'] for v in values):.1f} ms"})
        report["estado"] = estado(report["comprobaciones"])
    job.pop("solicitud_id", None)
    job.update(resultado=report, confirmaciones=confirmations, observaciones=observations, archivos=files, vinculos=links,
               titulo=POR_SLUG[job["categoria"]]["titulo"], guion=POR_SLUG[job["categoria"]].get("guion", []))
    return normalizar(job)


def confirmar(run_id, control_id, texto, actor, ip, archivo_id=None):
    job = obtener(run_id)
    item = next((c for c in job["resultado"].get("comprobaciones", []) if c["id"] == control_id and c.get("manual")), None)
    if job["estado"] != "Completada" or not item:
        raise AuditoriaError("Esta comprobación no admite confirmación manual", 409)
    if not isinstance(texto, str) or not 10 <= len(texto.strip()) <= 1200:
        raise AuditoriaError("Describe la evidencia verificada con entre 10 y 1200 caracteres")
    if not archivo_id or not any(f["id"] == identifier(archivo_id) and f["control"] == control_id for f in job["archivos"]):
        raise AuditoriaError("Adjunta y selecciona una imagen o PDF de esta comprobación antes de confirmarla")
    with transaction() as cur:
        cur.execute("INSERT INTO auditoria_confirmaciones(ejecucion_id,control,observacion,usuario_id,responsable,archivo_id) VALUES(%s,%s,%s,%s,%s,%s)",
                    (job["id"], control_id, texto.strip(), actor["id"], actor["nombre"], archivo_id))
        AuditoriaRepository(cur).registrar("AUDITORIA_CONFIRMACION_MANUAL", actor["id"], entidad="auditoria_ejecuciones",
                                          detalle={"id": job["id"], "control": control_id}, ip=ip)
    return obtener(run_id)


def historial(slug):
    if slug not in POR_SLUG:
        raise AuditoriaError("Apartado no encontrado", 404)
    with transaction() as cur:
        cur.execute("SELECT id,responsable,entorno,iniciado_en,estado,duracion_ms FROM auditoria_ejecuciones "
                    "WHERE categoria=%s ORDER BY iniciado_en DESC LIMIT 12", (slug,))
        return normalizar(cur.fetchall())


def verificar_recuperacion(run_id, actor, ip):
    job = obtener(run_id)
    if job["categoria"] != "login" or job["estado"] != "Completada" or job["usuario_id"] != actor["id"]:
        raise AuditoriaError("Solo quien inició esta auditoría de acceso puede contrastar su recuperación", 409)
    with transaction() as cur:
        cur.execute("SELECT id FROM auditoria WHERE accion='PASSWORD_RECUPERADA' AND usuario_id=%s "
                    "AND fecha>=%s ORDER BY id DESC LIMIT 1", (actor["id"], job["iniciado_en"]))
        event = cur.fetchone()
        if not event:
            raise AuditoriaError("Todavía no consta un restablecimiento de tu cuenta posterior al inicio de esta ejecución. Completa «Olvidé mi contraseña», ingresa con la nueva clave y vuelve a este enlace.", 409)
        cur.execute("INSERT INTO auditoria_vinculos(ejecucion_id,control,evento_id,usuario_id,responsable) "
                    "VALUES(%s,'recuperacion-finalizada',%s,%s,%s) ON CONFLICT(ejecucion_id,control) DO NOTHING",
                    (job["id"], event["id"], actor["id"], actor["nombre"]))
        AuditoriaRepository(cur).registrar("AUDITORIA_RECUPERACION_CONTRASTADA", actor["id"], entidad="auditoria_ejecuciones",
                                          detalle={"id": job["id"], "evento": event["id"]}, ip=ip)
    return obtener(run_id)
