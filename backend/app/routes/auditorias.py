"""API privada del portal /auditoria. Todas las acciones requieren administrador."""
from datetime import datetime
from io import BytesIO
import json
import math
from uuid import UUID
from zipfile import ZipFile, ZIP_STORED

from flask import Blueprint, Response, g, jsonify, request, send_file
from app.db import transaction
from app.extensions import limitar_solicitudes
from app.security import login_required
from app.services import auditoria_service as service
from app.services.auditoria_catalogo import CATALOGO

bp = Blueprint("auditorias", __name__, url_prefix="/api/auditorias")


@bp.errorhandler(service.AuditoriaError)
def error_auditoria(error):
    return jsonify(error=str(error)), error.status


@bp.get("")
@login_required("auditoria:ver")
def catalogo():
    return jsonify(CATALOGO)


@bp.get("/<slug>/historial")
@login_required("auditoria:ver")
def historial(slug):
    return jsonify(service.historial(slug))


@bp.post("/<slug>/ejecutar")
@login_required("auditoria:ver")
@limitar_solicitudes("auditorias", 30)
def ejecutar(slug):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {"solicitud_id"}:
        raise service.AuditoriaError("La solicitud de ejecución está incompleta")
    run_id = service.iniciar(slug, data["solicitud_id"], g.usuario, request.remote_addr)
    return jsonify(id=run_id), 202


@bp.get("/ejecuciones/<run_id>")
@login_required("auditoria:ver")
def obtener(run_id):
    return jsonify(service.obtener(run_id))


@bp.post("/ejecuciones/<run_id>/confirmar")
@login_required("auditoria:ver")
def confirmar(run_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not {"control", "observacion"} <= set(data) <= {"control", "observacion", "archivo_id"} or not isinstance(data["control"], str):
        raise service.AuditoriaError("Indica la comprobación y la evidencia que verificaste")
    return jsonify(service.confirmar(run_id, data["control"], data["observacion"], g.usuario, request.remote_addr, data.get("archivo_id")))


@bp.post("/ejecuciones/<run_id>/verificar-recuperacion")
@login_required("auditoria:ver")
def verificar_recuperacion(run_id):
    return jsonify(service.verificar_recuperacion(run_id, g.usuario, request.remote_addr))


@bp.post("/ejecuciones/<run_id>/evidencias")
@login_required("auditoria:ver")
@limitar_solicitudes("auditoria_adjuntos", 15)
def adjuntar(run_id):
    request.max_content_length = 3 * 1024 * 1024
    if (set(request.form) != {"control"} or set(request.files) != {"archivo"}
            or len(request.form.getlist("control")) != 1 or len(request.files.getlist("archivo")) != 1):
        raise service.AuditoriaError("Selecciona el control y un archivo PNG, JPG o PDF")
    from app.services.auditoria_evidencias import adjuntar as guardar
    return jsonify(guardar(run_id, request.form["control"], request.files["archivo"], g.usuario, request.remote_addr)), 201


@bp.get("/ejecuciones/<run_id>/evidencias/<file_id>")
@login_required("auditoria:ver")
def descargar_evidencia(run_id, file_id):
    from app.services.auditoria_evidencias import descargar
    raw, metadata = descargar(run_id, file_id)
    return send_file(BytesIO(raw), mimetype=metadata["tipo"], as_attachment=True, download_name=metadata["nombre"], max_age=0)


def _numero(value, maximo):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= maximo:
        raise service.AuditoriaError("Medición de tiempo inválida")
    return round(value, 3)


@bp.post("/ejecuciones/<run_id>/muestras")
@login_required("auditoria:ver")
def muestras(run_id):
    job = service.obtener(run_id)
    if job["estado"] != "Completada" or job["usuario_id"] != g.usuario["id"]:
        raise service.AuditoriaError("Solo el administrador que inició una ejecución completada puede añadir sus mediciones", 409)
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {"tipo", "muestras"} or data["tipo"] != job["categoria"]
            or data["tipo"] not in ("rendimiento", "disponibilidad") or not isinstance(data["muestras"], list)
            or not 1 <= len(data["muestras"]) <= 10):
        raise service.AuditoriaError("Muestras incompatibles con esta auditoría")
    cleaned = []
    with transaction() as cur:
        for sample in data["muestras"]:
            if not isinstance(sample, dict):
                raise service.AuditoriaError("Muestra inválida")
            total = _numero(sample.get("total_ms"), 180000)
            if data["tipo"] == "rendimiento":
                request_id = service.identifier(sample.get("id"))
                cur.execute("SELECT ruta,http,duracion_ms,creado_en FROM mediciones_operaciones WHERE id=%s "
                            "AND usuario_id=%s AND creado_en>=%s AND ruta IN ('/api/inventario','/api/auth/usuarios','/api/productos')",
                            (request_id, g.usuario["id"], job["iniciado_en"]))
                row = cur.fetchone()
                if not row or request_id in {r["id"] for r in cleaned}:
                    raise service.AuditoriaError("La medición no coincide con una petición de esta ejecución")
                labels = {"/api/inventario": "Consultar inventario", "/api/auth/usuarios": "Consultar usuarios", "/api/productos": "Consultar productos"}
                cleaned.append({"id": request_id, "operacion": labels[row["ruta"]], "ruta": row["ruta"], "http": row["http"],
                                "servidor_ms": float(row["duracion_ms"]), "total_ms": total, "fecha": row["creado_en"],
                                "origen": "Navegador del administrador; identificador contrastado con el servidor"})
            else:
                code = sample.get("http")
                correct = sample.get("correcta")
                date = sample.get("fecha")
                if type(code) is not int or not 0 <= code <= 599 or type(correct) is not bool or correct and code != 200:
                    raise service.AuditoriaError("Respuesta de sondeo inválida")
                try:
                    parsed_date = datetime.fromisoformat(date.replace("Z", "+00:00"))
                    if parsed_date.tzinfo is None:
                        raise ValueError
                except (ValueError, AttributeError, TypeError) as exc:
                    raise service.AuditoriaError("Fecha de sondeo inválida") from exc
                cleaned.append({"http": code, "correcta": correct, "total_ms": total, "fecha": parsed_date,
                                "origen": "Observación desde el navegador del administrador", "ruta": "/api/health"})
        cur.execute("INSERT INTO auditoria_observaciones(ejecucion_id,tipo,datos,usuario_id,responsable) "
                    "VALUES(%s,%s,%s::jsonb,%s,%s) ON CONFLICT(ejecucion_id,tipo) DO NOTHING",
                    (job["id"], data["tipo"], json.dumps(service.normalizar(cleaned), ensure_ascii=False), g.usuario["id"], g.usuario["nombre"]))
    return jsonify(service.obtener(run_id))


