import React, { useEffect, useRef, useState } from "react";
import { api, descargarAuditoria, descargarEvidenciaAuditoria, esperarAuditoria, medirAuditoria } from "../api.js";
import { ContactoRecuperacion } from "./Recuperacion.jsx";
import "../audit.css";

const fecha = value => value ? new Date(value).toLocaleString("es-PE", { timeZone: "America/Lima" }) : "—";
const valor = value => value == null ? "Sin valor" : typeof value === "object" ? JSON.stringify(value) : String(value);
const milisegundos = value => Number(value || 0).toLocaleString("es-PE", { maximumFractionDigits: 1 }) + " ms";
const claseResultado = value => ["Cumple", "Permitido", "Correcto", "Verificado", "Coincidente"].includes(value)
  ? "audit-pass" : ["Hallazgo", "Fallida", "Denegado", "Fallido o denegado", "Revisar", "Diferente"].includes(value) ? "audit-fail" : "audit-pending";
const claseConteo = value => typeof value !== "number" || !Number.isFinite(value) ? "audit-pending" : value === 0 ? "audit-pass" : "audit-fail";

function RespuestaHttp({ code }) {
  const clase = typeof code !== "number" ? "audit-pending" : code >= 200 && code < 400 ? "audit-pass" : code === 0 || code >= 400 ? "audit-fail" : "audit-pending";
  return <span className={clase}>{code === 0 ? "Sin respuesta HTTP" : code == null ? "HTTP no medido" : "HTTP " + code}</span>;
}

function Indicador({ stat }) {
  let clase = "";
  if (["Hallazgos", "Duplicados", "Datos obligatorios inválidos", "Referencias inexistentes", "Diferencias de stock"].includes(stat.etiqueta)) clase = claseConteo(stat.valor);
  if (["Pendientes", "Agrupaciones para revisar"].includes(stat.etiqueta)) clase = stat.valor > 0 ? "audit-pending" : claseConteo(stat.valor);
  if (stat.etiqueta === "Comprobaciones conformes") clase = stat.valor > 0 ? "audit-pass" : "audit-pending";
  if (["Sondeos correctos", "Pasos CRUD correctos", "Tablas verificadas"].includes(stat.etiqueta)) {
    const ratio = String(stat.valor).match(/^(\d+)\s*\/\s*(\d+)$/);
    clase = !ratio || Number(ratio[2]) === 0 ? "audit-pending" : ratio[1] === ratio[2] ? "audit-pass" : "audit-fail";
  }
  return <div><strong className={clase}>{stat.valor}</strong><span>{stat.etiqueta}</span></div>;
}

function Estado({ value }) {
  const clase = value === "Cumple" ? "ok" : value === "Hallazgo" || value === "Fallida" ? "bad" : "pending";
  return <span className={"audit-status " + clase}>{value}</span>;
}

function Tabla({ headers, children, wide = false, label = "Evidencias de auditoría" }) {
  return <div className="audit-table-scroll" role="region" aria-label={label} tabIndex={wide ? 0 : undefined}>
    <table className={"audit-results-table" + (wide ? " wide" : "")}><thead><tr>{headers.map(h => <th key={h} scope="col">{h}</th>)}</tr></thead><tbody>{children}</tbody></table>
  </div>;
}

