// The search page (/search?q=...): sends the words to /api/search and shows
// what was understood from them, plus the results with their "% match".
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, money } from "../api.js";
import { ErrorNote, Loading, ProductCard, SearchBar } from "../components/bits.jsx";

const LABELS = { material_family: "Material", fit: "Fit", shape: "Shape", brand: "Brand", gender: "For" };

function understood(filters) {
  const out = [];
  ["brand", "shape", "material_family", "gender"].forEach((k) => (filters[k] || []).forEach((v) => out.push(v)));
  (filters.fit || []).forEach((v) => out.push(`${v} fit`));
  if (filters.price_min != null && filters.price_max != null) out.push(`${money(filters.price_min)} to ${money(filters.price_max)}`);
  else if (filters.price_max != null) out.push(`Under ${money(filters.price_max)}`);
  else if (filters.price_min != null) out.push(`Over ${money(filters.price_min)}`);
  if (filters.smart) out.push("Smart glasses");
  if (filters.blue_block) out.push("Blue light lenses");
  return out;
}

export default function SearchPage() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") || "";
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!q) { setData(null); return; }
    let live = true;
    setLoading(true);
    setError(null);
    api.search({ q, limit: 24 })
      .then((r) => live && setData(r))
      .catch((e) => live && setError(e.message))
      .finally(() => live && setLoading(false));
    return () => { live = false; };
  }, [q]);

  const chips = data ? understood(data.filters) : [];

  return (
    <>
      <section className="band search-band">
        <div className="wrap narrow">
          <h1 className="h1-sm">Describe the frames you want</h1>
          <SearchBar initial={q} autoFocus={!q} chips={!q} onSearch={(t) => setParams({ q: t })} />
        </div>
      </section>
      {q && (
        <section className="band sec">
          <div className="wrap">
            {error ? <ErrorNote error={error} /> : loading && !data ? <Loading label="Searching" /> : data && (
              <>
                <div className="rhead">
                  <h2>{data.total} frame{data.total === 1 ? "" : "s"} for “{data.query}”</h2>
                  {data.total > data.items.length && <span className="mute">Best {data.items.length} shown</span>}
                </div>
                {chips.length > 0 && (
                  <p className="understood">
                    <span className="mute">Understood as</span>
                    {chips.map((c) => <span key={c} className="chip static">{c}</span>)}
                  </p>
                )}
                {data.relaxed.length > 0 && (
                  <p className="note">
                    Nothing matched every detail, so {data.relaxed.map((r) => LABELS[r] || r).join(" and ").toLowerCase()} was not required.
                  </p>
                )}
                {data.items.length === 0 ? (
                  <div className="empty">
                    No frames match that yet. Try fewer details, or <Link to="/frames">browse the catalogue</Link>.
                  </div>
                ) : (
                  <div className="grid">{data.items.map((p) => <ProductCard key={p.id} p={p} why={p.why} match={p.match} />)}</div>
                )}
                <p className="note">
                  Results combine meaning (MiniLM embeddings of each frame and its reviews), keywords and model numbers, and
                  the filters understood from your words. Similar colours of one model are shown once.
                </p>
              </>
            )}
          </div>
        </section>
      )}
    </>
  );
}
