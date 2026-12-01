from .base import BaseRepository


class UsuarioRepository(BaseRepository):
    tabla = "usuarios"

    def find_by_email(self, email, bloquear=False):
        if bloquear:
            return self._run(
                "SELECT u.*, r.nombre AS rol FROM usuarios u JOIN roles r ON r.id = u.rol_id "
                "WHERE lower(u.email) = lower(%s) FOR UPDATE OF u", (email,), one=True)
        return self._run(
            "SELECT u.*, r.nombre AS rol FROM usuarios u JOIN roles r ON r.id = u.rol_id "
            "WHERE lower(u.email) = lower(%s)", (email,), one=True)

    def get_con_rol(self, id_):
        return self._run(
            "SELECT u.id, u.nombre, u.email, u.activo, u.ultimo_acceso, u.telefono_cifrado, u.token_version, r.nombre AS rol "
            "FROM usuarios u JOIN roles r ON r.id = u.rol_id WHERE u.id = %s", (id_,), one=True)

    def listar(self):
        return self._run(
            "SELECT u.id, u.nombre, u.email, u.activo, u.ultimo_acceso, u.telefono_cifrado, r.nombre AS rol "
            "FROM usuarios u JOIN roles r ON r.id = u.rol_id ORDER BY u.id")

    def crear(self, nombre, email, password_hash, rol, telefono_cifrado=None):
        return self._run(
            "INSERT INTO usuarios (nombre, email, password_hash, rol_id, telefono_cifrado) "
            "SELECT %s, %s, %s, r.id, %s FROM roles r WHERE r.nombre = %s "
            "RETURNING id, nombre, email", (nombre, email, password_hash, telefono_cifrado, rol), one=True)

    def registrar_fallo(self, id_, max_intentos, minutos_bloqueo):
        return self._run(
            "UPDATE usuarios SET intentos_fallidos = CASE WHEN bloqueado_hasta<=now() THEN 1 ELSE intentos_fallidos+1 END, "
            "bloqueado_hasta = CASE WHEN (CASE WHEN bloqueado_hasta<=now() THEN 1 ELSE intentos_fallidos+1 END) >= %s "
            "THEN now() + (%s || ' minutes')::interval ELSE NULL END "
            "WHERE id = %s RETURNING intentos_fallidos, bloqueado_hasta",
            (max_intentos, str(minutos_bloqueo), id_), one=True)

    def registrar_acceso(self, id_):
        self._run("UPDATE usuarios SET intentos_fallidos = 0, bloqueado_hasta = NULL, ultimo_acceso = now() "
                  "WHERE id = %s", (id_,))

    def cambiar_estado(self, id_, activo):
        return self._run("UPDATE usuarios SET activo = %s, token_version=token_version+1 WHERE id = %s RETURNING id, activo", (activo, id_), one=True)

    def bloquear_administracion(self):
        self._run("SELECT pg_advisory_xact_lock(730202604)")

    def contar_administradores(self):
        return self._run("SELECT count(*) AS n FROM usuarios u JOIN roles r ON r.id=u.rol_id "
                         "WHERE u.activo AND r.nombre='Administrador'", one=True)["n"]

    def editar(self, id_, nombre, email, rol, telefono):
        return self._run("UPDATE usuarios SET nombre=%s,email=%s,rol_id=(SELECT id FROM roles WHERE nombre=%s), "
                         "telefono_cifrado=%s,token_version=token_version+1 WHERE id=%s RETURNING id,nombre,email",
                         (nombre, email, rol, telefono, id_), one=True)

    def cambiar_password(self, id_, password_hash):
        return self._run("UPDATE usuarios SET password_hash=%s,token_version=token_version+1, "
                         "intentos_fallidos=0,bloqueado_hasta=NULL WHERE id=%s RETURNING id", (password_hash,id_), one=True)

    def password_actual(self, id_):
        return self._run("SELECT password_hash FROM usuarios WHERE id=%s FOR UPDATE", (id_,), one=True)


class SesionRepository(BaseRepository):
    tabla = "sesiones"

    def crear(self, usuario_id, token_hash, expira_en, ip, user_agent):
        self._run("INSERT INTO sesiones (usuario_id, token_hash, expira_en, ip, user_agent) "
                  "VALUES (%s,%s,%s,%s,%s)", (usuario_id, token_hash, expira_en, ip, (user_agent or "")[:200]))

    def buscar_valida(self, token_hash):
        return self._run("SELECT * FROM sesiones WHERE token_hash = %s AND NOT revocada AND expira_en > now()",
                         (token_hash,), one=True)

    def bloquear_para_rotar(self, token_hash):
        # El mismo bloqueo de usuario que toma el cambio de contraseña evita
        # que una rotación concurrente cree una sesión después de revocarlas.
        self._run("SELECT id FROM usuarios WHERE id=(SELECT usuario_id FROM sesiones WHERE token_hash=%s) FOR UPDATE",
                  (token_hash,))
        return self._run("SELECT * FROM sesiones WHERE token_hash=%s FOR UPDATE", (token_hash,), one=True)

    def revocar(self, token_hash):
        self._run("UPDATE sesiones SET revocada = TRUE WHERE token_hash = %s", (token_hash,))

    def revocar_todas(self, usuario_id):
        self._run("UPDATE sesiones SET revocada = TRUE WHERE usuario_id = %s AND NOT revocada", (usuario_id,))