function EvidenciaVisual({ slug, data }) {
  if (slug === "login") return <>
    <h2>Permisos comprobados por perfil</h2>
    {data.matriz?.length ? <Tabla wide label="Permisos de consulta por perfil y respuesta de la API" headers={["Perfil", ...data.matriz[0].comprobaciones.filter(c => c.metodo !== "POST").map(c => c.nombre)]}>
      {data.matriz.map(row => <tr key={row.rol}><th scope="row">{row.rol}</th>{row.comprobaciones.filter(c => c.metodo !== "POST").map(c => <td key={c.nombre}>
        <span className={claseResultado(c.esperado)}>{c.esperado}</span><small><RespuestaHttp code={c.http} /></small>
        {!c.correcto && <small className="audit-fail">Revisar</small>}
      </td>)}</tr>)}
    </Tabla> : <p>No se obtuvieron respuestas suficientes para la matriz.</p>}
    {data.matriz?.some(r => r.comprobaciones.some(c => c.metodo === "POST")) && <>
      <h2>Permisos para crear y registrar datos</h2><p className="audit-note">Se envían datos vacíos: HTTP 400 indica acceso con rechazo de validación; HTTP 403 indica acceso denegado. No se crean órdenes ni movimientos. El rojo identifica una denegación o una respuesta de error; «Coincide» indica que la respuesta cumple la política esperada.</p>
      <Tabla wide headers={["Perfil", "Operación", "Acceso esperado", "Respuesta observada"]}>
        {data.matriz.flatMap(row => row.comprobaciones.filter(c => c.metodo === "POST").map(c => <tr key={row.rol + c.nombre}><td>{row.rol}</td><td>{c.nombre}</td><td className={claseResultado(c.esperado)}>{c.esperado}</td><td><RespuestaHttp code={c.http} /> · <span className={c.correcto ? "audit-pass" : "audit-fail"}>{c.correcto ? "Coincide" : "Revisar"}</span></td></tr>))}
      </Tabla>
    </>}
    <dl className="audit-policy">
      <div><dt>Regla de contraseña</dt><dd>10 caracteres como mínimo; mayúscula, minúscula, número y símbolo. Máximo 72 bytes.</dd></div>
      <div><dt>Bloqueo configurado</dt><dd>{data.politica?.intentos} intentos fallidos durante {data.politica?.minutos} minutos.</dd></div>
      <div><dt>Bloqueo observado en la cuenta de prueba</dt><dd>{data.bloqueo?.bloqueado_hasta ? "Hasta " + fecha(data.bloqueo.bloqueado_hasta) : "No confirmado en esta ejecución."}</dd></div>
    </dl>
  </>;
  if (slug === "seguridad") return <><h2>Evidencia de protección</h2><Tabla headers={["Protección", "Valor devuelto por el servicio"]}>
    {Object.entries(data.cabeceras || {}).map(([key, value]) => <tr key={key}><td>{key}</td><td>{value || "No presente en este entorno"}</td></tr>)}
  </Tabla></>;
  if (slug === "base-datos") return <><h2>Validación de los registros</h2><Tabla headers={["Comprobación", "Registros o restricciones afectados"]}>
    {(data.reglas || []).map(row => <tr key={row.nombre}><td>{row.nombre}</td><td className={claseConteo(row.cantidad)}>{row.cantidad ?? "No medido"}</td></tr>)}
  </Tabla></>;
  if (slug === "logs") return <>
    {!!data.alertas?.length && <div className="audit-notice"><strong>Actividad para revisar</strong>
      {data.alertas.map(row => <p key={row.ip}>{row.fallos} fallos desde {row.ip}; {row.de_prueba} pertenecen a cuentas de auditoría. Ventana: quince minutos.</p>)}</div>}
    <h2>Cronología de actividad</h2><Tabla wide headers={["Fecha y hora · Lima", "Responsable", "Actividad", "Origen", "Resultado"]}>
      {(data.eventos || []).map(row => <tr key={row.id}><td>{fecha(row.fecha)}</td>
        <td>{row.actor_nombre || row.email || "Sistema / identidad no registrada"}{row.prueba_auditoria && <small>Cuenta de auditoría</small>}</td>
        <td>{row.accion}<small>{row.entidad}</small></td><td>{row.ip || "Proceso del servidor"}</td><td className={row.exito ? "audit-pass" : "audit-fail"}>{row.exito ? "Correcto" : "Fallido o denegado"}</td></tr>)}
    </Tabla>
  </>;
  if (slug === "cambios") return <>
    <h2>Responsables y valores antes y después</h2>
    {!data.cambios?.length ? <p className="audit-empty">Todavía no hay cambios con valores registrados. Edita un dato desde el sistema y repite la revisión.</p> :
      <Tabla wide headers={["Responsable y momento", "Registro / campo", "Antes", "Después"]}>
        {data.cambios.flatMap(row => Object.entries(row.cambios || {}).map(([field, change]) => <tr key={row.id + "-" + field}>
          <td>{row.actor_nombre || "Conexión de base de datos; nombre no registrado"}<small>{fecha(row.fecha)}</small></td>
          <td>{row.entidad} · {valor(row.clave)}<small>{field}</small></td><td>{valor(change.antes)}</td><td>{valor(change.despues)}</td>
        </tr>))}
      </Tabla>}
    <h2>Revisiones del programa</h2><Tabla headers={["Responsable declarado", "Fecha", "Versión / revisión"]}>
      {(data.despliegues || []).map(row => <tr key={row.id}><td>{row.responsable}</td><td>{fecha(row.registrado_en)}</td><td>{row.commit_git || row.revision}<small>{row.commit_git ? "Commit" : "Huella del código"}</small></td></tr>)}
    </Tabla>
  </>;
  if (slug === "integridad") return <>
    <h2>Operaciones CRUD ejecutadas</h2><ol className="audit-steps">{(data.pasos || []).map(row => <li key={row.paso}>
      <div><strong>{row.paso}</strong><p>{row.detalle}</p></div><span><RespuestaHttp code={row.http} /> · <span className={row.correcto ? "audit-pass" : "audit-fail"}>{row.correcto ? "Verificado" : "Revisar"}</span></span>
    </li>)}</ol>
    <h2>Coherencia de inventario</h2><Tabla headers={["Comprobación", "Diferencias detectadas"]}>
      {[["Stock y lotes", "diferencias_stock_lotes"], ["Movimiento y lote", "movimientos_lote_incorrecto"], ["Consumos de producción", "consumos_inconsistentes"]]
        .map(([label, key]) => <tr key={key}><td>{label}</td><td className={claseConteo(data.integridad?.[key])}>{data.integridad?.[key] ?? "No medido"}</td></tr>)}
    </Tabla>
  </>;
  if (slug === "cumplimiento") return <><h2>Matriz de prácticas y evidencias</h2><Tabla wide label="Matriz ISO: prácticas y evidencias; tabla desplazable" headers={["Referencia orientativa", "Práctica", "Evidencia encontrada"]}>
    {(data.matriz_iso || []).map(row => <tr key={row.control}><td>{row.control}<small className={claseResultado(row.estado)}>{row.estado}</small></td><td>{row.practica}</td><td>{row.evidencia}{row.ejecucion_id && <small><a href={"/auditoria/" + row.apartado + "?ejecucion=" + encodeURIComponent(row.ejecucion_id)}>Consultar ejecución de origen</a> · {fecha(row.fecha)}</small>}</td></tr>)}
  </Tabla></>;
  if (slug === "rendimiento") {
    const samples = data.muestras_navegador || [];
    const max = Math.max(1, ...samples.map(row => Math.max(row.total_ms, row.servidor_ms)));
    return <>
      <h2>Tiempo de las operaciones reales</h2>
      {!samples.length ? <p className="audit-empty">La medición del navegador no pudo completarse. Repite la revisión para obtener sus tiempos.</p> : <>
        <div className="audit-timing-legend"><span><i className="server" />Servidor</span><span><i className="browser" />Total hasta el navegador</span></div>
        <div className="audit-timings">{samples.map(row => <div className="audit-timing-row" key={row.id}>
          <strong>{row.operacion}</strong><div><span>Servidor · {milisegundos(row.servidor_ms)}</span><div className="audit-timing-track"><i className="server" style={{ width: (row.servidor_ms / max * 100) + "%" }} /></div></div>
          <div><span>Total · {milisegundos(row.total_ms)}</span><div className="audit-timing-track"><i className="browser" style={{ width: (row.total_ms / max * 100) + "%" }} /></div></div>
          <small>HTTP {row.http} · Referencia {row.id}</small>
        </div>)}</div>
      </>}
      {!!data.operaciones_crud?.length && <><h2>Tiempos de lectura y escritura dentro del servicio</h2><p className="audit-note">Operaciones reales sobre una cuenta temporal. Estos tiempos internos de la API no incluyen la red del navegador. La cuenta queda inactiva.</p>
        <Tabla headers={["Operación", "Tiempo interno", "Resultado"]}>{data.operaciones_crud.map(row => <tr key={row.paso}><td>{row.paso}</td><td>{milisegundos(row.duracion_ms)}</td><td><RespuestaHttp code={row.http} /> · <span className={row.correcto ? "audit-pass" : "audit-fail"}>{row.correcto ? "Verificado" : "Revisar"}</span></td></tr>)}</Tabla>
      </>}
      <h2>Operaciones con mayor tiempo promedio en las últimas 24 horas</h2><Tabla wide label="Tiempos por operación; tabla desplazable" headers={["Operación", "Muestras", "Promedio del servidor", "Máximo del servidor"]}>
        {(data.rutas_lentas || []).map(row => <tr key={row.ruta + row.metodo}><td>{row.metodo} {row.ruta}</td><td>{row.muestras}</td><td>{milisegundos(row.promedio_ms)}</td><td>{milisegundos(row.maximo_ms)}</td></tr>)}
      </Tabla>
    </>;
  }
  if (slug === "disponibilidad") return <>
    <h2>Respuesta observada desde este navegador</h2>
    <div className="audit-probes">{(data.muestras_navegador || []).map((row, index) => <div key={index} className={row.correcta ? "ok" : "bad"}>
      <strong>Sondeo {index + 1}</strong><span>{row.correcta ? "Disponible" : "Sin respuesta válida"}</span>
      <small>{new Date(row.fecha).toLocaleTimeString("es-PE")} · {milisegundos(row.total_ms)}</small><small>{row.http ? "HTTP " + row.http : "Error de conexión"}</small>
    </div>)}</div>
    {!data.muestras_navegador?.length && <p>No se guardaron muestras del navegador en esta ejecución.</p>}
    <p className="audit-note">Base de datos: comprobación en {milisegundos(data.base_datos_ms)}. Las muestras corresponden únicamente a esta revisión.</p>
  </>;
  if (slug === "respaldo") return <>
    <h2>Archivo y recuperación</h2>
    <div className="audit-backup-flow"><span>Base operativa</span><span>Archivo cifrado</span><span>Base de verificación</span></div>
    {data.respaldo && <dl className="audit-policy">
      <div><dt>Archivo</dt><dd>{data.respaldo.archivo}</dd></div><div><dt>Formato</dt><dd>{data.respaldo.formato}</dd></div>
      <div><dt>Huella SHA-256</dt><dd className="audit-hash">{data.respaldo.sha256}</dd></div>
      <div><dt>Verificación de restauración</dt><dd className={data.comparacion?.length ? "" : "audit-pending"}>{data.comparacion?.length ? milisegundos(data.restauracion_ms) : "Pendiente de un destino vacío e independiente."}</dd></div>
    </dl>}
    {data.modo_restauracion && <p className="audit-note">{data.modo_restauracion}.{!!data.comparacion?.length && " La siguiente ejecución puede usar el mismo destino."}</p>}
    {!!data.comparacion?.length && <Tabla wide label="Comparación del respaldo y la restauración; tabla desplazable" headers={["Tabla", "Filas del respaldo", "Filas restauradas", "Contenido"]}>
      {data.comparacion.map(row => <tr key={row.tabla}><td>{row.tabla}</td><td>{row.origen}</td><td>{row.restaurado}</td>
        <td className={row.coincide ? "audit-pass" : "audit-fail"}>{row.coincide ? "Coincidente" : "Diferente"}</td></tr>)}
    </Tabla>}
  </>;
  return null;
}

