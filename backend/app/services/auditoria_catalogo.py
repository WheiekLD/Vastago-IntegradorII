"""Los diez apartados pedidos en clase; las rutas son estables y de administración."""
CATALOGO = [
    {"slug": "login", "titulo": "Contraseñas y permisos", "descripcion": "Control de accesos, bloqueo y recuperación de cuentas."},
    {"slug": "seguridad", "titulo": "Seguridad", "descripcion": "HTTPS, sesiones, cifrado y configuración de protección."},
    {"slug": "base-datos", "titulo": "Base de datos", "descripcion": "Duplicados, campos obligatorios y relaciones entre registros."},
    {"slug": "logs", "titulo": "Logs y actividad", "descripcion": "Ingresos, operaciones y actividad que requiere revisión."},
    {"slug": "cambios", "titulo": "Cambios", "descripcion": "Responsables, fechas y valores anteriores y nuevos."},
    {"slug": "integridad", "titulo": "Integridad de datos y CRUD", "descripcion": "Crear, consultar, actualizar y dar de baja una cuenta de prueba."},
    {"slug": "cumplimiento", "titulo": "Cumplimiento ISO/IEC 27001:2022", "descripcion": "Prácticas del sistema, evidencias y revisión manual."},
    {"slug": "rendimiento", "titulo": "Rendimiento", "descripcion": "Tiempos de consultas y operaciones del sistema."},
    {"slug": "disponibilidad", "titulo": "Disponibilidad", "descripcion": "Respuesta del servicio y de la base de datos."},
    {"slug": "respaldo", "titulo": "Respaldo y recuperación", "descripcion": "Copia cifrada, integridad del archivo y restauración."},
]
POR_SLUG = {item["slug"]: item for item in CATALOGO}
GUIAS = {
    "login": ["Revisa las respuestas por rol: el portal debe quedar reservado al administrador.", "Configura y verifica tu correo; solicita el código y conserva una captura del mensaje recibido.", "Copia el enlace de esta ejecución. Completa «Olvidé mi contraseña» desde otra sesión, vuelve a ingresar y contrasta la recuperación aquí."],
    "seguridad": ["Comprueba cabeceras, sesiones y permisos de la conexión de base de datos.", "En Render, verifica nuevamente el certificado HTTPS y la cookie segura.", "Explica cualquier hallazgo o control pendiente; esta revisión no es un escaneo exhaustivo."],
    "base-datos": ["Muestra los duplicados, campos obligatorios y relaciones revisadas.", "Relaciona los conteos con la muestra de datos y las restricciones de la base.", "Si aparece un hallazgo, investígalo antes de corregir datos; el auditor no los elimina."],
    "logs": ["Identifica el nombre, la fecha, el origen y el resultado de una operación.", "Revisa las concentraciones de fallos y distingue las cuentas de prueba.", "Si hay actividad señalada, adjunta la evidencia de su revisión y explica su causa."],
    "cambios": ["Ejecuta primero Integridad y CRUD para generar un cambio de prueba identificable.", "Compara el responsable, momento y valor anterior y nuevo del mismo registro.", "Contrasta la revisión del programa con GitHub y Render y adjunta esa evidencia."],
    "integridad": ["Muestra las cuatro operaciones ejecutadas sobre la cuenta temporal.", "Revisa la consistencia de stock, lotes y consumos.", "La baja es lógica: la cuenta queda inactiva y conserva el historial."],
    "cumplimiento": ["Ejecuta primero las otras auditorías y luego repite esta evaluación para reunir sus evidencias.", "Relaciona cada práctica con la ejecución referenciada y adjunta el alcance, riesgos y procedimientos del equipo.", "Presenta las limitaciones: esta matriz no acredita una certificación ISO."],
    "rendimiento": ["Compara el tiempo de servidor con el tiempo total observado por el navegador.", "Muestra también los tiempos de crear, consultar, editar y dar de baja la cuenta temporal.", "Revisa las operaciones más lentas; estas muestras no sustituyen una prueba de carga."],
    "disponibilidad": ["Muestra las cinco respuestas obtenidas desde el navegador.", "Explica la ventana de muestreo y el estado de la base de datos.", "La disponibilidad mensual exige un monitor externo e historial suficiente."],
    "respaldo": ["Genera y descarga la copia cifrada; conserva la clave de cifrado por separado.", "Configura un destino independiente vacío para la restauración de prueba; se revierte al terminar.", "Muestra las tablas comparadas y adjunta evidencia de que guardaste la copia fuera de Render."],
}
for item in CATALOGO:
    item["guion"] = GUIAS[item["slug"]]


def control(id_, nombre, correcto=None, detalle="", manual=False):
    return {"id": id_, "nombre": nombre,
            "estado": "Cumple" if correcto is True else "Hallazgo" if correcto is False else "Pendiente",
            "detalle": detalle, "manual": manual}


def resultado(controles, visual=None, indicadores=None, notas=None, metodo=None):
    return {"comprobaciones": controles, "visual": visual or {}, "indicadores": indicadores or [],
            "notas": notas or [], "metodo": metodo or "Consulta de la aplicación y de la base de datos de este servicio."}


def estado(controles):
    if any(c["estado"] == "Hallazgo" for c in controles):
        return "Hallazgo"
    if any(c["estado"] == "Pendiente" for c in controles):
        return "Pendiente"
    return "Cumple"
