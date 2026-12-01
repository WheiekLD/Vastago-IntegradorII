-- Defensas de integridad y trazabilidad aditivas para las operaciones de planta.
CREATE UNIQUE INDEX IF NOT EXISTS uq_lotes_insumo_id_insumo ON lotes_insumo(id, insumo_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_consumo_movimiento ON etapa_consumos(movimiento_id)
    WHERE movimiento_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_equipo_etapa_en_curso ON orden_etapas(equipo_id)
    WHERE estado = 'En curso';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'movimientos_inventario'::regclass AND conname = 'fk_movimiento_lote_insumo') THEN
        ALTER TABLE movimientos_inventario ADD CONSTRAINT fk_movimiento_lote_insumo
            FOREIGN KEY(lote_insumo_id, insumo_id) REFERENCES lotes_insumo(id, insumo_id) NOT VALID;
    END IF;
    ALTER TABLE movimientos_inventario VALIDATE CONSTRAINT fk_movimiento_lote_insumo;
END;
$$;

-- El saldo agregado debe cuadrar al confirmar la transacción completa.
CREATE OR REPLACE FUNCTION fn_comprobar_saldo_insumo() RETURNS trigger AS $$
DECLARE
    identificador integer;
    saldo numeric;
    lotes numeric;
BEGIN
    IF TG_TABLE_NAME = 'insumos' THEN
        identificador := NEW.id;
    ELSE
        identificador := NEW.insumo_id;
    END IF;
    SELECT stock_actual INTO saldo FROM insumos WHERE id = identificador FOR UPDATE;
    SELECT coalesce(sum(cantidad_disponible), 0) INTO lotes
    FROM lotes_insumo WHERE insumo_id = identificador;
    IF saldo IS DISTINCT FROM lotes THEN
        RAISE EXCEPTION 'El saldo del insumo debe coincidir con sus lotes' USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME = 'lotes_insumo' AND TG_OP = 'UPDATE' THEN
        IF OLD.insumo_id <> NEW.insumo_id THEN
            SELECT stock_actual INTO saldo FROM insumos WHERE id = OLD.insumo_id FOR UPDATE;
            SELECT coalesce(sum(cantidad_disponible), 0) INTO lotes
            FROM lotes_insumo WHERE insumo_id = OLD.insumo_id;
            IF saldo IS DISTINCT FROM lotes THEN
                RAISE EXCEPTION 'El saldo del insumo anterior debe coincidir con sus lotes' USING ERRCODE = '23514';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_saldo_insumo ON insumos;
CREATE CONSTRAINT TRIGGER trg_saldo_insumo AFTER INSERT OR UPDATE ON insumos
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_comprobar_saldo_insumo();
DROP TRIGGER IF EXISTS trg_saldo_lotes ON lotes_insumo;
CREATE CONSTRAINT TRIGGER trg_saldo_lotes AFTER INSERT OR UPDATE ON lotes_insumo
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_comprobar_saldo_insumo();

CREATE OR REPLACE FUNCTION fn_comprobar_saldo_pt() RETURNS trigger AS $$
DECLARE saldo integer; movimientos bigint;
BEGIN
    SELECT cantidad_disponible INTO saldo FROM lotes_pt WHERE id = NEW.id;
    SELECT coalesce(sum(CASE WHEN tipo = 'INGRESO' THEN cantidad ELSE -cantidad END), 0)
    INTO movimientos FROM movimientos_pt WHERE lote_pt_id = NEW.id;
    IF saldo IS DISTINCT FROM movimientos THEN
        RAISE EXCEPTION 'El saldo del producto terminado debe coincidir con sus movimientos' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_saldo_pt ON lotes_pt;
CREATE CONSTRAINT TRIGGER trg_saldo_pt AFTER INSERT OR UPDATE ON lotes_pt
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_comprobar_saldo_pt();

CREATE OR REPLACE FUNCTION fn_validar_consumo_movimiento() RETURNS trigger AS $$
BEGIN
    IF NEW.movimiento_id IS NULL OR NOT EXISTS (
        SELECT 1 FROM movimientos_inventario m JOIN orden_etapas e ON e.orden_id = m.orden_id
        WHERE m.id = NEW.movimiento_id AND e.id = NEW.orden_etapa_id
          AND m.tipo = 'SALIDA' AND m.lote_insumo_id = NEW.lote_insumo_id
          AND m.cantidad = NEW.cantidad AND m.usuario_id = NEW.registrado_por
    ) THEN
        RAISE EXCEPTION 'El consumo debe corresponder a su movimiento de salida, etapa y lote'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_consumo_movimiento_coherente ON etapa_consumos;
CREATE TRIGGER trg_consumo_movimiento_coherente BEFORE INSERT OR UPDATE ON etapa_consumos
    FOR EACH ROW EXECUTE FUNCTION fn_validar_consumo_movimiento();

-- Cambiar cantidades o borrar un movimiento sin revertir su efecto rompería el stock.
-- Las correcciones se registran mediante nuevos movimientos compensatorios.
CREATE OR REPLACE FUNCTION fn_proteger_movimiento() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Los movimientos contabilizados no se eliminan ni se cambian; registre una compensación'
        USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_movimiento_contabilizado ON movimientos_inventario;