function Confirmaciones({ job, onUpdated }) {
  const pending = job.resultado.comprobaciones.filter(c => c.manual && !c.confirmacion);
  const [selected, setSelected] = useState(""), [text, setText] = useState(""), [accepted, setAccepted] = useState(false);
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const [file, setFile] = useState(null), [fileId, setFileId] = useState("");
  const input = useRef(null);
  const id = pending.some(c => c.id === selected) ? selected : pending[0]?.id;
  const files = (job.archivos || []).filter(f => f.control === id);
  const chosen = files.some(f => f.id === fileId) ? fileId : files[0]?.id;
  async function adjuntar() {
    if (!file) return;
    setErr(""); setBusy(true);
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error("El archivo supera 2 MB. Elige una captura o PDF más pequeño.");
      const updated = await api.adjuntarAuditoria(job.id, id, file);
      onUpdated(updated); setFileId(updated.archivos.filter(f => f.control === id).at(-1)?.id || "");
      setFile(null); if (input.current) input.current.value = "";
    } catch (error) { setErr(error.message); } finally { setBusy(false); }
  }
  async function descargar(file) {
    setBusy(true); setErr("");
    try { await descargarEvidenciaAuditoria(job.id, file); } catch (error) { setErr(error.message); } finally { setBusy(false); }
  }
  async function guardar(e) {
    e.preventDefault(); setErr(""); setBusy(true);
    try { onUpdated(await api.confirmarAuditoria(job.id, id, text, chosen)); setText(""); setAccepted(false); }
    catch (error) { setErr(error.message); } finally { setBusy(false); }
  }
  return <>
    {!!pending.length && <section className="audit-manual"><h2>Verificación manual</h2>
      <p>Adjunta una captura o PDF y describe lo que comprobaste. El archivo se conserva cifrado junto con tu nombre, la fecha y su huella de integridad.</p>
      <form onSubmit={guardar}>
        <div className="field"><label htmlFor="audit-manual-control">Comprobación</label><select id="audit-manual-control" value={id} disabled={busy} onChange={e => { setSelected(e.target.value); setText(""); setAccepted(false); }}>{pending.map(c => <option key={c.id} value={c.id}>{c.nombre}</option>)}</select></div>
        <div className="field"><label htmlFor="audit-manual-file">Imagen PNG/JPG o PDF, máximo 2 MB</label><input ref={input} id="audit-manual-file" type="file" accept="image/png,image/jpeg,application/pdf" disabled={busy} onChange={e => setFile(e.target.files[0] || null)} /></div>
        <button className="btn g" type="button" disabled={busy || !file} onClick={adjuntar}>{busy ? "Procesando…" : "Guardar adjunto"}</button>
        {!!files.length && <div className="field"><label htmlFor="audit-manual-evidence">Archivo que acredita la revisión</label><select id="audit-manual-evidence" value={chosen} disabled={busy} onChange={e => setFileId(e.target.value)}>{files.map(f => <option key={f.id} value={f.id}>{f.nombre}</option>)}</select></div>}
        <div className="field"><label htmlFor="audit-manual-nota">Evidencia que verificaste</label><textarea id="audit-manual-nota" required minLength={10} maxLength={1200} rows={3} value={text} onChange={e => setText(e.target.value)} /></div>
        <label className="audit-accept"><input type="checkbox" required checked={accepted} onChange={e => setAccepted(e.target.checked)} />Confirmo que comprobé esta evidencia.</label>
        {!chosen && <p className="audit-note">Guarda un adjunto antes de registrar la verificación.</p>}
        <button className="btn" disabled={busy || !chosen}>{busy ? "Guardando…" : "Registrar verificación manual"}</button>
      </form>
    </section>}
    {err && <p className="err" role="alert">{err}</p>}
    {!!job.archivos?.length && <section><h2>Archivos de evidencia</h2><ul className="audit-files">{job.archivos.map(f => <li key={f.id}>
      <div><strong>{f.nombre}</strong><small>{f.responsable} · {fecha(f.registrada_en)} · {(f.bytes / 1024).toFixed(1)} KB</small><small className="audit-hash">SHA-256: {f.sha256}</small></div>
      <button className="btn g" disabled={busy} onClick={() => descargar(f)} aria-label={"Descargar evidencia " + f.nombre}>Descargar</button>
    </li>)}</ul></section>}
    {!!job.confirmaciones.length && <section><h2>Confirmaciones registradas</h2><Tabla headers={["Responsable", "Fecha · Lima", "Evidencia declarada"]}>
      {job.confirmaciones.map((row, i) => <tr key={i}><td>{row.responsable}</td><td>{fecha(row.registrada_en)}</td><td>{row.observacion}<small>{row.archivo_id ? "Confirmación manual con archivo vinculado" : "Registro anterior sin adjunto: no acredita cumplimiento"}</small></td></tr>)}
    </Tabla></section>}
  </>;
}

