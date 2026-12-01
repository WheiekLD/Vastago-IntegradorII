// Cliente de la API. El access token vive SOLO en memoria (no en localStorage → no robable por XSS persistente);
// el refresh token viaja en una cookie HttpOnly que JavaScript no puede leer.
let accessToken = null;
let onSessionLost = () => {};
export const setSessionLostHandler = (fn) => { onSessionLost = fn; };
const operationListeners = new Set();
export const observeOperations = (fn) => { operationListeners.add(fn); return () => operationListeners.delete(fn); };

function measured(path, opts, response, start) {
  if (path === "/auth/refresh" || path === "/auth/politica") return;
  const server = response.headers.get("Server-Timing")?.match(/app;dur=([\d.]+)/)?.[1];
  const operation = { path: path.split("?")[0], method: opts?.method || "GET", status: response.status,
    serverMs: server == null ? null : Number(server), totalMs: performance.now() - start,
    id: response.headers.get("X-Request-ID"), at: new Date() };
  operationListeners.forEach(fn => fn(operation));
}

async function raw(path, opts = {}) {
  const start = performance.now();
  const res = await fetch("/api" + path, {
    credentials: "same-origin",
    ...opts,
    headers: { ...(opts.body instanceof FormData ? {} : { "Content-Type": "application/json" }), "X-Requested-With": "vastago-web",
      ...(accessToken ? { Authorization: "Bearer " + accessToken } : {}), ...(opts.headers || {}) },
  });
  const body = await res.json().catch(() => ({}));
  measured(path, opts, res, start);
  return { res, body };
}

async function request(path, opts) {
  let { res, body } = await raw(path, opts);
  if (res.status === 401 && path !== "/auth/login" && path !== "/auth/refresh") {
    const ok = await refreshSession();
    if (ok) ({ res, body } = await raw(path, opts));
    else onSessionLost();
  }
  if (!res.ok) {
    const error = new Error(body.error || "Error " + res.status);
    error.status = res.status;
    throw error;
  }
  return body;
}

export async function refreshSession() {
  const { res, body } = await raw("/auth/refresh", { method: "POST" });
  if (!res.ok) { accessToken = null; return null; }
  accessToken = body.access_token;
  return body;
}

export async function login(email, password) {
  const body = await request("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
  accessToken = body.access_token;
  return body;
}
export async function logout() { try { await request("/auth/logout", { method: "POST" }); } finally { accessToken = null; } }

export function esperarAuditoria(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) { reject(new DOMException("Cancelado", "AbortError")); return; }
    const abort = () => { clearTimeout(timer); reject(new DOMException("Cancelado", "AbortError")); };
    const timer = setTimeout(() => { signal?.removeEventListener("abort", abort); resolve(); }, ms);
    signal?.addEventListener("abort", abort, { once: true });
  });
}

export async function medirAuditoria(tipo, signal) {
  const samples = [];
  const paths = tipo === "rendimiento" ? ["/inventario", "/auth/usuarios", "/productos"] : Array(5).fill("/health");
  for (const path of paths) {
    if (signal.aborted) throw new DOMException("Cancelado", "AbortError");
    const start = performance.now(), date = new Date().toISOString();
    if (tipo === "rendimiento") {
      let { res } = await raw(path, { signal });
      if (res.status === 401 && await refreshSession()) ({ res } = await raw(path, { signal }));
      if (!res.ok) throw new Error("No se pudo medir " + path + " (HTTP " + res.status + ")");
      samples.push({ id: res.headers.get("X-Request-ID"), total_ms: performance.now() - start });
    } else {
      const controller = new AbortController();
      const abort = () => controller.abort();
      signal.addEventListener("abort", abort, { once: true });
      const timer = setTimeout(abort, 5000);
      try {
        const response = await fetch("/api/health", { signal: controller.signal, cache: "no-store" });
        const body = await response.json().catch(() => ({}));
        samples.push({ http: response.status, correcta: response.status === 200 && body.status === "ok",
          fecha: date, total_ms: performance.now() - start });
      } catch (error) {
        if (signal.aborted) throw error;
        samples.push({ http: 0, correcta: false, fecha: date, total_ms: performance.now() - start });
      } finally { clearTimeout(timer); signal.removeEventListener("abort", abort); }
      if (samples.length < paths.length) await esperarAuditoria(200, signal);
    }
  }
  return samples;
}

