"""Duración real de cada petición y registro de operaciones autenticadas."""
from time import perf_counter
import uuid
from flask import current_app, g, request
from app.db import transaction


def iniciar():
    g.operacion_inicio = perf_counter()
    g.operacion_id = str(uuid.uuid4())


def finalizar(response):
    inicio = getattr(g, "operacion_inicio", None)
    if inicio is None:
        return response
    duracion = round((perf_counter() - inicio) * 1000, 3)
    response.headers["Server-Timing"] = f"app;dur={duracion:.3f}"
    response.headers["X-Request-ID"] = g.operacion_id
    actor = getattr(g, "usuario", None)
    if actor and request.path.startswith("/api/"):
        try:
            # Guardar la plantilla de la ruta, nunca parámetros, cuerpos ni tokens.
            ruta = request.url_rule.rule if request.url_rule else "/api/no-encontrado"
            with transaction() as cur:
                cur.execute("INSERT INTO mediciones_operaciones(id,usuario_id,actor_nombre,metodo,ruta,http,duracion_ms) "
                            "VALUES(%s,%s,%s,%s,%s,%s,%s)",
                            (g.operacion_id, actor["id"], actor.get("nombre"), request.method, ruta,
                             response.status_code, duracion))
                cur.execute("DELETE FROM mediciones_operaciones WHERE creado_en<now()-interval '30 days'")
        except Exception:
            # Una avería de monitoreo no transforma una respuesta de negocio ya confirmada.
            current_app.logger.exception("No se pudo guardar la medición de la operación")
    return response