function Historial({ job, navigate }) {
  const [rows, setRows] = useState([]), [err, setErr] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    api.historialAuditoria(job.categoria, controller.signal).then(setRows).catch(error => { if (!controller.signal.aborted) setErr(error.message); });
    return () => controller.abort();
  }, [job.id, job.categoria]);
  return <div className="audit-history field"><label htmlFor="audit-history">Consultar otra ejecución de este apartado</label>
    <select id="audit-history" value={job.id} onChange={e => navigate("/auditoria/" + job.categoria + "?ejecucion=" + encodeURIComponent(e.target.value))}>
      {!rows.some(r => r.id === job.id) && <option value={job.id}>{fecha(job.iniciado_en)} · Ejecución actual</option>}
      {rows.map(r => <option key={r.id} value={r.id}>{fecha(r.iniciado_en)} · {r.responsable} · {r.estado} · {r.entorno}</option>)}
    </select>{err && <p className="err" role="alert">No se pudo cargar el historial: {err}</p>}
  </div>;
}

function PaginaAuditoria({ item, navigate, usuario }) {
  const [job, setJob] = useState(null), [busy, setBusy] = useState(true), [phase, setPhase] = useState("Solicitando la revisión…");
  const [err, setErr] = useState(""), [notice, setNotice] = useState(""), [repeat, setRepeat] = useState(0);
  const [errorSource, setErrorSource] = useState("carga");
  const [download, setDownload] = useState(false), [contact, setContact] = useState(false), [mailBusy, setMailBusy] = useState(false);
  const key = useRef(crypto.randomUUID());
  useEffect(() => {
    const controller = new AbortController(), signal = controller.signal, started = performance.now();
    async function cargar() {
      setBusy(true); setErr(""); setNotice(""); setJob(null); setPhase("Solicitando la revisión…");
      try {
        let id = new URLSearchParams(window.location.search).get("ejecucion");
        if (!id) {
          const response = await api.iniciarAuditoria(item.slug, key.current, signal);
          id = response.id;
          if (signal.aborted) return;
          window.history.replaceState({}, "", "/auditoria/" + item.slug + "?ejecucion=" + encodeURIComponent(id));
        }
        setPhase("Revisando la aplicación y sus registros…");
        let result;
        for (;;) {
          result = await api.ejecucionAuditoria(id, signal);
          if (result.categoria !== item.slug) throw new Error("El enlace corresponde a otro apartado de auditoría.");
          if (result.estado !== "En curso") break;
          await esperarAuditoria(650, signal);
        }
        if (result.estado === "Completada" && ["rendimiento", "disponibilidad"].includes(item.slug) &&
            !result.resultado.visual.muestras_navegador?.length && result.usuario_id === usuario.id) {
          setPhase(item.slug === "rendimiento" ? "Midiendo operaciones desde este navegador…" : "Comprobando la respuesta pública del servicio…");
          try {
            const samples = await medirAuditoria(item.slug, signal);
            result = await api.muestrasAuditoria(id, item.slug, samples, signal);
          } catch (error) {
            if (signal.aborted) throw error;
            setNotice("La revisión del servidor terminó, pero falta completar las mediciones del navegador: " + error.message);
          }
        }
        setPhase("Preparando los resultados…");
        await esperarAuditoria(Math.max(0, 2000 - (performance.now() - started)), signal);
        if (!signal.aborted) { setJob(result); setBusy(false); }
      } catch (error) {
        if (!signal.aborted) { setErr(error.message); setErrorSource("carga"); setBusy(false); }
      }
    }
    cargar();
    return () => controller.abort();
  }, [item.slug, repeat, usuario.id]);
  function repetir() {
    key.current = crypto.randomUUID();
    window.history.replaceState({}, "", "/auditoria/" + item.slug);
    setRepeat(value => value + 1);
  }
  async function descargar(copia, formato = "json") {
    setDownload(true); setErr("");
    try { await descargarAuditoria(job.id, copia, formato); } catch (error) { setErr(error.message); setErrorSource("descarga"); } finally { setDownload(false); }
  }
  async function enviarCodigo() {
    setMailBusy(true); setErr(""); setNotice("");
    try { const response = await api.solicitarRecuperacion(usuario.email); setNotice(response.mensaje + " Para completar la recuperación utiliza «Olvidé mi contraseña» en otra sesión y después vuelve a este enlace."); }
    catch (error) { setErr(error.message); setErrorSource("correo"); } finally { setMailBusy(false); }
  }
  async function verificarRecuperacion() {
    setMailBusy(true); setErr("");
    try { setJob(await api.verificarRecuperacionAuditoria(job.id)); setNotice("Restablecimiento contrastado con el evento del servidor."); }
    catch (error) { setErr(error.message); setErrorSource("recuperacion"); } finally { setMailBusy(false); }
  }
  const report = job?.resultado;
  return <>
    <button className="btn g audit-back" onClick={() => navigate("/auditoria")}>Volver a las auditorías</button>
    <div className="audit-page-title"><div><h1>{item.titulo}</h1><p>{item.descripcion}</p></div>
      {job && <Estado value={job.estado === "Completada" ? report.estado : job.estado} />}</div>
    {busy && <div className="audit-working" role="status"><strong>{phase}</strong><progress aria-label="Revisión en curso" /><p>Los resultados aparecerán cuando termine la comprobación.</p></div>}
    {err && <div className="audit-error" role="alert"><p>{err}</p>
      {!busy && errorSource === "carga" && <button className="btn g" onClick={repetir}>Volver a intentar</button>}
      {!busy && errorSource === "recuperacion" && <button className="btn g" disabled={mailBusy} onClick={verificarRecuperacion}>Volver a comprobar recuperación</button>}
    </div>}
    {!busy && job && <>
      <div className="audit-run-meta">
        <span><strong>Responsable:</strong> {job.responsable}</span><span><strong>Inicio:</strong> {fecha(job.iniciado_en)}</span>
        <span><strong>Entorno:</strong> {job.entorno}</span><span><strong>Tiempo de revisión del servidor:</strong> {milisegundos(job.duracion_ms)}</span>
        <span className="audit-meta-url"><strong>Servicio:</strong> {job.url || "URL pública no configurada"}</span>
        <span><strong>{job.version ? "Versión:" : "Revisión:"}</strong> {(job.version || job.revision || "No registrada").slice(0, 16)}</span>
      </div>
      <div className="audit-actions"><button className="btn" disabled={download} onClick={() => descargar(false, "pdf")}>Descargar PDF</button>
        <button className="btn g" disabled={download} onClick={() => descargar(false)}>Descargar JSON</button>
        <button className="btn g" onClick={repetir}>Repetir auditoría</button>
        {item.slug === "respaldo" && report?.visual?.respaldo && <button className="btn g" disabled={download} onClick={() => descargar(true)}>Descargar copia cifrada</button>}
      </div>
      <Historial job={job} navigate={navigate} />
      {notice && <p className="audit-notice" role="status">{notice}</p>}
      {job.estado === "Fallida" ? <div className="audit-error" role="alert">{job.error}</div> : <>
        <div className="audit-result-surface">
          {!!job.guion?.length && <details className="audit-guide"><summary>Cómo demostrar esta auditoría</summary><ol>{job.guion.map(step => <li key={step}>{step}</li>)}</ol></details>}
          <div className="audit-indicators">{(report.indicadores.length ? report.indicadores : [
            { etiqueta: "Comprobaciones conformes", valor: report.comprobaciones.filter(c => c.estado === "Cumple").length },
            { etiqueta: "Hallazgos", valor: report.comprobaciones.filter(c => c.estado === "Hallazgo").length },
            { etiqueta: "Pendientes", valor: report.comprobaciones.filter(c => c.estado === "Pendiente").length },
          ]).map((stat, i) => <Indicador key={i} stat={stat} />)}</div>
          <EvidenciaVisual slug={item.slug} data={report.visual} />
          <h2>Comprobaciones y resultado</h2><div className="audit-controls">{report.comprobaciones.map(c => <div className="audit-control" key={c.id}>
            <div><strong>{c.nombre}</strong><p>{c.detalle}</p><small>{c.manual ? "Revisión manual con evidencia adjunta" : "Comprobación técnica"}</small>{c.confirmacion && <small>Verificación manual de {c.confirmacion.responsable} · {fecha(c.confirmacion.fecha)}</small>}</div>
            <Estado value={c.estado} />
          </div>)}</div>
          {!!report.notas.length && <div className="audit-notes">{report.notas.map((note, i) => <p key={i}>{note}</p>)}</div>}
          {item.slug === "login" && <section className="audit-recovery"><h2>Demostración de recuperación por correo</h2>
            <p>Correo configurado: {report.visual.correo_recuperacion || "Todavía no hay un correo de recuperación verificado."}</p>
            <div className="audit-actions"><button className="btn g" onClick={() => setContact(true)}>Configurar mi correo de recuperación</button>
              <button className="btn g" disabled={mailBusy} onClick={enviarCodigo}>{mailBusy ? "Solicitando…" : "Solicitar código de recuperación"}</button></div>
            <p className="audit-note">Conserva el enlace de esta ejecución. Después de restablecer tu contraseña, vuelve a ingresar y abre el mismo enlace para contrastar el resultado.</p>
            <button className="btn g" disabled={mailBusy} onClick={verificarRecuperacion}>Comprobar recuperación completada</button>
          </section>}
          <Confirmaciones job={job} onUpdated={setJob} />
          <details className="audit-technical"><summary>Ver detalle técnico y evidencia completa</summary><p>{report.metodo}</p><pre>{JSON.stringify(job, null, 2)}</pre></details>
        </div>
      </>}
    </>}
    {contact && <ContactoRecuperacion onClose={() => setContact(false)} />}
  </>;
}

