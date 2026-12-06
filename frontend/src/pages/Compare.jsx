// The compare page (/compare): up to five frames side by side, with their
// front outlines drawn on top of each other (ShapeOverlay).
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, mm, priceText } from "../api.js";
import { MAX_COMPARE, useCompare } from "../compare.jsx";
import { ErrorNote, Loading, SearchBar, Stars } from "../components/bits.jsx";
import ShapeOverlay, { SHAPE_COLOURS } from "../components/ShapeOverlay.jsx";
import { themeName } from "../components/Insights.jsx";

const ROWS = [
  ["Brand", (p) => p.brand],
  ["Model", (p) => p.model],
  ["Price", (p) => priceText(p), (p) => p.price, "low"],
  ["Rating", (p) => (p.rating.count ? <><Stars value={p.rating.average} /> {p.rating.average.toFixed(1)} ({p.rating.count})</> : "No reviews"), (p) => p.rating.average, "high"],
  ["Shape", (p) => p.shape || "Not listed"],
  ["Material", (p) => p.material],
  ["Colour", (p) => p.colour],
  ["For", (p) => p.gender],
  ["Fit", (p) => p.fit],
  ["Weight", (p) => p.weight_class || "–"],
  ["Nose pads", (p) => p.nose_pad || "Not stated"],
  ["Suited to", (p) => p.activities || "–"],
  ["Comfort", (p) => (p.rating.comfort ? `${p.rating.comfort.toFixed(1)} / 5` : "No reviews"), (p) => p.rating.comfort, "high"],
  ["Reviews positive", (p) => (p.insights ? `${p.insights.positive_pct}%` : "No reviews"), (p) => p.insights?.positive_pct, "high"],
  ["Main praise", (p) => (p.insights?.praise?.[0] ? themeName(p.insights.praise[0].theme) : "–")],
  ["Main complaint", (p) => (p.insights?.complaints?.[0] ? themeName(p.insights.complaints[0].theme) : "None")],
  ["For sport", (p) => (p.rating.sports_use ? `${p.rating.sports_use.toFixed(1)} / 5` : "Not rated"), (p) => p.rating.sports_use, "high"],
  ["Lens width", (p) => mm(p.lens_width), (p) => p.lens_width],
  ["Bridge", (p) => mm(p.bridge), (p) => p.bridge],
  ["Temple", (p) => mm(p.temple), (p) => p.temple],
  ["Lens height", (p) => mm(p.lens_height), (p) => p.lens_height],
  ["Frame width", (p) => (p.frame_width ? `about ${mm(p.frame_width)}` : "–"), (p) => p.frame_width],
  ["Colours", (p) => p.colour_count || 1],
  ["Made in", (p) => p.made_in || "–"],
];

export default function Compare() {
  const [params] = useSearchParams();
  const { items, remove } = useCompare();
  const ids = (params.get("ids") || items.map((i) => i.id).join(",")).split(",").filter(Boolean).slice(0, MAX_COMPARE);
  const key = ids.join(",");
  const [res, setRes] = useState(null);
  const data = res?.items;
  const [error, setError] = useState(null);

  useEffect(() => {
    if (ids.length < 2) { setRes(null); return; }
    setError(null);
    api.compare(ids).then(setRes).catch((e) => setError(e.message));
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  if (ids.length < 2) {
    return (
      <section className="band">
        <div className="wrap narrow">
          <h1 className="h1-sm">Compare frames</h1>
          <p className="lead">
            {ids.length === 1 ? "You have picked one frame. " : ""}Press <b>Compare</b> on two to {MAX_COMPARE} frames to see them side by side.
            Find them by search or in the <Link to="/frames">catalogue</Link>.
          </p>
          <SearchBar />
        </div>
      </section>
    );
  }

  return (
    <section className="band cmp">
      <div className="wrap">
        {error ? <ErrorNote error={error} /> : !data ? <Loading /> : (
          <>
            <div className="rhead">
              <h1 className="h1-sm">{data.length === 2 ? `Compare ${data.map((p) => p.name).join(" and ")}` : `Comparing ${data.length} frames`}</h1>
              <span className="mute">Differences are marked in bold</span>
            </div>
            <ShapeOverlay key={key} items={data} silhouettes={res.silhouettes} similarity={res.similarity} />
            <div className="scroll cmpbox">
              <table className={`cols-${data.length}`}>
                <thead>
                  <tr>
                    <th scope="col"><span className="sr">Detail</span></th>
                    {data.map((p) => (
                      <th scope="col" key={p.id}>
                        <Link to={`/frames/${p.id}`} className="cw"><img src={p.images?.[0]?.large || p.thumbnail} alt="" /></Link>
                        <div className="mute small">
                          {res.silhouettes?.[String(p.id)] && <span className="dot" style={{ background: SHAPE_COLOURS[data.indexOf(p)] }} />}
                          {p.brand}
                        </div>
                        <Link to={`/frames/${p.id}`} className="nm serif">{p.name}</Link>
                        {items.some((i) => i.id === p.id) && (
                          <div><button className="linkish small" onClick={() => remove(p.id)}>Remove</button></div>
                        )}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {ROWS.map(([label, show, val, better]) => {
                    const differ = new Set(data.map((p) => String(val ? val(p) : show(p)))).size > 1;
                    let best = null;
                    if (better && val) {
                      const nums = data.map(val).filter((v) => v !== null && v !== undefined);
                      if (nums.length === data.length && new Set(nums).size > 1)
                        best = better === "low" ? Math.min(...nums) : Math.max(...nums);
                    }
                    return (
                      <tr key={label} className={differ ? "diff" : ""}>
                        <th scope="row">{label}</th>
                        {data.map((p) => (
                          <td key={p.id} className="num">
                            {show(p) ?? "–"}
                            {best !== null && val(p) === best && <span className="best">{better === "low" ? "lower" : "higher"}</span>}
                          </td>
                        ))}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="note">Measurements are from each brand’s product page. Fit is the brand’s stated fit, or estimated from the frame width (2 × lens + bridge).</p>
          </>
        )}
      </div>
    </section>
  );
}
