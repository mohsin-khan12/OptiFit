// The price check on the Saved page: asks the server for AED prices of the
// saved frames at three UAE retailers and shows them in a table.
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, money } from "../api.js";

const aed = (n) => `AED ${n.toLocaleString("en-US", { maximumFractionDigits: 2 })}`;
const time = (iso) =>
  new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

// "Price check": looks up the saved frames at three UAE retailers via Claude web search.
export default function PriceCheck({ count }) {
  const [state, setState] = useState({ busy: false, data: null, error: null });

  const run = async (refresh = false) => {
    setState({ busy: true, data: state.data, error: null });
    try {
      setState({ busy: false, data: await api.priceCheck(refresh), error: null });
    } catch (e) {
      setState({ busy: false, data: null, error: e.message });
    }
  };

  const data = state.data;
  return (
    <section className="pcheck" aria-live="polite">
      <div className="rhead">
        <div>
          <h2>Price check in the UAE</h2>
          <p className="mute small">
            Yateem Optician, Magrabi and Dubai Optical. Prices are found by web search with Claude, so
            open the link to confirm before you buy.
          </p>
        </div>
        <div className="pc-acts">
          {data && !state.busy && (
            <button className="linkish small" onClick={() => run(true)}>Check again now</button>
          )}
          <button className="btn p" onClick={() => run(false)} disabled={state.busy || !count}>
            {state.busy ? `Checking ${count} frame${count === 1 ? "" : "s"}…` : "Price check"}
          </button>
        </div>
      </div>
      {state.busy && <p className="mute small">This takes about 20 to 40 seconds. The shops are searched in parallel.</p>}
      {state.error && <p className="error" role="alert">{state.error}</p>}
      {data && !data.configured && (
        <p className="error" role="alert">Price check is not set up yet: add <code>ANTHROPIC_API_KEY</code> to the <code>.env</code> file and restart.</p>
      )}
      {data && data.configured && data.items.length > 0 && (
        <div className="scroll">
          <table className="pctable">
            <thead>
              <tr>
                <th scope="col">Frame</th>
                {data.retailers.map((r) => <th scope="col" key={r}>{r}</th>)}
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => {
                const p = item.product;
                const found = item.results.filter((r) => r.status === "found" && r.price_aed);
                const best = found.length > 1 ? Math.min(...found.map((r) => r.price_aed)) : null;
                return (
                  <tr key={item.product_id}>
                    <th scope="row">
                      {p ? <Link to={`/frames/${p.id}`}>{p.brand} {p.name}</Link> : `Frame ${item.product_id}`}
                      <div className="mute small">{p?.model} · our listing {p ? money(p.price) : ""}</div>
                      <div className="mute small">
                        Checked {time(item.checked_at)}{item.cached ? " (saved result)" : ""}
                      </div>
                      {item.error && <div className="error small">{item.error}</div>}
                    </th>
                    {data.retailers.map((name) => {
                      const r = item.results.find((x) => x.retailer === name);
                      return <td key={name}><Cell r={r} best={best} /></td>;
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Cell({ r, best }) {
  if (!r) return <span className="mute">–</span>;
  if (r.status === "error") return <span className="mute">Couldn’t check</span>;
  if (r.status === "not_found")
    return (
      <span className="mute">
        Not found{r.product_url ? <> · <a href={r.product_url} target="_blank" rel="noreferrer">page ↗</a></> : null}
      </span>
    );
  return (
    <div className={r.status === "different_model" ? "pc-diff" : ""}>
      <b className="pc-price">{aed(r.price_aed)}</b>
      {best !== null && r.price_aed === best && <span className="best">lowest</span>}
      <div className="small">
        {r.product_url ? <a href={r.product_url} target="_blank" rel="noreferrer">View at shop ↗</a> : <span className="mute">no link</span>}
      </div>
      <div className="mute small">
        {r.status === "different_model" ? `Different model: ${r.matched_model}` : r.matched_colour || ""}
        {r.confidence && r.confidence !== "high" ? ` · ${r.confidence} confidence` : ""}
      </div>
      {r.note && <div className="mute small">{r.note}</div>}
    </div>
  );
}