async function descargarArchivoAuditoria(path, nombre) {
  const execute = () => fetch("/api" + path, { credentials: "same-origin", headers: { Authorization: "Bearer " + accessToken } });
  let response = await execute();
  if (response.status === 401) {
    if (await refreshSession()) response = await execute();
    else onSessionLost();
  }
  if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(body.error || "No se pudo descargar el archivo"); }
  const blob = await response.blob(), url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url; link.download = nombre;
  document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function descargarAuditoria(id, copia = false, formato = "json") {
  return descargarArchivoAuditoria("/auditorias/ejecuciones/" + encodeURIComponent(id) + (copia ? "/respaldo" : formato === "pdf" ? "/reporte.pdf" : "/reporte"),
    (copia ? "vastago-respaldo-" : "auditoria-") + id.slice(0, 8) + (copia ? ".zip" : "." + formato));
}

export function descargarEvidenciaAuditoria(id, file) {
  return descargarArchivoAuditoria("/auditorias/ejecuciones/" + encodeURIComponent(id) + "/evidencias/" + encodeURIComponent(file.id), file.nombre);
}

export async function descargarReporte(filtros, formato) {
  const path = "/reportes/exportar?" + new URLSearchParams({ ...filtros, formato });
  let start;
  const ejecutar = () => { start = performance.now(); return fetch("/api" + path, { credentials: "same-origin", headers: { Authorization: "Bearer " + accessToken } }); };
  let response = await ejecutar();
  if (response.status === 401) {
    if (await refreshSession()) response = await ejecutar();
    else onSessionLost();
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    measured(path, {}, response, start);
    throw new Error(body.error || "No se pudo descargar el reporte");
  }
  const blob = await response.blob(), url = URL.createObjectURL(blob);
  measured(path, {}, response, start);
  const link = document.createElement("a"); link.href = url; link.download = `vastago_${filtros.tipo}.${formato}`;
  document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const j = (o) => JSON.stringify(o);
export const api = {
  auditoriasCatalogo: (signal) => request("/auditorias", { signal }),
  iniciarAuditoria: (slug, solicitud_id, signal) => request("/auditorias/" + slug + "/ejecutar", { method: "POST", body: j({ solicitud_id }), signal }),
  ejecucionAuditoria: (id, signal) => request("/auditorias/ejecuciones/" + encodeURIComponent(id), { signal }),
  muestrasAuditoria: (id, tipo, muestras, signal) => request("/auditorias/ejecuciones/" + encodeURIComponent(id) + "/muestras", { method: "POST", body: j({ tipo, muestras }), signal }),
  historialAuditoria: (slug, signal) => request("/auditorias/" + slug + "/historial", { signal }),
  verificarRecuperacionAuditoria: id => request("/auditorias/ejecuciones/" + encodeURIComponent(id) + "/verificar-recuperacion", { method: "POST" }),
  adjuntarAuditoria: (id, control, archivo) => {
    const body = new FormData(); body.append("control", control); body.append("archivo", archivo);
    return request("/auditorias/ejecuciones/" + encodeURIComponent(id) + "/evidencias", { method: "POST", body });
  },
  confirmarAuditoria: (id, control, observacion, archivo_id) => request("/auditorias/ejecuciones/" + encodeURIComponent(id) + "/confirmar", { method: "POST", body: j({ control, observacion, archivo_id }) }),
  politica: () => request("/auth/politica"),
  solicitarRecuperacion: (email) => request("/auth/recuperacion/solicitar", { method: "POST", body: j({ email }) }),
  recuperarPassword: (datos) => request("/auth/recuperacion/restablecer", { method: "POST", body: j(datos) }),
  contactoRecuperacion: () => request("/auth/recuperacion/contacto"),
  configurarRecuperacion: (datos) => request("/auth/recuperacion/contacto", { method: "POST", body: j(datos) }),
  verificarRecuperacion: (datos) => request("/auth/recuperacion/verificar", { method: "POST", body: j(datos) }),
  kpis: () => request("/kpis"), alertas: () => request("/alertas"),
  dashboard: (mes) => request("/dashboard?" + new URLSearchParams({ mes })),
  inventario: () => request("/inventario"),
  movimiento: (id, datos) => request(`/inventario/${id}/movimientos`, { method: "POST", body: j(datos) }),
  historial: (id) => request(`/inventario/${id}/movimientos`),
  lotesInsumo: (id) => request(`/inventario/${id}/lotes`),
  productos: () => request("/productos"), bom: (id) => request(`/productos/${id}/bom`), ruta: (id) => request(`/productos/${id}/ruta`),
  centros: () => request("/centros"), equipos: () => request("/equipos"), responsables: () => request("/responsables"),
  ordenes: () => request("/produccion"), orden: (id) => request(`/produccion/${id}`),
  crearOrden: (producto_id, cantidad, centro_id) => request("/produccion", { method: "POST", body: j({ producto_id, cantidad, centro_id }) }),
  iniciarEtapa: (oid, seq, datos) => request(`/produccion/${oid}/etapas/${seq}/iniciar`, { method: "POST", body: j(datos) }),
  consumir: (oid, seq, datos) => request(`/produccion/${oid}/etapas/${seq}/consumos`, { method: "POST", body: j(datos) }),
  finalizarEtapa: (oid, seq, datos) => request(`/produccion/${oid}/etapas/${seq}/finalizar`, { method: "POST", body: j(datos) }),
  productoTerminado: () => request("/producto-terminado"),
  movimientosPT: (id) => request(`/lotes-pt/${id}/movimientos`),
  despachar: (id, datos) => request(`/lotes-pt/${id}/despachos`, { method: "POST", body: j(datos) }),
  buscarLote: (q) => request("/trazabilidad/buscar?q=" + encodeURIComponent(q)),
  trazaPT: (codigo) => request("/trazabilidad/lote-pt/" + encodeURIComponent(codigo)),
  trazaInsumo: (codigo) => request("/trazabilidad/lote-insumo/" + encodeURIComponent(codigo)),
  forecast: () => request("/forecast"),
  historico: () => request("/analitica/historico"),
  preguntar: (pregunta) => request("/asistente/preguntar", { method: "POST", body: j({ pregunta }) }),
  sugerenciasAsistente: () => request("/asistente/sugerencias"),
  usuarios: () => request("/auth/usuarios"),
  crearUsuario: (u) => request("/auth/usuarios", { method: "POST", body: j(u) }),
  estadoUsuario: (id, activo) => request(`/auth/usuarios/${id}`, { method: "PATCH", body: j({ activo }) }),
  editarUsuario: (id, datos) => request(`/auth/usuarios/${id}`, { method: "PUT", body: j(datos) }),
  restablecerPassword: (id, nueva) => request(`/auth/usuarios/${id}/password`, { method: "POST", body: j({ nueva }) }),
  cambiarPassword: (actual, nueva) => request("/auth/password", { method: "POST", body: j({ actual, nueva }) }),
  reportes: (filtros) => request("/reportes?" + new URLSearchParams(filtros)),
  correo: () => request("/correo"),
  configurarCorreo: (datos) => request("/correo/configuracion", { method: "PUT", body: j(datos) }),
  enviarCorreo: () => request("/correo/enviar", { method: "POST" }),
  reintentarCorreo: (id) => request(`/correo/${id}/reintentar`, { method: "POST" }),
  auditoria: () => request("/auth/auditoria"),
};
