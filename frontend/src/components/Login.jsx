import React, { useEffect, useState } from "react";
import { api, login } from "../api.js";
import { RecuperarCuenta } from "./Recuperacion.jsx";

export default function Login({ onLogin, notice }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [recuperar, setRecuperar] = useState(false), [recuperada, setRecuperada] = useState(false), [politica, setPolitica] = useState(null);
  useEffect(() => { api.politica().then(setPolitica).catch(() => {}); }, []);

  async function enviar(e) {
    e.preventDefault(); setError(""); setBusy(true);
    try { onLogin(await login(email.trim(), password)); }
    catch (err) { setError(err.message); setPassword(""); }
    finally { setBusy(false); }
  }
  if (recuperar) return <div className="login"><div className="card"><RecuperarCuenta onVolver={() => setRecuperar(false)} onRecuperada={() => { setRecuperar(false); setRecuperada(true); setPassword(""); setError(""); }} /></div></div>;
  return (
    <div className="login"><form className="card" onSubmit={enviar} autoComplete="on">
      <div className="brand" style={{ marginBottom: 6 }}><svg width="34" height="34" viewBox="0 0 40 40"><circle cx="20" cy="20" r="19" fill="#6b3f2a"/><path d="M20 9c-4 3-7 7-7 11.5A7 7 0 0020 27.5 7 7 0 0027 20.5C27 16 24 12 20 9z" fill="#c89b3c"/></svg>
        <div><strong>Vástago &amp; Co</strong><span>Producción · Inventarios · IA</span></div></div>
      <p className="muted" style={{ marginTop: 0 }}>Inicia sesión para continuar</p>
      {notice && <p className="success" role="status">{notice}</p>}
      {recuperada && <p className="success" role="status">Contraseña actualizada. Inicia sesión con tu nueva contraseña.</p>}
      <div className="field"><label htmlFor="email">Correo corporativo</label>
        <input id="email" type="email" autoComplete="username" required maxLength={120} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="usuario@vastagoyco.pe" /></div>
      <div className="field"><label htmlFor="pwd">Contraseña</label>
        <input id="pwd" type="password" autoComplete="current-password" required maxLength={128} value={password} onChange={(e) => setPassword(e.target.value)} /></div>
      {error && <p className="err" role="alert">{error}</p>}
      <button className="btn" disabled={busy}>{busy ? "Verificando…" : "Ingresar"}</button>
      <button type="button" className="link recovery-restart" disabled={busy} onClick={() => { setRecuperar(true); setPassword(""); setError(""); }}>Olvidé mi contraseña</button>
      {politica && <details className="login-policy"><summary>Reglas de acceso</summary><p>Mínimo {politica.min_caracteres} caracteres, con mayúscula, minúscula, número y símbolo; máximo {politica.max_bytes} bytes. Tras {politica.max_intentos} intentos fallidos, la cuenta se bloquea {politica.bloqueo_minutos} minutos.</p></details>}
      <p className="muted" style={{ textAlign: "center", marginTop: 14 }}>Acceso restringido. Toda actividad queda registrada.</p>
    </form></div>
  );
}
