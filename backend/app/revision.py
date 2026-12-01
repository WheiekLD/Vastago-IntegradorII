"""Registra la revisión de código y la configuración operativa sin secretos."""
import hashlib
import json
import os
from pathlib import Path
import psycopg2
from app.config import Config


def registrar():
    root = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    paths = [root / "Dockerfile", root / "render.yaml", root / "backend" / "requirements.txt"]
    for directory in ("backend/app", "frontend/src", "db"):
        paths.extend((root / directory).rglob("*"))
    for path in sorted(path for path in paths if path.is_file() and "__pycache__" not in path.parts):
        digest.update(str(path.relative_to(root)).replace("\\", "/").encode())
        digest.update(path.read_bytes())
    config = {
        "ambiente": Config.ENV, "bcrypt_rounds": Config.BCRYPT_ROUNDS,
        "rate_limit": Config.RATELIMIT_ENABLED, "correo_configurado": bool(Config.RESEND_API_KEY),
        "correo_programado": Config.EMAIL_SCHEDULER_ENABLED,
    }
    revision = digest.hexdigest()
    config_json = json.dumps(config, sort_keys=True)
    with psycopg2.connect(Config.DATABASE_URL) as connection, connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(730202609)")
        cur.execute("SELECT revision,configuracion FROM sistema_despliegues ORDER BY id DESC LIMIT 1")
        previous = cur.fetchone()
        if not previous or previous[0] != revision or previous[1] != config:
            actor = os.environ.get("DEPLOY_ACTOR", "no identificado")
            cur.execute("INSERT INTO sistema_despliegues(revision,commit_git,responsable,configuracion) VALUES(%s,%s,%s,%s::jsonb)",
                        (revision, os.environ.get("RENDER_GIT_COMMIT"), actor, config_json))
            cur.execute("INSERT INTO auditoria(accion,entidad,detalle) VALUES('DESPLIEGUE_REGISTRADO','sistema_despliegues',%s::jsonb)",
                        (json.dumps({"revision": revision, "responsable": actor, "commit": os.environ.get("RENDER_GIT_COMMIT")}),))
    print("Revisión de código y configuración registrada.")


if __name__ == "__main__":
    registrar()
