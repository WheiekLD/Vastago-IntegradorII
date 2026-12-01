-- Historial de ejecuciones del portal privado; no sustituye la bitácora operativa.
CREATE TABLE IF NOT EXISTS auditoria_ejecuciones (
    id UUID PRIMARY KEY,
    solicitud_id UUID NOT NULL,
    categoria VARCHAR(30) NOT NULL,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    responsable VARCHAR(100) NOT NULL,
    entorno VARCHAR(30) NOT NULL,
    url VARCHAR(250),
    version VARCHAR(80),
    revision VARCHAR(64),
    estado VARCHAR(12) NOT NULL DEFAULT 'En curso' CHECK (estado IN ('En curso','Completada','Fallida')),
    iniciado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    finalizado_en TIMESTAMPTZ,
    duracion_ms NUMERIC(14,3),
    resultado JSONB,
    error VARCHAR(250),
    UNIQUE(usuario_id,solicitud_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_auditoria_en_curso ON auditoria_ejecuciones((true)) WHERE estado='En curso';
CREATE INDEX IF NOT EXISTS ix_auditoria_ejecuciones_fecha ON auditoria_ejecuciones(iniciado_en DESC);

CREATE TABLE IF NOT EXISTS auditoria_cuentas_prueba (
    usuario_id INTEGER PRIMARY KEY REFERENCES usuarios(id),
    ejecucion_id UUID NOT NULL REFERENCES auditoria_ejecuciones(id),
    creada_en TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS auditoria_observaciones (
    id BIGSERIAL PRIMARY KEY,
    ejecucion_id UUID NOT NULL REFERENCES auditoria_ejecuciones(id),
    tipo VARCHAR(20) NOT NULL CHECK (tipo IN ('rendimiento','disponibilidad')),
    datos JSONB NOT NULL,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    responsable VARCHAR(100) NOT NULL,
    registrada_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(ejecucion_id,tipo)
);
CREATE TABLE IF NOT EXISTS auditoria_confirmaciones (
    id BIGSERIAL PRIMARY KEY,
    ejecucion_id UUID NOT NULL REFERENCES auditoria_ejecuciones(id),
    control VARCHAR(50) NOT NULL,
    observacion VARCHAR(1200) NOT NULL,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    responsable VARCHAR(100) NOT NULL,
    registrada_en TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS auditoria_archivos (
    id UUID PRIMARY KEY,
    ejecucion_id UUID NOT NULL REFERENCES auditoria_ejecuciones(id),
    control VARCHAR(50) NOT NULL,
    nombre VARCHAR(180) NOT NULL,
    tipo VARCHAR(40) NOT NULL CHECK (tipo IN ('image/png','image/jpeg','application/pdf')),
    bytes INTEGER NOT NULL CHECK (bytes BETWEEN 1 AND 2097152),
    sha256 CHAR(64) NOT NULL,
    contenido_cifrado BYTEA NOT NULL CHECK (octet_length(contenido_cifrado) <= 3145728),
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    responsable VARCHAR(100) NOT NULL,
    registrada_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(ejecucion_id,control,sha256)
);
ALTER TABLE auditoria_confirmaciones ADD COLUMN IF NOT EXISTS archivo_id UUID REFERENCES auditoria_archivos(id);
DROP TRIGGER IF EXISTS trg_archivos_inmutables ON auditoria_archivos;
CREATE TRIGGER trg_archivos_inmutables BEFORE UPDATE OR DELETE ON auditoria_archivos
    FOR EACH ROW EXECUTE FUNCTION fn_bloquear_auditoria();
DROP TRIGGER IF EXISTS trg_archivos_no_truncate ON auditoria_archivos;
CREATE TRIGGER trg_archivos_no_truncate BEFORE TRUNCATE ON auditoria_archivos
    FOR EACH STATEMENT EXECUTE FUNCTION fn_bloquear_auditoria();
CREATE TABLE IF NOT EXISTS auditoria_vinculos (
    id BIGSERIAL PRIMARY KEY,
    ejecucion_id UUID NOT NULL REFERENCES auditoria_ejecuciones(id),
    control VARCHAR(50) NOT NULL,
    evento_id BIGINT NOT NULL REFERENCES auditoria(id),
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    responsable VARCHAR(100) NOT NULL,
    registrada_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(ejecucion_id,control)
);
DROP TRIGGER IF EXISTS trg_vinculos_inmutables ON auditoria_vinculos;
CREATE TRIGGER trg_vinculos_inmutables BEFORE UPDATE OR DELETE ON auditoria_vinculos
    FOR EACH ROW EXECUTE FUNCTION fn_bloquear_auditoria();
DROP TRIGGER IF EXISTS trg_vinculos_no_truncate ON auditoria_vinculos;
CREATE TRIGGER trg_vinculos_no_truncate BEFORE TRUNCATE ON auditoria_vinculos
    FOR EACH STATEMENT EXECUTE FUNCTION fn_bloquear_auditoria();
DROP TRIGGER IF EXISTS trg_confirmaciones_inmutables ON auditoria_confirmaciones;
CREATE TRIGGER trg_confirmaciones_inmutables BEFORE UPDATE OR DELETE ON auditoria_confirmaciones
    FOR EACH ROW EXECUTE FUNCTION fn_bloquear_auditoria();
DROP TRIGGER IF EXISTS trg_observaciones_inmutables ON auditoria_observaciones;
CREATE TRIGGER trg_observaciones_inmutables BEFORE UPDATE OR DELETE ON auditoria_observaciones
    FOR EACH ROW EXECUTE FUNCTION fn_bloquear_auditoria();
DROP TRIGGER IF EXISTS trg_confirmaciones_no_truncate ON auditoria_confirmaciones;
CREATE TRIGGER trg_confirmaciones_no_truncate BEFORE TRUNCATE ON auditoria_confirmaciones
    FOR EACH STATEMENT EXECUTE FUNCTION fn_bloquear_auditoria();
DROP TRIGGER IF EXISTS trg_observaciones_no_truncate ON auditoria_observaciones;
CREATE TRIGGER trg_observaciones_no_truncate BEFORE TRUNCATE ON auditoria_observaciones
    FOR EACH STATEMENT EXECUTE FUNCTION fn_bloquear_auditoria();
