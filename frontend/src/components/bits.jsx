// Small pieces used on several pages: the search bar, product cards, stars,
// loading and error messages.
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { priceText } from "../api.js";
import { useCompare } from "../compare.jsx";
import { SaveButton } from "../favorites.jsx";

export const EXAMPLES = [
  "lightweight round titanium frames under $400",
  "bold black square glasses for a wide face",
  "tortoiseshell cat eye for women",
  "sporty frames that stay put when running",
  "comfortable for long days at the screen",
  "OX8156",
];

export function Stars({ value, size }) {
  const r = Math.round(value || 0);
  return (
    <span className="stars" style={size ? { fontSize: size } : undefined}
      aria-label={value ? `${value.toFixed(1)} out of 5 stars` : "No ratings yet"}>
      {"★★★★★".slice(0, r)}
      <span className="off">{"★★★★★".slice(0, 5 - r)}</span>
    </span>
  );
}

export function SearchBar({ initial = "", autoFocus, chips = true, onSearch }) {
  const [q, setQ] = useState(initial);
  const navigate = useNavigate();
  useEffect(() => {
    setQ(initial);
  }, [initial]);
  const go = (text) => {
    const t = text.trim();
    if (!t) return;
    if (onSearch) onSearch(t);
    else navigate(`/search?q=${encodeURIComponent(t)}`);
  };
  return (
    <div>
      <form className="search" role="search" onSubmit={(e) => { e.preventDefault(); go(q); }}>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <circle cx="11" cy="11" r="7" />
          <path d="m20 20-3.5-3.5" />
        </svg>
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Describe the frames you want"
          placeholder="Try: lightweight round frames under $400"
          autoFocus={autoFocus}
        />
        <button type="submit">Search</button>
      </form>
      {chips && (
        <div className="chips">
          {EXAMPLES.map((e) => (
            <button key={e} type="button" className="chip" onClick={() => { setQ(e); go(e); }}>
              {e}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function ProductCard({ p, why, match }) {
  const { has, toggle, full, max } = useCompare();
  const on = has(p.id);
  return (
    <article className="card">
      <Link to={`/frames/${p.id}`} className="well" aria-label={`View ${p.brand} ${p.name}`}>
        {p.image ? <img src={p.image} alt="" loading="lazy" /> : <span className="mute">No image</span>}
      </Link>
      <SaveButton p={p} />
      {match && <MatchBadge m={match} />}
      <div className="br">{p.brand}</div>
      <div className="meta">
        <Link to={`/frames/${p.id}`} className="nm">{p.name}</Link>
        <span className="price">{priceText(p)}</span>
      </div>
      <div className="br small">
        {[p.shape, p.material, p.colour].filter(Boolean).join(" · ")}
        {p.weight_class === "Light" ? " · Light" : ""}
      </div>
      <div className="br small">
        {p.review_count ? (
          <>
            <Stars value={p.rating} /> {p.rating?.toFixed(1)} · {p.review_count} review{p.review_count === 1 ? "" : "s"}
          </>
        ) : (
          "No reviews yet"
        )}
        {p.variants > 1 ? ` · ${p.variants} colours` : ""}
      </div>
      {why && <Why why={why} />}
      <button className="cbtn" aria-pressed={on} onClick={() => toggle(p)} disabled={!on && full}
        title={!on && full ? `Compare holds ${max} frames. Remove one first.` : undefined}>
        {on ? "In compare ✓" : full ? `Compare full (${max})` : "Compare"}
      </button>
    </article>
  );
}

// "% match" = 60% the share of the query's asks the frame meets + 40% text relevance
// (or text relevance alone when the query asks for nothing specific); see search/match.py.
export function matchTooltip(m) {
  const lines = [];
  if (m.met.length) lines.push(`Has: ${m.met.join(", ")}`);
  if (m.missed.length) lines.push(`Missing: ${m.missed.join(", ")}`);
  lines.push(`Description and reviews: ${m.text}% relevant`);
  if (m.met.length || m.missed.length) lines.push("Score = 60% requirements met + 40% text relevance");
  return lines.join("\n");
}

function MatchBadge({ m }) {
  const level = m.percent >= 80 ? "hi" : m.percent >= 55 ? "mid" : "lo";
  return (
    <div className={`match ${level}`} title={matchTooltip(m)} tabIndex={0}
      aria-label={`${m.percent}% match. ${matchTooltip(m).replaceAll("\n", ". ")}`}>
      {m.percent}% match
    </div>
  );
}

function Why({ why }) {
  if (why.model) return <p className="why">Model number match</p>;
  if (why.review) return <p className="why">“{shorten(why.review, 110)}”</p>;
  if (why.terms?.length) return <p className="why">Matches: {why.terms.slice(0, 4).join(", ")}</p>;
  return null;
}

export const shorten = (s, n) => (s.length > n ? s.slice(0, n - 1).trimEnd() + "…" : s);

export function Loading({ label = "Loading" }) {
  return <div className="empty" role="status">{label}…</div>;
}

export function ErrorNote({ error }) {
  return <div className="empty error" role="alert">Something went wrong: {error}</div>;
}
