import React, { useEffect, useState } from "react";
import { observeOperations } from "../api.js";

const MODULOS = [["/auth/", "cuenta y accesos"], ["/inventario", "inventario"], ["/produccion", "producción"],
  ["/dashboard", "dashboard"], ["/reportes", "reportes"], ["/correo", "correo"], ["/asistente", "asistente"],
  ["/trazabilidad", "trazabilidad"], ["/producto-terminado", "producto terminado"], ["/lotes-pt", "producto terminado"]];

function nombre(op) {
  const modulo = MODULOS.find(([prefix]) => op.path.startsWith(prefix))?.[1] || "datos del sistema";
  const accion = op.method === "GET" ? "consultar" : op.method === "POST" ? "registrar" : "actualizar";
  return `${accion} ${modulo}`;
}

export default function TiempoOperacion() {
  const [operacion, setOperacion] = useState(null);
  const [cambio, setCambio] = useState(null);
  useEffect(() => observeOperations(op => { setOperacion(op); if (op.method !== "GET") setCambio(op); }), []);
  if (!operacion) return null;
  return <aside className="operation-time" aria-label="Medición de la última operación">
    <strong>Última operación: {nombre(operacion)}</strong>
    <span>Servidor: {operacion.serverMs == null ? "sin medición" : `${operacion.serverMs.toFixed(1)} ms`} · Total hasta el navegador: {operacion.totalMs.toFixed(1)} ms · HTTP {operacion.status}</span>
    <small>{operacion.at.toLocaleTimeString("es-PE")} · {operacion.id && `Referencia: ${operacion.id}`} · El total incluye la comunicación; servidor mide el procesamiento de la petición.</small>
    {cambio && cambio.id !== operacion.id && <small>Última acción enviada: {nombre(cambio)} · Servidor: {cambio.serverMs == null ? "sin medición" : `${cambio.serverMs.toFixed(1)} ms`} · Total: {cambio.totalMs.toFixed(1)} ms · HTTP {cambio.status} · Referencia: {cambio.id}</small>}
  </aside>;
}
