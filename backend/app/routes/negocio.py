import re
from datetime import date
from flask import Blueprint, g, jsonify, request
from app.db import transaction
from app.security import login_required
from app.repositories.inventario import InsumoRepository, LoteInsumoRepository, MovimientoRepository
from app.repositories.produccion import OrdenRepository
from app.services import planta_service
from app.services.planta_service import ReglaNegocio
from app.repositories.analitica import AlertaRepository, HistoricoRepository, PronosticoRepository, AuditoriaRepository

bp = Blueprint("negocio", __name__, url_prefix="/api")


def _num(valor, maximo):
    if isinstance(valor, bool):
        return None
    try:
        n = float(valor)
    except (TypeError, ValueError, OverflowError):
        return None
    if not 0 < n <= maximo:
        return None
    n = round(n, 3)
    return n if n > 0 else None


@bp.get("/health")
def health():
    from psycopg2 import Error
    from psycopg2.pool import PoolError
    try:
        with transaction() as cur:
            cur.execute("SET LOCAL statement_timeout = '2s'")
            cur.execute("SELECT to_regclass('public.usuarios') IS NOT NULL AS disponible")
            if not cur.fetchone()["disponible"]:
                return jsonify(status="unavailable"), 503
    except (Error, PoolError):
        return jsonify(status="unavailable"), 503
    return jsonify(status="ok")


# ---------------------------------------------------------------- Inventario
@bp.get("/inventario")
@login_required("inventario:ver")
def inventario():
    return jsonify(InsumoRepository().listar())


@bp.post("/inventario/<int:insumo_id>/movimientos")
@login_required("inventario:escribir")
def movimiento(insumo_id):
    """Ingreso (con lote de proveedor y vencimiento) o salida manual (del lote indicado o por FEFO)."""
    d = request.get_json(silent=True) or {}
    if not isinstance(d, dict):
        return jsonify(error="Datos inválidos"), 400
    tipo, cantidad = d.get("tipo", "INGRESO"), _num(d.get("cantidad"), 1_000_000)
    if tipo not in ("INGRESO", "SALIDA"):
        return jsonify(error="Datos inválidos"), 400
    if cantidad is None:
        return jsonify(error="Ingresa una cantidad mayor que 0 y no superior a 1 000 000"), 400
    codigo = str(d.get("lote", "") or "")[:30].strip()
    proveedor = str(d.get("proveedor", "") or "")[:100].strip() or None
    vencimiento = d.get("vencimiento") or None
    if vencimiento:
        try:
            if not isinstance(vencimiento, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", vencimiento):
                raise ValueError
            date.fromisoformat(vencimiento)
        except ValueError:
            return jsonify(error="Fecha de vencimiento inválida (AAAA-MM-DD)"), 400
    lote_id = d.get("lote_id")
    if lote_id is not None and (type(lote_id) is not int or lote_id <= 0):
        return jsonify(error="Datos inválidos"), 400
    motivo = str(d.get("motivo", ""))[:120] or None
    try:
        with transaction() as cur:
            insumos = InsumoRepository(cur)
            ins = insumos.bloquear_para_actualizar(insumo_id)        # SELECT ... FOR UPDATE (evita carreras)
            if not ins:
                return jsonify(error="Insumo no encontrado"), 404
            if tipo == "SALIDA" and float(ins["stock_actual"]) < cantidad:
                return jsonify(error="Stock insuficiente"), 409
            if tipo == "INGRESO":
                r = planta_service.ingresar_insumo(cur, insumo_id, cantidad, codigo, proveedor, vencimiento, motivo, g.usuario)
            else:
                planta_service.salir_insumo(cur, insumo_id, cantidad, lote_id, motivo, g.usuario)
                r = {}
            AuditoriaRepository(cur).registrar("MOVIMIENTO_" + tipo, g.usuario["id"], entidad="insumos",
                                               detalle={"insumo_id": insumo_id, "cantidad": cantidad, **r}, ip=request.remote_addr)
            from app.services.correo_service import alerta_stock
            alerta_stock(cur,insumo_id,ins['stock_actual'])
            return jsonify({**insumos.obtener(insumo_id), **r})
    except ReglaNegocio as e:
        return jsonify(error=str(e)), e.status


@bp.get("/inventario/<int:insumo_id>/lotes")
@login_required("inventario:ver")
def lotes_de_insumo(insumo_id):
    return jsonify(LoteInsumoRepository().listar(insumo_id))


@bp.get("/lotes-insumo")
@login_required("inventario:ver")
def lotes_insumo():
    return jsonify(LoteInsumoRepository().listar(solo_con_saldo=True))


@bp.get("/inventario/<int:insumo_id>/movimientos")
@login_required("inventario:ver")
def historial(insumo_id):
    return jsonify(MovimientoRepository().ultimos(insumo_id))


# ---------------------------------------------------------------- Dashboard / analítica
@bp.get("/alertas")
@login_required("dashboard:ver")
def alertas():
    return jsonify(AlertaRepository().listar())


@bp.get("/kpis")
@login_required("dashboard:ver")
def kpis():
    q = InsumoRepository().contar_quiebres()
    o = OrdenRepository().contar_activas()
    wape = round(PronosticoRepository().wape_promedio(), 1)
    from app.routes.panel import periodo
    from app.repositories.analitica import DashboardRepository
    _, start, end = periodo()
    metrics = DashboardRepository().metricas(start,end)
    ratio = round(metrics["merma"]*100/metrics["consumido"],2) if metrics["consumido"] else None
    return jsonify(quiebresStock={"valor": str(q), "delta": "Insumos bajo el mínimo", "tipo": "neutral"},
                   mermaMes={"valor": f"{ratio:g}%" if ratio is not None else "Sin datos", "delta": "Merma / consumo en kg de etapas cerradas este mes", "tipo": "neutral"},
                   ordenesActivas={"valor": str(o["en_proceso"] + o["planificadas"]),
                                   "delta": f"{o['en_proceso']} en proceso, {o['planificadas']} planificadas", "tipo": "neutral"},
                   precisionModelo={"valor": f"{wape}%", "delta": "Error del pronóstico (WAPE, validación)", "tipo": "neutral"})


@bp.get("/forecast")
@login_required("analitica:ver")
def forecast():
    return jsonify(PronosticoRepository().serie())


@bp.get("/analitica/historico")
@login_required("analitica:ver")
def historico():
    """Producción real de grageado: kg por mes y centro, rendimiento por tanda y reproceso."""
    repo = HistoricoRepository()
    return jsonify(meses=repo.mensual(), centros=repo.por_centro())
