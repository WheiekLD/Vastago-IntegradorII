"""Regresiones de entradas y coherencia del libro de movimientos."""
import pytest
from psycopg2 import errors
from datetime import datetime, timezone

from app.db import transaction
from app.services import planta_service


@pytest.mark.parametrize("cantidad", [True, False, 0.0001, "NaN", "Infinity"])
def test_movimiento_rechaza_cantidades_no_representables(client, tokens, cantidad):
    response = client.post("/api/inventario/1/movimientos", headers=tokens["almacen"],
                           json={"tipo": "INGRESO", "cantidad": cantidad})
    assert response.status_code == 400


def test_fechas_imposibles_y_json_no_objeto_devuelven_400(client, tokens):
    for fecha in ("2026-02-30", "2026-13-01", "2026-01-01extra"):
        response = client.post("/api/inventario/1/movimientos", headers=tokens["almacen"],
                               json={"tipo": "INGRESO", "cantidad": 1, "vencimiento": fecha})
        assert response.status_code == 400
    assert client.post("/api/inventario/1/movimientos", headers=tokens["almacen"], json=[1]).status_code == 400
    assert client.post("/api/produccion", headers=tokens["jefe"], json=[1]).status_code == 400
    assert client.post("/api/produccion", headers=tokens["jefe"],
                       json={"producto_id": 1.5, "cantidad": 1}).status_code == 400


def test_base_rechaza_lote_de_otro_insumo(client):
    with transaction() as cur:
        cur.execute("SELECT id, insumo_id FROM lotes_insumo ORDER BY id LIMIT 1")
        lote = cur.fetchone()
        cur.execute("SELECT id FROM insumos WHERE id <> %s ORDER BY id LIMIT 1", (lote["insumo_id"],))
        otro = cur.fetchone()["id"]
        cur.execute("SELECT id FROM usuarios ORDER BY id LIMIT 1")
        usuario = cur.fetchone()["id"]
        cur.execute("SAVEPOINT prueba_integridad")
        with pytest.raises(errors.ForeignKeyViolation):
            cur.execute("INSERT INTO movimientos_inventario(insumo_id,lote_insumo_id,tipo,cantidad,usuario_id) "
                        "VALUES(%s,%s,'INGRESO',1,%s)", (otro, lote["id"], usuario))
        cur.execute("ROLLBACK TO SAVEPOINT prueba_integridad")


def test_movimientos_contabilizados_y_numeros_finitos(client):
    with transaction() as cur:
        cur.execute("SELECT id FROM movimientos_inventario ORDER BY id LIMIT 1")
        movimiento = cur.fetchone()["id"]
        for sql, args in [
            ("UPDATE movimientos_inventario SET cantidad=cantidad+1 WHERE id=%s", (movimiento,)),
            ("DELETE FROM movimientos_inventario WHERE id=%s", (movimiento,)),
            ("UPDATE insumos SET stock_actual='NaN'::numeric WHERE id=1", ()),
        ]:
            cur.execute("SAVEPOINT prueba_integridad")
            with pytest.raises(errors.CheckViolation):
                cur.execute(sql, args)
            cur.execute("ROLLBACK TO SAVEPOINT prueba_integridad")


def test_cambio_directo_registra_clave_y_campos_sin_valores(client):
    with transaction() as cur:
        cur.execute("SAVEPOINT prueba_integridad")
        cur.execute("UPDATE insumos SET costo_unitario=costo_unitario+0.01 WHERE id=1")
        cur.execute("SELECT detalle FROM auditoria WHERE accion='DATOS_UPDATE' AND entidad='insumos' "
                    "AND detalle->'clave'->>'id'='1' ORDER BY id DESC LIMIT 1")
        detalle = cur.fetchone()["detalle"]
        assert detalle["clave"] == {"id": 1}
        assert detalle["campos"] == ["costo_unitario"]
        assert detalle["usuario_bd"]
        assert "anterior" not in detalle and "posterior" not in detalle
        cur.execute("ROLLBACK TO SAVEPOINT prueba_integridad")


def test_auditoria_no_puede_vaciarse_con_truncate(client):
    with transaction() as cur:
        cur.execute("SAVEPOINT prueba_integridad")
        with pytest.raises(errors.RaiseException):
            # Aun incluyendo las tablas vinculadas, la defensa inmutable impide el vaciado.
            cur.execute("TRUNCATE auditoria CASCADE")
        cur.execute("ROLLBACK TO SAVEPOINT prueba_integridad")


def test_equipo_no_puede_estar_en_dos_etapas_simultaneas(client):
    with transaction() as cur:
        cur.execute("SAVEPOINT prueba_integridad")
        cur.execute("INSERT INTO equipos(codigo,nombre,tipo) VALUES('QA-LOCK','Prueba temporal','Refinadora') RETURNING id")
        equipo = cur.fetchone()["id"]
        cur.execute("SELECT id FROM ordenes_produccion ORDER BY id LIMIT 1")
        orden = cur.fetchone()["id"]
        sql = ("INSERT INTO orden_etapas(orden_id,secuencia,nombre,horas_estandar,tipo_equipo,estado,equipo_id) "
               "VALUES(%s,%s,'Prueba temporal',1,'Refinadora','En curso',%s)")
        cur.execute(sql, (orden, 30001, equipo))
        with pytest.raises(errors.UniqueViolation):
            cur.execute(sql, (orden, 30002, equipo))
        cur.execute("ROLLBACK TO SAVEPOINT prueba_integridad")


def test_despacho_rechaza_producto_terminado_vencido(client):
    with transaction() as cur:
        cur.execute("SELECT id FROM lotes_pt ORDER BY id LIMIT 1")
        lote = cur.fetchone()["id"]
        with pytest.raises(planta_service.ReglaNegocio, match="vencido"):
            planta_service.despachar_pt(cur, lote, 1, "Prueba", "Prueba", {"id": 1},
                                       ahora=datetime(2099, 1, 1, tzinfo=timezone.utc))