@bp.get("/ejecuciones/<run_id>/reporte")
@login_required("auditoria:ver")
def reporte(run_id):
    job = service.obtener(run_id)
    response = Response(json.dumps(job, ensure_ascii=False, indent=2), mimetype="application/json")
    response.headers["Content-Disposition"] = f'attachment; filename="auditoria-{job["categoria"]}-{job["id"][:8]}.json"'
    return response


@bp.get("/ejecuciones/<run_id>/reporte.pdf")
@login_required("auditoria:ver")
def reporte_pdf(run_id):
    from app.services.auditoria_pdf import generar
    job = service.obtener(run_id)
    return send_file(generar(job), mimetype="application/pdf", as_attachment=True,
                     download_name=f"auditoria-{job['categoria']}-{job['id'][:8]}.pdf", max_age=0)


@bp.get("/ejecuciones/<run_id>/respaldo")
@login_required("auditoria:ver")
def descargar_respaldo(run_id):
    job = service.obtener(run_id)
    if job["categoria"] != "respaldo" or job["estado"] != "Completada":
        raise service.AuditoriaError("El respaldo de esta ejecución todavía no está disponible", 409)
    from app.services.auditoria_backup import archivos
    data = job["resultado"]["visual"].get("respaldo")
    if not data:
        raise service.AuditoriaError("Esta ejecución no generó un respaldo", 404)
    file, manifest = archivos(data["archivo"])
    if not file.is_file() or not manifest.is_file():
        raise service.AuditoriaError("La copia temporal ya no está en este servidor. Genera una nueva y descárgala.", 404)
    import hashlib
    if hashlib.sha256(file.read_bytes()).hexdigest() != data["sha256"]:
        raise service.AuditoriaError("El archivo no coincide con la huella registrada", 409)
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_STORED) as archive:
        archive.write(file, arcname=file.name)
        archive.write(manifest, arcname=manifest.name)
    stream.seek(0)
    return send_file(stream, mimetype="application/zip", as_attachment=True,
                     download_name="vastago-respaldo-" + job["id"][:8] + ".zip", max_age=0)