export default function AuditPortal({ path, navigationKey, navigate, usuario, autorizado }) {
  const [items, setItems] = useState(null), [err, setErr] = useState("");
  useEffect(() => {
    if (!autorizado) return;
    const controller = new AbortController();
    api.auditoriasCatalogo(controller.signal).then(setItems).catch(error => { if (!controller.signal.aborted) setErr(error.message); });
    return () => controller.abort();
  }, [autorizado]);
  if (!autorizado) return <main className="audit-root audit-restricted"><h1>Acceso restringido</h1><p role="alert">Solo el administrador puede acceder al apartado de auditoría.</p><button className="btn" onClick={() => navigate("/")}>Volver al sistema</button></main>;
  const slug = path.slice("/auditoria".length).replace(/^\//, "");
  const item = items?.find(entry => entry.slug === slug);
  return <div className="audit-root">
    <header className="audit-header"><strong>Vástago &amp; Co</strong><span>{usuario.nombre} · Administrador</span></header>
    <main className={"audit-main" + (!slug ? " audit-home" : "")}>
      {err ? <div role="alert" className="audit-error">{err}</div> : !items ? <p role="status">Preparando las auditorías…</p> : !slug ? <>
        <h1>Auditoría del sistema</h1><p className="audit-home-copy">Selecciona el apartado que deseas revisar.</p>
        <div className="audit-menu">{items.map((entry, i) => <button key={entry.slug} type="button" onClick={() => navigate("/auditoria/" + entry.slug)}>
          <strong>{i + 1}. {entry.titulo}</strong><span>{entry.descripcion}</span>
        </button>)}</div>
      </> : !item ? <><h1>Auditoría no encontrada</h1><button className="btn g" onClick={() => navigate("/auditoria")}>Volver a las auditorías</button></> :
        <PaginaAuditoria key={slug + navigationKey} item={item} navigate={navigate} usuario={usuario} />}
    </main>
  </div>;
}
