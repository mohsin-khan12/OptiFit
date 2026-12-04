import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api } from "./api.js";

// The logged-in user (or null). The login itself is an http-only cookie the page cannot read.
const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    api.me().then((r) => setUser(r.user)).catch(() => setUser(null)).finally(() => setReady(true));
  }, []);

  const login = useCallback(async (username, password) => {
    const r = await api.login(username, password);
    setUser(r.user);
    return r.user;
  }, []);
  const signup = useCallback(async (username, password) => {
    const r = await api.signup(username, password);
    setUser(r.user);
    return r.user;
  }, []);
  const logout = useCallback(async () => {
    await api.logout().catch(() => {});
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, ready, login, signup, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
