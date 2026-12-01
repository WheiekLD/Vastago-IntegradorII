import { useCallback, useEffect, useState } from "react";

export function isAuditPath(path) {
  return path === "/auditoria" || path.startsWith("/auditoria/");
}

function pathname() {
  let path;
  try { path = decodeURIComponent(window.location.pathname); } catch { path = window.location.pathname; }
  return path.replace(/\/+$/, "") || "/";
}

export function useAppPath() {
  const location = () => ({ path: pathname(), navigationKey: crypto.randomUUID() });
  const [current, setPath] = useState(location);
  useEffect(() => {
    const changed = () => setPath(location());
    window.addEventListener("popstate", changed);
    return () => window.removeEventListener("popstate", changed);
  }, []);
  const navigate = useCallback(destination => {
    window.history.pushState({}, "", destination);
    setPath(location());
    window.scrollTo({ top: 0, behavior: "instant" });
  }, []);
  return [current.path, navigate, current.navigationKey];
}
