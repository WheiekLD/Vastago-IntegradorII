"""Pool de conexiones PostgreSQL y manejo transaccional (Unit of Work)."""
from contextlib import contextmanager
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool
from flask import g, has_app_context, has_request_context, request

_pool = None


def init_pool(dsn, minconn=1, maxconn=10):
    global _pool
    if _pool is None:
        _pool = ThreadedConnectionPool(minconn, maxconn, dsn, connect_timeout=5, cursor_factory=RealDictCursor)
    return _pool


@contextmanager
def transaction():
    """Entrega un cursor dentro de una transacción: commit si todo sale bien, rollback si falla."""
    conn = _pool.getconn()
    try:
        with conn.cursor() as cur:
            if has_app_context():
                usuario = getattr(g, "usuario", {})
                ip = request.remote_addr if has_request_context() else getattr(g, "auditoria_ip", "")
                cur.execute("SELECT set_config('app.actor_id', %s, true), set_config('app.actor_ip', %s, true), "
                            "set_config('app.actor_nombre', %s, true)",
                            (str(usuario.get("id", "")), ip or "", usuario.get("nombre", "")))
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _pool.putconn(conn)
