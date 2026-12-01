-- Contador compartido entre workers para proteger el inicio de sesión.
CREATE TABLE IF NOT EXISTS auth_limites (
    clave CHAR(64) NOT NULL,
    ventana TIMESTAMPTZ NOT NULL,
    intentos INTEGER NOT NULL CHECK (intentos > 0),
    PRIMARY KEY (clave, ventana)
);
CREATE INDEX IF NOT EXISTS ix_auth_limites_ventana ON auth_limites(ventana);
