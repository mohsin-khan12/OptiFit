// Saved frames shared by the whole page (React context), and the heart button.
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api } from "./api.js";

// Saved frames (up to 5), kept by the server under an anonymous cookie: no login.
const FavoritesContext = createContext(null);

export function FavoritesProvider({ children }) {
  const [data, setData] = useState({ ids: [], items: [], max: 5 });
  const [notice, setNotice] = useState(null);

  const refresh = useCallback(() => {
    api.favorites().then(setData).catch(() => {});
  }, []);
  useEffect(() => {
    refresh();
  }, [refresh]);
  useEffect(() => {
    if (!notice) return undefined;
    const t = setTimeout(() => setNotice(null), 4000);
    return () => clearTimeout(t);
  }, [notice]);

  const has = (id) => data.ids.includes(id);
  const toggle = async (p) => {
    try {
      setData(has(p.id) ? await api.unsave(p.id) : await api.save(p.id));
    } catch (e) {
      setNotice(e.message);
    }
  };
  return (
    <FavoritesContext.Provider value={{ ...data, has, toggle, refresh, notice }}>
      {children}
      {notice && <div className="toast" role="alert">{notice}</div>}
    </FavoritesContext.Provider>
  );
}

export const useFavorites = () => useContext(FavoritesContext);

export function SaveButton({ p, big }) {
  const { has, toggle } = useFavorites();
  const on = has(p.id);
  return (
    <button className={big ? "btn s save" : "save-ic"} aria-pressed={on} onClick={() => toggle(p)}
      aria-label={on ? `Remove ${p.name} from saved` : `Save ${p.name}`} title={on ? "Saved" : "Save"}>
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 20.5s-7.5-4.6-9.2-9.2C1.6 8 3.7 4.5 7.2 4.5c2 0 3.5 1.1 4.8 2.8 1.3-1.7 2.8-2.8 4.8-2.8 3.5 0 5.6 3.5 4.4 6.8-1.7 4.6-9.2 9.2-9.2 9.2z" />
      </svg>
      {big ? (on ? " Saved" : " Save") : null}
    </button>
  );
}
