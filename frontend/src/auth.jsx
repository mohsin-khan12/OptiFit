// Login state shared by the whole page (React context).
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, LOGGED_OUT_EVENT } from "./api.js";

// The logged-in user (or null). The login itself is an http-only cookie the page cannot read.
// Until someone logs in, the whole site shows only the login screen (see App.jsx).
const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    api.me().then((r) => setUser(r.user)).catch(() => setUser(null)).finally(() => setReady(true));
    // any API call answered 401 (the login expired): back to the login screen
    const out = () => setUser(null);
    window.addEventListener(LOGGED_OUT_EVENT, out);
    return () => window.removeEventListener(LOGGED_OUT_EVENT, out);
  }, []);

  const login = useCallback(async (username, password) => {
    const r = await api.login(username, password);
    setUser(r.user);
    return r.user;
  }, []);
  const logout = useCallback(async () => {
    await api.logout().catch(() => {});
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, ready, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
