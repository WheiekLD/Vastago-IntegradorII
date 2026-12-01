CREATE TABLE IF NOT EXISTS sistema_despliegues (
    id BIGSERIAL PRIMARY KEY,
    revision CHAR(64) NOT NULL,
    commit_git VARCHAR(80),
    responsable VARCHAR(120) NOT NULL,
    configuracion JSONB NOT NULL,
    registrado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sistema_observaciones (
    id BIGSERIAL PRIMARY KEY,
    servicio VARCHAR(200) NOT NULL,
    disponible BOOLEAN NOT NULL,
    duracion_ms NUMERIC NOT NULL CHECK (duracion_ms >= 0),
    http INTEGER,
    registrada_en TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sistema_respaldos (
    id UUID PRIMARY KEY,
    nombre VARCHAR(150) NOT NULL,
    sha256 CHAR(64) NOT NULL,
    bytes BIGINT NOT NULL CHECK (bytes > 0),
    responsable VARCHAR(120) NOT NULL,
    estado VARCHAR(20) NOT NULL DEFAULT 'Creado' CHECK (estado IN ('Creado','Restaurado')),
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    restaurado_en TIMESTAMPTZ
);
