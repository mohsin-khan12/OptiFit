// The catalogue (/frames): filters on the left, product cards on the right.
// The chosen filters live in the address (?brand=Oakley&shape=Round), so a
// filtered list can be bookmarked, shared or reloaded.
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api.js";
import { ErrorNote, Loading, ProductCard } from "../components/bits.jsx";

const GROUPS = [
  ["brand", "Brand"],
  ["shape", "Shape"],
  ["material_family", "Material"],
  ["gender", "For"],
  ["fit", "Fit"],
  ["colour_family", "Colour"],
  ["weight_class", "Weight"],
  ["activities", "Suited to"],
  ["nose_pad", "Nose pads"],
];
// measurement range filters: [query prefix, label]
const MEASURES = [
  ["lens", "Lens width"],
  ["bridge", "Bridge"],
  ["temple", "Temple length"],
];
const RANGE_KEYS = ["price_min", "price_max", ...MEASURES.flatMap(([k]) => [`${k}_min`, `${k}_max`])];
const SORTS = [
  ["featured", "Most reviewed"],
  ["rating", "Highest rated"],
  ["price_asc", "Price, low to high"],
  ["price_desc", "Price, high to low"],
  ["name", "Name"],
];
const PAGE = 24;

export default function Catalogue() {
  const [params, setParams] = useSearchParams();
  const [facets, setFacets] = useState(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState(false);

  const filters = useMemo(() => {
    const f = {};
    GROUPS.forEach(([k]) => (f[k] = params.getAll(k)));
    RANGE_KEYS.forEach((k) => (f[k] = params.get(k) || ""));
    f.sort = params.get("sort") || "featured";
    return f;
  }, [params]);

  useEffect(() => { api.facets().then(setFacets).catch((e) => setError(e.message)); }, []);
  useEffect(() => {
    setPage(1);
  }, [params]);
  useEffect(() => {
    let live = true;
    api.products({ ...filters, page, page_size: PAGE })
      .then((r) => live && setData((prev) => (page > 1 && prev ? { ...r, items: [...prev.items, ...r.items] } : r)))
      .catch((e) => live && setError(e.message));
    return () => { live = false; };
  }, [filters, page]);

  const update = (mutate) => {
    const next = new URLSearchParams(params);
    mutate(next);
    setParams(next, { replace: true });
  };
  const toggle = (key, value) =>
    update((n) => {
      const vals = n.getAll(key);
      n.delete(key);
      (vals.includes(value) ? vals.filter((v) => v !== value) : [...vals, value]).forEach((v) => n.append(key, v));
    });
  const setOne = (key, value) => update((n) => (value ? n.set(key, value) : n.delete(key)));
  const active = GROUPS.flatMap(([k]) => filters[k].map((v) => [k, v]));
  const ranges = RANGE_KEYS.filter((k) => filters[k]);
  const rangeLabel = (k) => {
    const cut = k.lastIndexOf("_");
    const [prefix, end] = [k.slice(0, cut), k.slice(cut + 1)];
    const v = filters[k];
    if (prefix === "price") return end === "min" ? `From $${v}` : `Up to $${v}`;
    const name = MEASURES.find(([m]) => m === prefix)[1];
    return `${name} ${end === "min" ? "≥" : "≤"} ${v} mm`;
  };
  const anyFilter = active.length || ranges.length;

  return (
    <section className="band">
      <div className="wrap">
        <div className="rhead">
          <div>
            <h1 className="h1-sm">All frames</h1>
            <p className="mute">{data ? `${data.total.toLocaleString()} frames` : " "}{data ? ", colours of a model shown once" : ""}</p>
          </div>
          <div className="sortrow">
            <button className="filters-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>Filters{active.length ? ` (${active.length})` : ""}</button>
            <label className="mute" htmlFor="sort">Sort</label>
            <select id="sort" value={filters.sort} onChange={(e) => setOne("sort", e.target.value === "featured" ? "" : e.target.value)}>
              {SORTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </div>
        </div>
        {anyFilter ? (
          <div className="chips active-chips">
            {active.map(([k, v]) => (
              <button key={k + v} className="chip on" onClick={() => toggle(k, v)} aria-label={`Remove ${v}`}>{v} ×</button>
            ))}
            {ranges.map((k) => (
              <button key={k} className="chip on" onClick={() => setOne(k, "")}>{rangeLabel(k)} ×</button>
            ))}
            <button className="linkish" onClick={() => setParams(filters.sort !== "featured" ? { sort: filters.sort } : {})}>Clear all</button>
          </div>
        ) : null}
        <div className="catalogue">
          <aside className={`facets ${open ? "open" : ""}`} aria-label="Filters">
            {facets && GROUPS.filter(([key]) => facets[key]?.length).map(([key, label]) => (
              <fieldset key={key}>
                <legend>{label}</legend>
                {facets[key].map(({ value, count }) => (
                  <label key={value} className="check">
                    <input type="checkbox" checked={filters[key].includes(value)} onChange={() => toggle(key, value)} />
                    <span>{value}</span>
                    <span className="mute">{count}</span>
                  </label>
                ))}
              </fieldset>
            ))}
            {facets && (
              <Range label="Price (USD)" name="price" lo={facets.price.min} hi={facets.price.max} filters={filters} setOne={setOne} />
            )}
            {facets?.measures && MEASURES.map(([key, label]) => (
              <Range key={key} label={`${label} (mm)`} name={key} lo={facets.measures[key].min} hi={facets.measures[key].max}
                filters={filters} setOne={setOne} />
            ))}
          </aside>
          <div>
            {error ? <ErrorNote error={error} /> : !data ? <Loading /> : data.items.length === 0 ? (
              <div className="empty">No frames match these filters. Try removing one.</div>
            ) : (
              <>
                <div className="grid">{data.items.map((p) => <ProductCard key={p.id} p={p} />)}</div>
                {data.items.length < data.total && (
                  <div className="more">
                    <span className="mute">Showing {data.items.length} of {data.total}</span>
                    <button className="btn s" onClick={() => setPage(page + 1)}>Show more</button>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}

function Range({ label, name, lo, hi, filters, setOne }) {
  const box = (end, placeholder) => (
    <input key={`${name}_${end}:${filters[`${name}_${end}`]}`} type="number" min="0" inputMode="numeric"
      placeholder={placeholder === null || placeholder === undefined ? "" : `${placeholder}`}
      aria-label={`${end === "min" ? "Minimum" : "Maximum"} ${label}`}
      defaultValue={filters[`${name}_${end}`]} onBlur={(e) => setOne(`${name}_${end}`, e.target.value)}
      onKeyDown={(e) => e.key === "Enter" && setOne(`${name}_${end}`, e.currentTarget.value)} />
  );
  return (
    <fieldset>
      <legend>{label}</legend>
      <div className="pricebox">
        {box("min", lo === null ? null : Math.floor(lo))}
        <span className="mute">to</span>
        {box("max", hi === null ? null : Math.ceil(hi))}
      </div>
    </fieldset>
  );
}
