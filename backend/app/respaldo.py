"""Respaldo PostgreSQL cifrado y restauración en una base vacía independiente."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess  # nosec B404 -- solo se ejecutan clientes PostgreSQL con lista de argumentos, sin shell
import tempfile
from uuid import uuid4

import psycopg2
from psycopg2.extensions import parse_dsn
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from app.config import Config

MAGIC = b"VASTAGO-BACKUP-1\n"


def executable(name):
    found = shutil.which(name)
    if found:
        return found
    local = Path(__file__).resolve().parents[3] / ".tools" / "pgsql" / "bin" / (name + ".exe")
    if local.is_file():
        return str(local)
    raise RuntimeError(f"Instala el cliente de PostgreSQL para usar {name}.")


def connection_environment(dsn):
    values = parse_dsn(dsn)
    environment = dict(os.environ)
    for field, variable in {
        "host": "PGHOST", "port": "PGPORT", "dbname": "PGDATABASE",
        "user": "PGUSER", "password": "PGPASSWORD", "sslmode": "PGSSLMODE",  # nosec B105 -- nombre de variable, sin credenciales
    }.items():
        environment.pop(variable, None)
        if field in values:
            environment[variable] = values[field]
    environment["PGCONNECT_TIMEOUT"] = "10"
    return environment


def run_client(name, arguments, dsn):
    completed = subprocess.run(  # nosec B603 -- ejecutable PostgreSQL, sin shell; rutas y argumentos separados
        [executable(name), *arguments], env=connection_environment(dsn),
        capture_output=True, timeout=120, check=False,
    )
    if completed.returncode:
        raise RuntimeError(f"{name} no completó la operación. Revisa conexión, permisos y versión del cliente.")
    return completed.stdout


def aes():
    key = base64.b64decode(Config.FIELD_ENCRYPTION_KEY, validate=True)
    if len(key) != 32:
        raise RuntimeError("La clave de cifrado debe contener 32 bytes.")
    return AESGCM(key)


def crear(directory, snapshot=None):
    output = Path(directory).resolve()
    output.mkdir(parents=True, exist_ok=True)
    identifier = str(uuid4())
    name = f"vastago_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_{identifier[:8]}.dump.aes"
    with tempfile.TemporaryDirectory(prefix="vastago-backup-") as temporary:
        dump = Path(temporary) / "base.dump"
        arguments = ["--format=custom", "--no-owner", "--no-acl", "--file", str(dump)]
        if snapshot:
            arguments.extend(["--snapshot", snapshot])
        run_client("pg_dump", arguments, Config.DATABASE_URL)
        nonce = os.urandom(12)
        raw = dump.read_bytes()
        encrypted = MAGIC + nonce + aes().encrypt(nonce, raw, MAGIC)
    backup = output / name
    with backup.open("xb") as stream:
        stream.write(encrypted)
    manifest = {
        "id": identifier, "archivo": name, "creado_en": datetime.now(timezone.utc).isoformat(),
        "bytes": len(encrypted), "sha256": hashlib.sha256(encrypted).hexdigest(),
        "contenido_sha256": hashlib.sha256(raw).hexdigest(),
        "responsable": os.environ.get("BACKUP_ACTOR", "operador CLI"),
        "formato": "pg_dump custom cifrado AES-256-GCM",
    }
    backup.with_suffix(".json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    with psycopg2.connect(Config.DATABASE_URL) as connection, connection.cursor() as cur:
        cur.execute("INSERT INTO sistema_respaldos(id,nombre,sha256,bytes,responsable) VALUES(%s,%s,%s,%s,%s)",
                    (identifier, name, manifest["sha256"], len(encrypted), manifest["responsable"]))
    return manifest


def validar_destino(target_url):
    source = parse_dsn(Config.DATABASE_URL)
    target = parse_dsn(target_url)
    # Una base de destino siempre debe ser diferente y estar completamente vacía.
    if source.get("dbname") == target.get("dbname"):
        raise ValueError("La base destino debe tener otro nombre.")
    with psycopg2.connect(target_url) as connection, connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
        if cur.fetchone()[0]:
            raise ValueError("La base destino debe estar vacía.")


def descifrar_archivo(file):
    path = Path(file).resolve()
    encrypted = path.read_bytes()
    manifest = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    if not encrypted.startswith(MAGIC) or hashlib.sha256(encrypted).hexdigest() != manifest["sha256"]:
        raise ValueError("El respaldo no coincide con su manifiesto.")
    nonce = encrypted[len(MAGIC):len(MAGIC) + 12]
    raw = aes().decrypt(nonce, encrypted[len(MAGIC) + 12:], MAGIC)
    if hashlib.sha256(raw).hexdigest() != manifest["contenido_sha256"]:
        raise ValueError("El contenido del respaldo no es íntegro.")
    return raw, manifest


def restaurar(file, target_url):
    validar_destino(target_url)
    target = parse_dsn(target_url)
    raw, manifest = descifrar_archivo(file)
    with tempfile.TemporaryDirectory(prefix="vastago-restore-") as temporary:
        dump = Path(temporary) / "base.dump"
        dump.write_bytes(raw)
        run_client("pg_restore", ["--no-owner", "--no-acl", "--exit-on-error",
                                 "--single-transaction", "--dbname", target["dbname"], str(dump)], target_url)
    with psycopg2.connect(Config.DATABASE_URL) as connection, connection.cursor() as cur:
        cur.execute("UPDATE sistema_respaldos SET estado='Restaurado',restaurado_en=now() WHERE id=%s",
                    (manifest["id"],))
    return {"respaldo": manifest["id"], "restaurado": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("crear")
    create.add_argument("--directorio", default="../backups")
    restore = commands.add_parser("restaurar")
    restore.add_argument("archivo")
    args = parser.parse_args()
    if args.action == "crear":
        result = crear(args.directorio)
    else:
        target = os.environ.get("RESTORE_DATABASE_URL")
        if not target:
            raise ValueError("Define RESTORE_DATABASE_URL para una base vacía independiente.")
        result = restaurar(args.archivo, target)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
