"""Adjuntos privados, cifrados e inmutables para las verificaciones manuales."""
import base64
import hashlib
from io import BytesIO
import warnings
from uuid import uuid4

from PIL import Image, UnidentifiedImageError
from werkzeug.utils import secure_filename
from app.db import transaction
from app.security import cifrar, descifrar
from app.repositories.analitica import AuditoriaRepository
from app.services.auditoria_service import AuditoriaError, identifier, obtener, normalizar

MAX_BYTES = 2 * 1024 * 1024


def validar_manual(job, control_id):
    if job["estado"] != "Completada" or not any(
            c["id"] == control_id and c.get("manual") for c in job["resultado"].get("comprobaciones", [])):
        raise AuditoriaError("Esta comprobación no admite evidencia manual", 409)


def _tipo(raw):
    if raw.startswith(b"%PDF-") and raw.rstrip().endswith(b"%%EOF"):
        return "application/pdf"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as img:
                if img.format not in ("PNG", "JPEG") or img.width * img.height > 20_000_000:
                    raise ValueError
                mime = "image/png" if img.format == "PNG" else "image/jpeg"
                img.verify()
                return mime
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise AuditoriaError("Adjunta una imagen PNG/JPG válida o un PDF; máximo 2 MB") from exc


def adjuntar(run_id, control_id, file, actor, ip):
    job = obtener(run_id)
    validar_manual(job, control_id)
    raw = file.stream.read(MAX_BYTES + 1)
    if not raw or len(raw) > MAX_BYTES:
        raise AuditoriaError("El archivo debe contener entre 1 byte y 2 MB")
    mime = _tipo(raw)
    name = secure_filename(file.filename or "evidencia")[:160] or "evidencia"
    suffix = {"image/png": ".png", "image/jpeg": ".jpg", "application/pdf": ".pdf"}[mime]
    if not name.lower().endswith(suffix):
        name += suffix
    digest, file_id = hashlib.sha256(raw).hexdigest(), str(uuid4())
    encrypted = cifrar(base64.b64encode(raw).decode("ascii"))
    with transaction() as cur:
        cur.execute("SELECT id FROM auditoria_ejecuciones WHERE id=%s FOR UPDATE", (job["id"],))
        cur.execute("SELECT count(*) AS n FROM auditoria_archivos WHERE ejecucion_id=%s", (job["id"],))
        if cur.fetchone()["n"] >= 12:
            raise AuditoriaError("La ejecución ya tiene doce archivos; utiliza una evidencia ya adjuntada", 409)
        cur.execute("INSERT INTO auditoria_archivos(id,ejecucion_id,control,nombre,tipo,bytes,sha256,contenido_cifrado,usuario_id,responsable) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(ejecucion_id,control,sha256) DO NOTHING",
                    (file_id, job["id"], control_id, name, mime, len(raw), digest, encrypted, actor["id"], actor["nombre"]))
        AuditoriaRepository(cur).registrar("AUDITORIA_EVIDENCIA_ADJUNTA", actor["id"], entidad="auditoria_ejecuciones",
                                          detalle={"id": job["id"], "control": control_id, "sha256": digest}, ip=ip)
    return obtener(run_id)


def descargar(run_id, file_id):
    with transaction() as cur:
        cur.execute("SELECT * FROM auditoria_archivos WHERE ejecucion_id=%s AND id=%s", (identifier(run_id), identifier(file_id)))
        row = cur.fetchone()
    if not row:
        raise AuditoriaError("Evidencia no encontrada", 404)
    try:
        raw = base64.b64decode(descifrar(row.pop("contenido_cifrado")), validate=True)
    except Exception as exc:
        raise AuditoriaError("No se pudo descifrar la evidencia con la clave configurada", 409) from exc
    if len(raw) != row["bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise AuditoriaError("El archivo no coincide con la huella registrada", 409)
    return raw, normalizar(row)