CREATE TRIGGER trg_movimiento_contabilizado
    BEFORE DELETE OR UPDATE OF insumo_id, lote_insumo_id, tipo, cantidad, orden_id, usuario_id
    ON movimientos_inventario FOR EACH ROW EXECUTE FUNCTION fn_proteger_movimiento();
DROP TRIGGER IF EXISTS trg_movimiento_pt_contabilizado ON movimientos_pt;
CREATE TRIGGER trg_movimiento_pt_contabilizado
    BEFORE DELETE OR UPDATE OF lote_pt_id, tipo, cantidad, usuario_id
    ON movimientos_pt FOR EACH ROW EXECUTE FUNCTION fn_proteger_movimiento();
DROP TRIGGER IF EXISTS trg_movimiento_no_truncate ON movimientos_inventario;
CREATE TRIGGER trg_movimiento_no_truncate BEFORE TRUNCATE ON movimientos_inventario
    FOR EACH STATEMENT EXECUTE FUNCTION fn_proteger_movimiento();
DROP TRIGGER IF EXISTS trg_movimiento_pt_no_truncate ON movimientos_pt;
CREATE TRIGGER trg_movimiento_pt_no_truncate BEFORE TRUNCATE ON movimientos_pt
    FOR EACH STATEMENT EXECUTE FUNCTION fn_proteger_movimiento();
DROP TRIGGER IF EXISTS trg_auditoria_no_truncate ON auditoria;
CREATE TRIGGER trg_auditoria_no_truncate BEFORE TRUNCATE ON auditoria
    FOR EACH STATEMENT EXECUTE FUNCTION fn_bloquear_auditoria();

-- Un CHECK de positividad por sí solo admite NaN en NUMERIC de PostgreSQL.
DO $$
DECLARE spec record;
BEGIN
    FOR spec IN SELECT * FROM (VALUES
        ('insumos', 'ck_insumos_numeros_finitos', 'stock_actual <> ''NaN''::numeric AND stock_minimo <> ''NaN''::numeric AND costo_unitario <> ''NaN''::numeric'),
        ('lotes_insumo', 'ck_lotes_numeros_finitos', 'cantidad_disponible <> ''NaN''::numeric'),
        ('movimientos_inventario', 'ck_movimiento_cantidad_finita', 'cantidad <> ''NaN''::numeric'),
        ('etapa_consumos', 'ck_consumo_cantidad_finita', 'cantidad <> ''NaN''::numeric'),
        ('orden_etapas', 'ck_etapa_numeros_finitos', 'merma_kg <> ''NaN''::numeric AND horas_estandar <> ''NaN''::numeric'),
        ('bom', 'ck_bom_cantidad_finita', 'cantidad_por_unidad <> ''NaN''::numeric')
    ) AS checks(tabla, nombre, expresion)
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = spec.tabla::regclass AND conname = spec.nombre) THEN
            EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I CHECK (%s) NOT VALID', spec.tabla, spec.nombre, spec.expresion);
        END IF;
        EXECUTE format('ALTER TABLE %I VALIDATE CONSTRAINT %I', spec.tabla, spec.nombre);
    END LOOP;
END;
$$;

-- Se conserva la identidad de aplicación y de base de datos sin copiar secretos ni valores del registro.
CREATE OR REPLACE FUNCTION fn_auditar_cambio_datos() RETURNS trigger AS $$
DECLARE
    anterior jsonb;
    posterior jsonb;
    fila jsonb;
    campos jsonb;
    actor integer;
    ip_actor text;
BEGIN
    anterior := CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) ELSE '{}'::jsonb END;
    posterior := CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) ELSE '{}'::jsonb END;
    fila := CASE WHEN TG_OP = 'DELETE' THEN anterior ELSE posterior END;
    SELECT coalesce(jsonb_agg(campo ORDER BY campo), '[]'::jsonb) INTO campos
    FROM jsonb_object_keys(anterior || posterior) AS claves(campo)
    WHERE anterior -> campo IS DISTINCT FROM posterior -> campo;
    SELECT id INTO actor FROM usuarios
    WHERE id = nullif(current_setting('app.actor_id', true), '')::integer;
    ip_actor := left(nullif(current_setting('app.actor_ip', true), ''), 45);
    INSERT INTO auditoria(usuario_id, accion, entidad, detalle, ip)
    VALUES (actor, 'DATOS_' || TG_OP, TG_TABLE_NAME,
        jsonb_build_object(
            'usuario_bd', current_user,
            'operacion', TG_OP,
            'campos', campos,
            'clave', jsonb_strip_nulls(jsonb_build_object(
                'id', fila -> 'id', 'codigo', fila -> 'codigo',
                'producto_id', fila -> 'producto_id', 'insumo_id', fila -> 'insumo_id'
            ))
        ), ip_actor);
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE tabla text;
BEGIN
    FOREACH tabla IN ARRAY ARRAY[
        'usuarios', 'roles', 'insumos', 'productos', 'lotes_insumo',
        'ordenes_produccion', 'orden_etapas', 'etapa_consumos', 'bom', 'ruta_etapas',
        'equipos', 'movimientos_inventario', 'lotes_pt', 'movimientos_pt', 'correo_config'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_cambios_datos ON %I', tabla);
        EXECUTE format('CREATE TRIGGER trg_cambios_datos AFTER INSERT OR UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION fn_auditar_cambio_datos()', tabla);
    END LOOP;
END;
$$;
