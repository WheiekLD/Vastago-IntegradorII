import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import Dialog from "./Dialog.jsx";

function Codigo({ value, onChange }) {
  return <div className="field"><label htmlFor="recuperacion-codigo">Código del correo</label>
    <input id="recuperacion-codigo" inputMode="numeric" autoComplete="one-time-code" required pattern="[0-9]{6}" maxLength={6}
      value={value} onChange={e => onChange(e.target.value.replace(/[^0-9]/g, ""))} aria-describedby="codigo-ayuda" />
    <small id="codigo-ayuda" className="muted">Seis dígitos. El código vence en 15 minutos.</small></div>;
}

export function RecuperarCuenta({ onVolver, onRecuperada }) {
  const [email, setEmail] = useState(""), [solicitud, setSolicitud] = useState(null), [codigo, setCodigo] = useState("");
  const [nueva, setNueva] = useState(""), [repetir, setRepetir] = useState("");
  const [busy, setBusy] = useState(false), [err, setErr] = useState(""), [mensaje, setMensaje] = useState("");
  async function enviar(e) {
    e.preventDefault(); setErr("");
    if (solicitud && nueva !== repetir) { setErr("Las contraseñas no coinciden"); return; }
    setBusy(true);
    try {
      if (!solicitud) {
        const r = await api.solicitarRecuperacion(email.trim());
        setSolicitud(r.solicitud_id); setMensaje(r.mensaje);
      } else {
        await api.recuperarPassword({ solicitud_id: solicitud, codigo, nueva });
        onRecuperada();
      }
    } catch (error) { setErr(error.message); } finally { setBusy(false); }
  }
  return <section className="recovery-flow"><h2>Recuperar mi cuenta</h2>
    <p className="muted">Usa el correo de recuperación que verificaste en tu cuenta. No necesitas pedir al administrador que cambie tu contraseña.</p>
    <form onSubmit={enviar}>
      {!solicitud ? <div className="field"><label htmlFor="recuperacion-email">Correo corporativo de tu cuenta</label>
        <input id="recuperacion-email" type="email" autoComplete="username" maxLength={120} required value={email} onChange={e => setEmail(e.target.value)} /></div> : <>
        <p className="success" role="status">{mensaje}</p>
        <Codigo value={codigo} onChange={setCodigo} />
        <p className="muted">Mínimo 10 caracteres, con mayúscula, minúscula, número y símbolo. Máximo 72 bytes.</p>
        <div className="field"><label htmlFor="recuperacion-nueva">Nueva contraseña</label><input id="recuperacion-nueva" type="password" autoComplete="new-password" required minLength={10} maxLength={72} value={nueva} onChange={e => setNueva(e.target.value)} /></div>
        <div className="field"><label htmlFor="recuperacion-repetir">Repite la nueva contraseña</label><input id="recuperacion-repetir" type="password" autoComplete="new-password" required minLength={10} maxLength={72} value={repetir} onChange={e => setRepetir(e.target.value)} /></div>
      </>}
      {err && <p className="err" role="alert">{err}</p>}
      <div className="row"><button className="btn" disabled={busy}>{busy ? "Procesando…" : solicitud ? "Guardar nueva contraseña" : "Enviar código"}</button>
        <button type="button" className="btn g" disabled={busy} onClick={onVolver}>Volver al ingreso</button></div>
      {solicitud && <button type="button" className="link recovery-restart" disabled={busy} onClick={() => { setSolicitud(null); setCodigo(""); setErr(""); }}>Solicitar otro código</button>}
    </form>
    <p className="muted recovery-help">Para preparar esta opción, ingresa a tu cuenta y elige «Correo de recuperación». El correo debe estar verificado antes de olvidar la contraseña.</p>
  </section>;
}

export function ContactoRecuperacion({ onClose }) {
  const [contacto, setContacto] = useState(null), [loading, setLoading] = useState(true), [email, setEmail] = useState("");
  const [actual, setActual] = useState(""), [solicitud, setSolicitud] = useState(null), [codigo, setCodigo] = useState("");
  const [busy, setBusy] = useState(false), [err, setErr] = useState(""), [ok, setOk] = useState(false);
  const cerrar = useCallback(() => onClose(), [onClose]);
  useEffect(() => {
    let active = true;
    api.contactoRecuperacion().then(r => { if (active) { setContacto(r); setEmail(r.correo || ""); } })
      .catch(error => { if (active) setErr(error.message); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);
  async function guardar(e) {
    e.preventDefault(); setErr(""); setBusy(true);
    try {
      if (!solicitud) {
        const r = await api.configurarRecuperacion({ email: email.trim(), actual });
        setSolicitud(r.solicitud_id); setActual("");
      } else { await api.verificarRecuperacion({ solicitud_id: solicitud, codigo }); setOk(true); setCodigo(""); }
    } catch (error) { setErr(error.message); } finally { setBusy(false); }
  }
  return <Dialog titulo="Correo de recuperación" onClose={cerrar} busy={busy}>
    {loading ? <p>Cargando tu configuración…</p> : !contacto ? <><p className="err" role="alert">{err || "No se pudo cargar tu configuración. Cierra e intenta nuevamente."}</p><button className="btn g" onClick={cerrar}>Cerrar</button></> : ok ? <><p className="success" role="status">Correo verificado. Ya puedes recuperar tu cuenta desde «Olvidé mi contraseña».</p><button className="btn" onClick={cerrar}>Cerrar</button></> : <>
      <p className="muted">{contacto?.verificado ? `Correo actual verificado: ${contacto.correo}. Puedes sustituirlo verificando otro.` : "Configura un correo al que tengas acceso para recuperar tu cuenta sin ayuda del administrador."}</p>
      <form className="recovery-form" onSubmit={guardar}>
        {!solicitud ? <><div className="field"><label htmlFor="contacto-email">Tu correo de recuperación</label><input id="contacto-email" type="email" autoComplete="email" maxLength={120} required value={email} onChange={e => setEmail(e.target.value)} /></div>
          <div className="field"><label htmlFor="contacto-actual">Contraseña actual</label><input id="contacto-actual" type="password" autoComplete="current-password" required maxLength={72} value={actual} onChange={e => setActual(e.target.value)} /></div>
        </> : <><p role="status">Solicitamos un código para {email}. Puede tardar unos segundos. El correo anterior seguirá vigente hasta verificar el nuevo.</p><Codigo value={codigo} onChange={setCodigo} /></>}
        {err && <p className="err" role="alert">{err}</p>}
        <div className="row"><button className="btn" disabled={busy || !contacto}>{busy ? "Procesando…" : solicitud ? "Verificar correo" : "Enviar código de verificación"}</button>
          <button type="button" className="btn g" disabled={busy} onClick={cerrar}>Cancelar</button></div>
        {solicitud && <button type="button" className="link recovery-restart" disabled={busy} onClick={() => { setSolicitud(null); setCodigo(""); setErr(""); }}>Cambiar correo o solicitar otro código</button>}
      </form>
    </>}
  </Dialog>;
}
