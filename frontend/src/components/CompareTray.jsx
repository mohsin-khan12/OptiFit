import { Link, useLocation } from "react-router-dom";
import { useCompare } from "../compare.jsx";

// A slim bar at the bottom while frames are picked for comparison.
export default function CompareTray() {
  const { items, remove, clear, max } = useCompare();
  const { pathname } = useLocation();
  if (!items.length || pathname === "/compare") return null;
  return (
    <aside className="tray" aria-label="Frames to compare">
      <div className="wrap tray-in">
        <span className="mute">Compare</span>
        {items.map((i) => (
          <span key={i.id} className="tray-item">
            {i.image && <img src={i.image} alt="" />}
            <span className="tray-nm" title={`${i.brand} ${i.name}`}><b>{i.name}</b></span>
            <button aria-label={`Remove ${i.name}`} onClick={() => remove(i.id)}>×</button>
          </span>
        ))}
        <span className="mute">
          {items.length < 2 ? "Pick at least one more frame" : items.length < max ? `${items.length} of ${max}` : `${max} of ${max}, full`}
        </span>
        <span className="tray-acts">
          <button className="linkish" onClick={clear}>Clear</button>
          {items.length >= 2 && (
            <Link className="btn p" to={`/compare?ids=${items.map((i) => i.id).join(",")}`}>
              Compare now
            </Link>
          )}
        </span>
      </div>
    </aside>
  );
}
