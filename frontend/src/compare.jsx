// The compare list shared by the whole page (React context).
import { createContext, useContext, useEffect, useState } from "react";

// The frames picked for "compare" (up to 5), kept in localStorage.
const CompareContext = createContext(null);
const KEY = "optifit.compare";
export const MAX_COMPARE = 5;
const MAX = MAX_COMPARE;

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
  const full = items.length >= MAX;
  // adds a frame, or removes it if already picked; when full nothing is added
  const toggle = (p) =>
    setItems((cur) =>
      cur.some((i) => i.id === p.id)
        ? cur.filter((i) => i.id !== p.id)
        : cur.length >= MAX
          ? cur
          : [...cur, { id: p.id, name: p.name, brand: p.brand, image: p.image || p.thumbnail }]
    );
  const set = (list) =>
    setItems(list.slice(0, MAX).map((p) => ({ id: p.id, name: p.name, brand: p.brand, image: p.image || p.thumbnail })));
  const remove = (id) => setItems((cur) => cur.filter((i) => i.id !== id));
  const clear = () => setItems([]);
  return (
    <CompareContext.Provider value={{ items, has, toggle, set, remove, clear, full, max: MAX }}>
      {children}
    </CompareContext.Provider>
  );
}

export const useCompare = () => useContext(CompareContext);
