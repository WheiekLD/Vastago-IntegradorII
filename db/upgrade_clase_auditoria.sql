-- Evidencias solicitadas en clase: identidad, valores antes/después y recuperación autónoma.
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS correo_recuperacion VARCHAR(120);
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS recuperacion_verificada_en TIMESTAMPTZ;
ALTER TABLE auditoria ADD COLUMN IF NOT EXISTS actor_nombre VARCHAR(100);

CREATE TABLE IF NOT EXISTS recuperacion_solicitudes (
    id UUID PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    proposito VARCHAR(20) NOT NULL CHECK (proposito IN ('verificacion','recuperacion')),
    destino VARCHAR(120) NOT NULL,
    codigo_hash CHAR(64) NOT NULL,
    version_usuario INTEGER NOT NULL,
    intentos INTEGER NOT NULL DEFAULT 0 CHECK (intentos BETWEEN 0 AND 5),
    expira_en TIMESTAMPTZ NOT NULL,
    usado_en TIMESTAMPTZ,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_recuperacion_usuario ON recuperacion_solicitudes(usuario_id,proposito);

ALTER TABLE correo_envios DROP CONSTRAINT IF EXISTS correo_envios_origen_check;
ALTER TABLE correo_envios ADD CONSTRAINT correo_envios_origen_check
    CHECK (origen IN ('manual','diario','stock','verificacion','recuperacion'));
ALTER TABLE correo_envios ADD COLUMN IF NOT EXISTS contenido_cifrado BYTEA;
ALTER TABLE correo_envios ADD COLUMN IF NOT EXISTS caduca_en TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS mediciones_operaciones (
    id UUID PRIMARY KEY,
    usuario_id INTEGER,
    actor_nombre VARCHAR(100),
    metodo VARCHAR(10) NOT NULL,
    ruta VARCHAR(160) NOT NULL,
    http SMALLINT NOT NULL,
    duracion_ms NUMERIC(14,3) NOT NULL CHECK (duracion_ms >= 0),
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_mediciones_fecha ON mediciones_operaciones(creado_en);

-- Los campos obligatorios tampoco aceptan espacios ni nulos de forma indirecta.
DO $$
DECLARE spec record;
BEGIN
    FOR spec IN SELECT * FROM (VALUES
        ('usuarios','ck_usuario_nombre_obligatorio','length(btrim(nombre)) > 0'),
        ('insumos','ck_insumo_textos_obligatorios','length(btrim(nombre)) > 0 AND length(btrim(unidad)) > 0'),
        ('productos','ck_producto_textos_obligatorios','length(btrim(nombre)) > 0 AND length(btrim(codigo)) > 0 AND length(btrim(unidad)) > 0'),
        ('equipos','ck_equipo_textos_obligatorios','length(btrim(nombre)) > 0 AND length(btrim(codigo)) > 0 AND length(btrim(tipo)) > 0'),
        ('productos','ck_centro_completo','NOT lleva_centro OR (centro_por_unidad IS NOT NULL AND centro_por_unidad > 0 AND centro_etapa IS NOT NULL AND centro_etapa > 0)')
    ) AS checks(tabla,nombre,expresion)
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid=spec.tabla::regclass AND conname=spec.nombre) THEN
            EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I CHECK (%s) NOT VALID',spec.tabla,spec.nombre,spec.expresion);
        END IF;
        EXECUTE format('ALTER TABLE %I VALIDATE CONSTRAINT %I',spec.tabla,spec.nombre);
    END LOOP;
END;
$$;

-- Lista explícita de valores de negocio; nunca se copian contraseñas, tokens,
-- teléfonos cifrados, códigos de recuperación ni claves de configuración.
CREATE OR REPLACE FUNCTION fn_auditar_cambio_datos() RETURNS trigger AS $$
DECLARE
    anterior jsonb;
    posterior jsonb;
    fila jsonb;
    campos jsonb;
    cambios jsonb;
    actor integer;
    nombre_actor text;
    ip_actor text;
BEGIN
    anterior := CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) ELSE '{}'::jsonb END;
    posterior := CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) ELSE '{}'::jsonb END;
    fila := CASE WHEN TG_OP = 'DELETE' THEN anterior ELSE posterior END;
    SELECT coalesce(jsonb_agg(campo ORDER BY campo), '[]'::jsonb) INTO campos
    FROM jsonb_object_keys(anterior || posterior) AS claves(campo)
    WHERE anterior -> campo IS DISTINCT FROM posterior -> campo;
    SELECT coalesce(jsonb_object_agg(campo, jsonb_build_object(
        'antes', anterior -> campo, 'despues', posterior -> campo)), '{}'::jsonb)
    INTO cambios FROM jsonb_array_elements_text(campos) AS claves(campo)
    WHERE campo = ANY (ARRAY[
        'nombre','email','activo','rol_id','estado','cantidad','stock_actual','stock_minimo',
        'costo_unitario','producto_id','centro_insumo_id','fecha_inicio','fecha_fin',
        'responsable_id','equipo_id','merma_kg','cantidad_producida','secuencia','unidad',
        'categoria','fecha_vencimiento','cantidad_disponible','tipo','lote_insumo_id',
        'insumo_id','destinatario','habilitado','hora','alertas_inmediatas','precio',
        'dias_vida_util','inicio','fin','cantidad_por_unidad','horas_estandar'
    ]);
    SELECT id,nombre INTO actor,nombre_actor FROM usuarios
    WHERE id = nullif(current_setting('app.actor_id', true), '')::integer;
    IF actor IS NOT NULL THEN
        nombre_actor := coalesce(nullif(current_setting('app.actor_nombre', true), ''),nombre_actor);
    END IF;
    ip_actor := left(nullif(current_setting('app.actor_ip', true), ''), 45);
    INSERT INTO auditoria(usuario_id,actor_nombre,accion,entidad,detalle,ip)
    VALUES (actor,nombre_actor,'DATOS_' || TG_OP,TG_TABLE_NAME,
        jsonb_build_object('usuario_bd',current_user,'operacion',TG_OP,'campos',campos,
            'cambios',cambios,'clave',jsonb_strip_nulls(jsonb_build_object(
                'id',fila -> 'id','codigo',fila -> 'codigo',
                'producto_id',fila -> 'producto_id','insumo_id',fila -> 'insumo_id'
            ))),ip_actor);
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
