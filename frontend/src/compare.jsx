import { createContext, useContext, useEffect, useState } from "react";

// The two frames picked for "compare", kept in localStorage.
const CompareContext = createContext(null);
const KEY = "optifit.compare";
const MAX = 2;

export function CompareProvider({ children }) {
  const [items, setItems] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem(KEY)) || [];
    } catch {
      return [];
    }
  });
  useEffect(() => {
    localStorage.setItem(KEY, JSON.stringify(items));
  }, [items]);

  const has = (id) => items.some((i) => i.id === id);
  const toggle = (p) =>
    setItems((cur) =>
      cur.some((i) => i.id === p.id)
        ? cur.filter((i) => i.id !== p.id)
        : [...cur, { id: p.id, name: p.name, brand: p.brand, image: p.image || p.thumbnail }].slice(-MAX)
    );
  const remove = (id) => setItems((cur) => cur.filter((i) => i.id !== id));
  const clear = () => setItems([]);
  return (
    <CompareContext.Provider value={{ items, has, toggle, remove, clear, max: MAX }}>
      {children}
    </CompareContext.Provider>
  );
}

export const useCompare = () => useContext(CompareContext);
