// Draws the front outlines (silhouettes, in mm) of the compared frames on top
// of each other as SVG, so their sizes and shapes can be compared directly.
import { useState } from "react";

// One colour per compared frame, in column order.
export const SHAPE_COLOURS = ["#2563eb", "#d1495b", "#14917f", "#d98a1c", "#7b5ea7"];

const GRID = 10; // mm between grid lines

function bounds(list) {
  let x = 60, y = 25;
  for (const s of list) for (const [px, py] of s.points) {
    x = Math.max(x, Math.abs(px));
    y = Math.max(y, Math.abs(py));
  }
  return { x: Math.ceil((x + 4) / GRID) * GRID, y: Math.ceil((y + 4) / GRID) * GRID };
}

function alike(score) {
  if (score >= 60) return "very alike";
  if (score >= 45) return "alike";
  if (score >= 25) return "somewhat different";
  return "very different";
}

/**
 * The compared frames' front outlines drawn over each other at true scale,
 * centred on the bridge. The shared slider fades from one frame to the next;
 * each frame also has its own slider to set just that outline's strength;
 * clicking a name hides or shows that frame.
 */
export default function ShapeOverlay({ items, silhouettes, similarity }) {
  const shown = items.map((p, i) => ({ p, i, s: silhouettes?.[String(p.id)] })).filter((x) => x.s);
  const [focus, setFocus] = useState(null); // null = all at full strength
  const [hidden, setHidden] = useState(() => new Set());
  // Strengths set with a frame's own slider, by frame id (0 to 1).
  // A frame that is not in here follows the shared slider.
  const [own, setOwn] = useState({});

  if (shown.length === 0) return null;
  const missing = items.filter((p) => !silhouettes?.[String(p.id)]);
  const b = bounds(shown.map((x) => x.s));
  const last = shown.length - 1;
  // Strength from the shared slider alone: all equal, or fading by distance.
  const shared = (k) => (focus === null ? 0.9 : Math.max(0.08, 1 - Math.abs(focus - k)));
  // A frame's own slider wins over the shared one.
  const opacity = (id, k) => own[id] ?? shared(k);
  // Moving the shared slider hands every frame back to it.
  const moveShared = (value) => { setFocus(value); setOwn({}); };
  const moveOwn = (id, value) => setOwn((o) => ({ ...o, [id]: value }));
  const resetAll = () => { setFocus(null); setOwn({}); };
  const anyOwn = Object.keys(own).length > 0;
  const name = (id) => items.find((p) => p.id === id)?.name;
  const colour = (id) => SHAPE_COLOURS[items.findIndex((p) => p.id === id)];
  const toggle = (id) => setHidden((h) => {
    const n = new Set(h);
    n.has(id) ? n.delete(id) : n.add(id);
    return n;
  });

  const lines = [];
  for (let x = -b.x; x <= b.x; x += GRID) lines.push(<line key={`x${x}`} x1={x} y1={-b.y} x2={x} y2={b.y} className={x === 0 ? "axis" : ""} />);
  for (let y = -b.y; y <= b.y; y += GRID) lines.push(<line key={`y${y}`} x1={-b.x} y1={y} x2={b.x} y2={y} className={y === 0 ? "axis" : ""} />);

  return (
    <div className="shapes">
      <div className="rhead">
        <h2 className="h2-sm">Front shape</h2>
        <span className="mute small">True size, lined up on the bridge. Grid squares are {GRID} mm.</span>
      </div>
      <div className="shape-grid">
        <svg viewBox={`${-b.x} ${-b.y} ${2 * b.x} ${2 * b.y}`} role="img"
             aria-label={`Front outlines of ${shown.map((x) => x.p.name).join(", ")} drawn over each other`}>
          <g className="grid">{lines}</g>
          {shown.map(({ p, i, s }, k) => !hidden.has(p.id) && (
            <g key={p.id} fill={SHAPE_COLOURS[i]} style={{ opacity: opacity(p.id, k), transition: "opacity .15s" }}>
              {s.points.map(([x, y], n) => <circle key={n} cx={x} cy={-y} r={0.45} />)}
            </g>
          ))}
        </svg>
        <div className="shape-side">
          <ul className="shape-legend">
            {shown.map(({ p, i, s }, k) => (
              <li key={p.id}>
                <button className={`linkish ${hidden.has(p.id) ? "off" : ""}`} onClick={() => toggle(p.id)}
                        aria-pressed={!hidden.has(p.id)} title={hidden.has(p.id) ? "Show" : "Hide"}>
                  <span className="dot" style={{ background: SHAPE_COLOURS[i] }} />
                  {p.name}
                </button>
                <span className="mute small"> {Math.round(s.width_mm)} × {Math.round(s.height_mm)} mm
                  {s.quality !== "good" && " · rough outline"}</span>
                {/* This frame's own slider: how strongly its outline is drawn. */}
                <input type="range" className="own" min={0} max={1} step={0.01}
                       value={opacity(p.id, k)} disabled={hidden.has(p.id)}
                       onChange={(e) => moveOwn(p.id, Number(e.target.value))}
                       aria-label={`Outline strength for ${p.name}`}
                       style={{ accentColor: SHAPE_COLOURS[i] }} />
              </li>
            ))}
          </ul>
          {shown.length > 1 && (
            <div className="fade">
              <label htmlFor="shape-fade" className="small">Fade between frames</label>
              <input id="shape-fade" type="range" min={0} max={last} step={0.01}
                     value={focus ?? last / 2} onChange={(e) => moveShared(Number(e.target.value))} />
              <div className="fade-ends small mute">
                <span>{shown[0].p.name}</span><span>{shown[last].p.name}</span>
              </div>
              {(focus !== null || anyOwn) && <button className="linkish small" onClick={resetAll}>Show all equally</button>}
            </div>
          )}
          {similarity?.length > 0 && (
            <div className="alike">
              <h3 className="small">Shape similarity</h3>
              <ul>
                {similarity.map((s) => (
                  <li key={`${s.a}-${s.b}`}>
                    <span className="dot" style={{ background: colour(s.a) }} />
                    <span className="dot" style={{ background: colour(s.b) }} />
                    <b>{s.score}%</b> <span className="small">{alike(s.score)}</span>
                    <div className="mute small">{name(s.a)} and {name(s.b)}: outlines {s.gap_mm} mm apart on average</div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
      <p className="note">
        Outlines are traced from each brand’s front photo and scaled with the stated lens width.
        A rough outline was scaled from the frame width or has no closed rims, so treat it as a guide.
        {missing.length > 0 && ` No outline for ${missing.map((p) => p.name).join(", ")}.`}
      </p>
    </div>
  );
}
