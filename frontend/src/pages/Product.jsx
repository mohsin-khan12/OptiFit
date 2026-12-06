// The product page (/frames/:id): photos, facts, other colours, review
// insights, the reviews and the form to write one.
import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, mm, money, priceText } from "../api.js";
import Insights from "../components/Insights.jsx";
import { useCompare } from "../compare.jsx";
import { ErrorNote, Loading, Stars } from "../components/bits.jsx";
import { SaveButton } from "../favorites.jsx";
import { useAuth } from "../auth.jsx";

export default function Product() {
  const { id } = useParams();
  const [p, setP] = useState(null);
  const [error, setError] = useState(null);
  const { has, toggle, full, max } = useCompare();

  // Loads the frame; called again after a review is posted, to refresh the rating and insights.
  const load = () => api.product(id).then(setP).catch((e) => setError(e.message));
  useEffect(() => { setP(null); setError(null); load(); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  if (error) return <section className="band"><div className="wrap"><ErrorNote error={error} /></div></section>;
  if (!p) return <section className="band"><div className="wrap"><Loading /></div></section>;
  const on = has(p.id);

  // The facts table: [label, value] pairs; rows with no value are left out.
  const details = [
    ["Model", p.model],
    ["Colour", p.colour],
    ["Shape", p.shape_detail && p.shape_detail !== p.shape ? `${p.shape} (${p.shape_detail})` : p.shape],
    ["Material", p.material],
    ["Frame", p.frame_type],
    ["For", p.gender],
    ["Fit", p.fit && `${p.fit}${p.fit_source === "frame width" ? " (from frame width)" : ""}`],
    ["Weight", p.weight_class && `${p.weight_class}${p.weight_source === "material" ? " (from material)" : ""}`],
    ["Nose pads", p.nose_pad],
    ["Suited to", p.activities],
    ["Lens height", p.lens_height && mm(p.lens_height)],
    ["Frame width", p.frame_width && `about ${mm(p.frame_width)}`],
    ["Sizes", p.sizes_available],
    ["Colours", p.colours_available],
    ["Collection", p.collection],
    ["Made in", p.made_in],
    ["Blue light lenses", p.blue_block === null ? null : p.blue_block ? "Yes" : "No"],
    ["Sun clip-on", p.clip_on === null ? null : p.clip_on ? "Included" : "No"],
  ].filter(([, v]) => v);

  return (
    <>
      <section className="band">
        <div className="wrap">
          <nav className="crumbs mute" aria-label="Breadcrumb">
            <Link to="/frames">Frames</Link> / <Link to={`/frames?brand=${encodeURIComponent(p.brand)}`}>{p.brand}</Link> / {p.name}
          </nav>
          <div className="detail">
            <Gallery key={p.id} images={p.images} name={`${p.brand} ${p.name}`} fallback={p.thumbnail} />
            <div className="dinfo">
              <div className="mute">{p.brand}</div>
              <h1 className="pname">{p.name}</h1>
              <div>
                {p.rating.count ? (
                  <a href="#reviews" className="plain"><Stars value={p.rating.average} /> {p.rating.average.toFixed(1)} from {p.rating.count} review{p.rating.count === 1 ? "" : "s"}</a>
                ) : <span className="mute">No reviews yet</span>}
              </div>
              <p className="price big">
                {priceText(p)}
                {p.price_full ? <span className="was"> {money(p.price_full)}</span> : null}
              </p>
              <p className="mute desc">{p.description}</p>
              <div className="specs">
                <div><span className="mute">Lens</span><b>{mm(p.lens_width)}</b></div>
                <div><span className="mute">Bridge</span><b>{mm(p.bridge)}</b></div>
                <div><span className="mute">Temple</span><b>{mm(p.temple)}</b></div>
              </div>
              <div className="acts">
                <button className="btn p" onClick={() => toggle(p)} aria-pressed={on} disabled={!on && full}>{on ? "In compare ✓" : full ? `Compare full (${max})` : "Add to compare"}</button>
                <SaveButton p={p} big />
                <a className="btn s" href="#write-review">Write a review</a>
                {p.link && <a className="ulink" href={p.link} target="_blank" rel="noreferrer">View on {p.brand} site ↗</a>}
              </div>
              <dl className="dl">
                {details.map(([k, v]) => (
                  <div key={k}><dt>{k}</dt><dd>{v}</dd></div>
                ))}
              </dl>
            </div>
          </div>
        </div>
      </section>

      {p.siblings.length > 0 && (
        <section className="band sec">
          <div className="wrap">
            <div className="rhead"><h2>Also in other colours</h2><span className="mute">{p.siblings.length + 1} versions of {p.model}</span></div>
            <div className="siblings">
              {p.siblings.map((s) => (
                <Link key={s.id} to={`/frames/${s.id}`} className="sib">
                  <span className="well">{s.image && <img src={s.image} alt="" loading="lazy" />}</span>
                  <span>{s.colour || "Colour not listed"}</span>
                  <span className="mute">{money(s.price)} · {s.lens_width ? `${s.lens_width}-${s.bridge}` : ""}</span>
                </Link>
              ))}
            </div>
          </div>
        </section>
      )}

      {/* key: a new frame (for example another colour) starts with a fresh list and empty form */}
      <Reviews key={p.id} product={p} onAdded={load} />
    </>
  );
}

// Photos of the frame. Photos are grouped by colourway (variant); the arrows
// and thumbnails move through the photos of the chosen colourway.
function Gallery({ images, name, fallback }) {
  // [[variant, [photos]], ...] in the order the server sent them.
  const variants = useMemo(() => {
    const map = new Map();
    images.forEach((img) => {
      if (!map.has(img.variant)) map.set(img.variant, []);
      map.get(img.variant).push(img);
    });
    return [...map.entries()];
  }, [images]);
  const [variant, setVariant] = useState(variants[0]?.[0] ?? "");
  const [idx, setIdx] = useState(0);
  const shown = variants.find(([v]) => v === variant)?.[1] || [];
  const current = shown[idx] || shown[0];

  return (
    <div className="gallery">
      <div className="dpic">
        {current ? <img src={current.large} alt={`${name}, view ${idx + 1}`} /> : fallback ? <img src={fallback} alt={name} /> : null}
        {shown.length > 1 && (
          <>
            <button className="gnav prev" aria-label="Previous image" onClick={() => setIdx((idx - 1 + shown.length) % shown.length)}>‹</button>
            <button className="gnav next" aria-label="Next image" onClick={() => setIdx((idx + 1) % shown.length)}>›</button>
          </>
        )}
      </div>
      {shown.length > 1 && (
        <div className="thumbs" role="list">
          {shown.map((img, i) => (
            <button key={img.url} role="listitem" className={i === idx ? "on" : ""} onClick={() => setIdx(i)} aria-label={`View ${i + 1}`}>
              <img src={img.thumb} alt="" loading="lazy" />
            </button>
          ))}
        </div>
      )}
      {variants.length > 1 && (
        <div className="variants">
          <span className="mute">{variants.length} colourways</span>
          <div className="thumbs">
            {variants.map(([v, imgs]) => (
              <button key={v} className={v === variant ? "on" : ""} title={`Colour ${v}`} onClick={() => { setVariant(v); setIdx(0); }}>
                <img src={imgs[0].thumb} alt={`Colour ${v}`} loading="lazy" />
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// The reviews section: star summary, the form, the insights and the list.
function Reviews({ product, onAdded }) {
  const [sort, setSort] = useState("newest");
  const [list, setList] = useState(null);
  const [reload, setReload] = useState(0); // bumped after posting, to fetch the list again
  useEffect(() => { api.reviews(product.id, sort).then((r) => setList(r.items)).catch(() => setList([])); }, [product.id, sort, reload]);
  const { count, average, distribution, comfort, sports_use, sports_use_count, age_effect } = product.rating;
  const ageTotal = Object.values(age_effect || {}).reduce((a, b) => a + b, 0);

  return (
    <section className="band sec" id="reviews">
      <div className="wrap revs">
        <div>
          <h2>What people say</h2>
          {count ? (
            <>
              <p className="avg"><span className="serif">{average.toFixed(1)}</span> <Stars value={average} /></p>
              <div className="mute" style={{ marginBottom: 14 }}>{count} review{count === 1 ? "" : "s"}</div>
              <div className="bars">
                {[5, 4, 3, 2, 1].map((star) => [star, distribution[star] || 0]).map(([star, n]) => (
                  <div className="bar" key={star}>
                    <span>{star} ★</span>
                    <i><span style={{ width: `${count ? (100 * n) / count : 0}%` }} /></i>
                    <span className="mute">{n}</span>
                  </div>
                ))}
              </div>
              <dl className="scores">
                <div><dt>Comfort</dt><dd><Stars value={comfort} /> {comfort?.toFixed(1)}</dd></div>
                <div><dt>For sport</dt><dd>{sports_use ? <><Stars value={sports_use} /> {sports_use.toFixed(1)} <span className="mute">({sports_use_count})</span></> : <span className="mute">Not rated</span>}</dd></div>
                {ageTotal > 0 && (
                  <div><dt>Looks</dt><dd>{Object.entries(age_effect).map(([k, n]) => `${Math.round((100 * n) / ageTotal)}% ${k === "No change" ? "no change" : k.toLowerCase()}`).join(" · ")}</dd></div>
                )}
              </dl>
            </>
          ) : <p className="mute">No reviews yet. Be the first.</p>}
          <ReviewForm productId={product.id} onAdded={() => { setSort("newest"); setReload((x) => x + 1); onAdded(); }} />
        </div>
        <div>
          <Insights productId={product.id} insights={product.insights} count={count} />
          {list && list.length > 0 && (
            <div className="rv-head">
              <label className="mute" htmlFor="rsort">Sort</label>
              <select id="rsort" value={sort} onChange={(e) => setSort(e.target.value)}>
                <option value="newest">Newest</option>
                <option value="highest">Highest rated</option>
                <option value="lowest">Lowest rated</option>
              </select>
            </div>
          )}
          {!list ? <Loading /> : (
            <div className="rlist">
              {list.map((r) => (
                <article className="rv" key={r.id}>
                  <Stars value={r.rating} />
                  {r.title && <h3>{r.title}</h3>}
                  <div className="mute small">
                    <b className="ink">{r.author}</b>
                    {r.age_group ? ` · aged ${ageLabel(r.age_group)}` : ""}
                    {r.face_width ? ` · ${r.face_width} face` : ""} · {new Date(r.created_at).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}
                    {r.is_sample ? <span className="badge">sample</span> : null}
                  </div>
                  <div className="rtags">
                    <span>Comfort {r.comfort}/5</span>
                    {r.sports_use ? <span>Sport {r.sports_use}/5</span> : null}
                    {r.age_effect ? <span>{r.age_effect === "No change" ? "No change in age" : `Looks ${r.age_effect.toLowerCase()}`}</span> : null}
                    {r.sentiment ? <span className={`sent ${r.sentiment}`}>{r.sentiment[0].toUpperCase() + r.sentiment.slice(1)}</span> : null}
                  </div>
                  {r.body && <p>{r.body}</p>}
                </article>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

// The form to write a review, posted under the logged-in username.
function ReviewForm({ productId, onAdded }) {
  const { user } = useAuth();
  const empty = { rating: 0, comfort: 0, sports_use: 0, age_effect: "", age_group: "", body: "", face_width: "" };
  const [form, setForm] = useState(empty);
  const [state, setState] = useState({ busy: false, error: null, done: false });
  // set("body") gives an onChange handler that copies the typed text into form.body.
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault(); // stay on the page instead of the browser's own form submit
    // The three required answers; the server checks them again.
    if (!form.rating) return setState({ ...state, error: "Please choose a star rating." });
    if (!form.comfort) return setState({ ...state, error: "Please rate the comfort." });
    if (!form.age_group) return setState({ ...state, error: "Please choose your age group." });
    setState({ busy: true, error: null, done: false });
    try {
      // Empty optional answers are sent as null ("not answered").
      await api.addReview(productId, {
        ...form, body: form.body.trim() || null, face_width: form.face_width || null,
        sports_use: form.sports_use || null, age_effect: form.age_effect || null,
      });
      setForm(empty);
      setState({ busy: false, error: null, done: true });
      onAdded();
    } catch (err) {
      setState({ busy: false, error: err.message, done: false });
    }
  };

  return (
    <form className="rform" id="write-review" onSubmit={submit}>
      <h3>Write a review</h3>
      {user && <p className="mute small">Posting as <b className="ink">{user.username}</b></p>}
      <RateRow label="Overall" value={form.rating} onChange={(n) => setForm({ ...form, rating: n })} />
      <RateRow label="Comfort" value={form.comfort} onChange={(n) => setForm({ ...form, comfort: n })} />
      <RateRow label="For sport" value={form.sports_use} onChange={(n) => setForm({ ...form, sports_use: n === form.sports_use ? 0 : n })}
        hint="optional, leave empty if you have not tried" />
      <AgeEffect value={form.age_effect} onChange={(a) => setForm({ ...form, age_effect: a })} />
      <label>Your age group
        <select required value={form.age_group} onChange={set("age_group")}>
          <option value="" disabled>Choose…</option>
          {AGE_GROUPS.map((a) => <option key={a} value={a}>{ageLabel(a)}</option>)}
        </select>
      </label>
      <label>Review <span className="mute">(optional)</span><textarea minLength={10} maxLength={2000} rows={4} value={form.body} onChange={set("body")}
        placeholder="How do they fit and feel? Weight, comfort, colour…" /></label>
      <label>Your face width
        <select value={form.face_width} onChange={set("face_width")}>
          <option value="">Prefer not to say</option>
          <option>Narrow</option><option>Medium</option><option>Wide</option>
        </select>
      </label>
      <button className="btn p" disabled={state.busy}>{state.busy ? "Posting…" : "Post review"}</button>
      {state.error && <p className="error" role="alert">{state.error}</p>}
      {state.done && <p className="ok" role="status">Thanks! Your review is live and searchable.</p>}
    </form>
  );
}

export const AGE_GROUPS = ["10-20", "20-30", "30-40", "40-50", "50-60", "60-70", "70+"];
export const ageLabel = (a) => (a === "70+" ? "70 and over" : a.replace("-", "–"));
const AGE_EFFECT_STEPS = ["Younger", "No change", "Older"];

/** Younger / no different / older as a three-step slider; untouched means "not answered". */
function AgeEffect({ value, onChange }) {
  const idx = AGE_EFFECT_STEPS.indexOf(value);
  return (
    <div className={`agefx ${idx < 0 ? "unset" : ""}`}>
      <label htmlFor="agefx">Do they make you look… <span className="mute small">{idx < 0 ? "(optional, move the slider)" : ""}</span></label>
      <input id="agefx" type="range" min={0} max={2} step={1} value={idx < 0 ? 1 : idx}
             aria-valuetext={idx < 0 ? "not answered" : AGE_EFFECT_STEPS[idx]}
             onChange={(e) => onChange(AGE_EFFECT_STEPS[Number(e.target.value)])}
             onClick={(e) => idx < 0 && onChange(AGE_EFFECT_STEPS[Number(e.target.value)])} />
      <div className="agefx-ends small">
        {["younger", "no different", "older"].map((t, i) => <span key={t} className={i === idx ? "on" : "mute"}>{t}</span>)}
      </div>
      {idx >= 0 && <button type="button" className="linkish small" onClick={() => onChange("")}>Clear</button>}
    </div>
  );
}

// One row of five clickable stars.
function RateRow({ label, value, onChange, hint }) {
  return (
    <div className="raterow">
      <span>{label}{hint && <span className="mute small"> ({hint})</span>}</span>
      <div className="rate" role="radiogroup" aria-label={`${label} rating`}>
        {[1, 2, 3, 4, 5].map((n) => (
          <button type="button" key={n} role="radio" aria-checked={value === n} aria-label={`${label}: ${n} of 5`}
            className={n <= value ? "on" : ""} onClick={() => onChange(n)}>★</button>
        ))}
      </div>
    </div>
  );
}
