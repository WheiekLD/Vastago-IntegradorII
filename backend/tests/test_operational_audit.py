"""Regresiones de disponibilidad y conservación de la configuración."""
from contextlib import contextmanager
import json

import psycopg2
import pytest


def test_health_detecta_fallo_de_postgresql(client, monkeypatch):
    from app.routes import negocio

    @contextmanager
    def unavailable():
        raise psycopg2.OperationalError("Base de prueba no disponible")
        yield  # pragma: no cover

    monkeypatch.setattr(negocio, "transaction", unavailable)
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.get_json() == {"status": "unavailable"}


def test_revision_no_guarda_secretos_y_es_idempotente(app):
    from app.revision import registrar
    from app.db import transaction
    from app.config import Config

    registrar()
    with transaction() as cur:
        cur.execute("SELECT count(*) AS total FROM sistema_despliegues")
        before = cur.fetchone()["total"]
    registrar()
    with transaction() as cur:
        cur.execute("SELECT count(*) AS total FROM sistema_despliegues")
        assert cur.fetchone()["total"] == before
        cur.execute("SELECT configuracion FROM sistema_despliegues ORDER BY id DESC LIMIT 1")
        configuration = json.dumps(cur.fetchone()["configuracion"])
    assert Config.JWT_SECRET not in configuration
    assert Config.FIELD_ENCRYPTION_KEY not in configuration
    assert "DATABASE_URL" not in configuration


def test_saldos_no_admiten_cambios_sin_lotes_o_movimientos(app):
    from app.db import transaction

    for statement in (
        "UPDATE insumos SET stock_actual=stock_actual+1 WHERE id=1",
        "UPDATE lotes_pt SET cantidad_disponible=cantidad_disponible+1 WHERE id=(SELECT min(id) FROM lotes_pt)",
    ):
        with pytest.raises(psycopg2.errors.CheckViolation):
            with transaction() as cur:
                cur.execute(statement)
                cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
