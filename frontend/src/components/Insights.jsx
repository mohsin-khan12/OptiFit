// The review insights on a product page: sentiment bars, themes, top praise
// and complaints, results by age group, and the optional one-line summary.
import { useEffect, useState } from "react";
import { api } from "../api.js";

const THEME_NAMES = { comfort: "Comfort", fit: "Fit", weight: "Weight", durability: "Build quality", style: "Looks", value: "Value" };
export const themeName = (t) => THEME_NAMES[t] || t;

function Split({ pos, neu, neg, label }) {
  const total = pos + neu + neg || 1;
  return (
    <i className="split" role="img" aria-label={label}>
      <span className="pos" style={{ width: `${(100 * pos) / total}%` }} />
      <span className="neu" style={{ width: `${(100 * neu) / total}%` }} />
      <span className="neg" style={{ width: `${(100 * neg) / total}%` }} />
    </i>
  );
}

function Quotes({ title, items, kind }) {
  if (!items?.length) return null;
  return (
    <div className={`quotes ${kind}`}>
      <h4 className="small">{title}</h4>
      {items.map((q) => (
        <blockquote key={q.quote}>
          <span className="chip">{themeName(q.theme)}</span> “{q.quote.replace(/\.$/, "")}”
          <span className="mute small"> · {q.count} mention{q.count === 1 ? "" : "s"}</span>
        </blockquote>
      ))}
    </div>
  );
}

/** Sentiment mix, Claude summary (if set up), top praise and complaints, theme bars. */
export default function Insights({ productId, insights, count }) {
  const [summary, setSummary] = useState(null);
  useEffect(() => {
    setSummary(null);
    if (count) api.reviewSummary(productId).then(setSummary).catch(() => setSummary(null));
  }, [productId, count]);
  if (!insights) return null;
  const { positive_pct, neutral_pct, negative_pct, themes, praise, complaints } = insights;

  return (
    <div className="insights">
      <div className="ins-head">
        <h3>Review insights</h3>
        <span className="mute small">from {insights.count} review{insights.count === 1 ? "" : "s"}</span>
      </div>
      <p className="ins-mix"><b className="serif">{positive_pct}%</b> positive
        <span className="mute"> · {neutral_pct}% neutral · {negative_pct}% negative</span></p>
      <Split pos={positive_pct} neu={neutral_pct} neg={negative_pct}
             label={`${positive_pct}% positive, ${neutral_pct}% neutral, ${negative_pct}% negative`} />
      {summary?.available && <p className="ins-summary">{summary.summary} <span className="mute small">Summary by Claude</span></p>}
      <Quotes title="Most praised" items={praise} kind="good" />
      <Quotes title="Main complaints" items={complaints} kind="bad" />
      {themes.length > 0 && (
        <div className="themes">
          <h4 className="small">What reviews talk about</h4>
          {themes.map((t) => (
            <div className="theme" key={t.theme}>
              <span>{themeName(t.theme)}</span>
              <Split pos={t.positive} neu={t.neutral} neg={t.negative}
                     label={`${themeName(t.theme)}: ${t.positive} positive, ${t.neutral} neutral, ${t.negative} negative mentions`} />
              <span className="mute small">{t.mentions}</span>
            </div>
          ))}
          <div className="legend small mute">
            <span><i className="sw pos" /> positive</span><span><i className="sw neu" /> neutral</span><span><i className="sw neg" /> negative</span>
          </div>
        </div>
      )}
      {insights.by_age?.length > 0 && (
        <div className="byage">
          <h4 className="small">By age group</h4>
          <table>
            <thead><tr><th scope="col">Age</th><th scope="col">Reviews</th><th scope="col">Sentiment</th><th scope="col">Liked most</th><th scope="col">Main complaint</th></tr></thead>
            <tbody>
              {insights.by_age.map((g) => (
                <tr key={g.age_group}>
                  <th scope="row">{g.age_group === "70+" ? "70+" : g.age_group.replace("-", "–")}</th>
                  <td>{g.count}</td>
                  <td className="byage-bar">
                    <Split pos={g.positive_pct} neu={g.neutral_pct} neg={g.negative_pct}
                           label={`${g.positive_pct}% positive, ${g.neutral_pct}% neutral, ${g.negative_pct}% negative`} />
                    <span className="small">{g.positive_pct}% positive</span>
                  </td>
                  <td>{g.praise ? themeName(g.praise) : "–"}</td>
                  <td>{g.complaint ? themeName(g.complaint) : "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mute small ins-note">Sentiment and themes come from language models running on this site’s server, not from the star ratings. Most reviews here are generated samples.</p>
    </div>
  );
}
