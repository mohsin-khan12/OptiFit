import { useEffect, useId, useRef, useState } from "react";

/*
 * The OptiFit mascot: a seal mitted ragdoll kitten in oversized glasses.
 * Cream coat, seal-brown points (ears, mask, tail), blue eyes, a black nose,
 * and white mittens with the grey-brown of the leg showing above them.
 *
 * Plain SVG, animated with CSS (see .kitten in styles.css). `mood` picks the pose:
 *   ask   – head tilts, curious: "Are you friendly?"
 *   happy – ears up, big smile, a little wave
 *   no    – turns away with eyes shut, ears back, tail flicks
 *   shy   – mittens over the glasses (while a password is typed)
 *   idle  – sitting calmly
 * `still` turns every animation off (the logo). The pupils follow the pointer.
 */

const C = {
  cream: "#f6eddf",
  creamShade: "#e8dac4",
  point: "#5b4337", // seal point
  pointDark: "#3a2a22",
  leg: "#9b8576", // greyish-brown above the white mittens
  white: "#ffffff",
  eye: "#4f97d8",
  eyeDark: "#1f5d99",
  ear: "#f2b8b5",
  frame: "#1c1c1e",
};

export default function Kitten({ mood = "idle", still = false, size = 220, title, className = "" }) {
  const ref = useRef(null);
  const uid = useId().replace(/:/g, "");
  const id = (name) => `kt-${name}-${uid}`;
  const [look, setLook] = useState({ x: 0, y: 0 });

  useEffect(() => {
    if (still) return undefined;
    const onMove = (e) => {
      const box = ref.current?.getBoundingClientRect();
      if (!box) return;
      const dx = e.clientX - (box.left + box.width / 2);
      const dy = e.clientY - (box.top + box.height * 0.42);
      const d = Math.hypot(dx, dy) || 1;
      const k = Math.min(1, d / 300);
      setLook({ x: (dx / d) * 3.2 * k, y: (dy / d) * 2.6 * k });
    };
    window.addEventListener("pointermove", onMove);
    return () => window.removeEventListener("pointermove", onMove);
  }, [still]);

  const open = mood !== "no" && mood !== "shy";
  const happy = mood === "happy";
  const pupil = { transform: `translate(${look.x}px, ${look.y}px)` };

  return (
    <svg ref={ref} viewBox="0 0 200 230" width={size} height={(size * 230) / 200}
      className={`kitten mood-${mood} ${still ? "still" : ""} ${className}`}
      role={title ? "img" : undefined} aria-label={title} aria-hidden={title ? undefined : true}>
      <defs>
        <radialGradient id={id("mask")} cx="50%" cy="48%" r="55%">
          <stop offset="0" stopColor={C.point} stopOpacity="0.95" />
          <stop offset="0.55" stopColor={C.point} stopOpacity="0.55" />
          <stop offset="1" stopColor={C.point} stopOpacity="0" />
        </radialGradient>
        <radialGradient id={id("body")} cx="50%" cy="35%" r="70%">
          <stop offset="0" stopColor={C.cream} />
          <stop offset="1" stopColor={C.creamShade} />
        </radialGradient>
        <linearGradient id={id("tail")} x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" stopColor={C.leg} />
          <stop offset="1" stopColor={C.point} />
        </linearGradient>
      </defs>

      {/* tail, behind everything */}
      <g className="kt-tail">
        <path d="M138 198 C 174 198, 182 164, 170 134 C 164 118, 174 104, 182 108"
          fill="none" stroke={`url(#${id("tail")})`} strokeWidth="20" strokeLinecap="round" />
      </g>

      {/* body and white bib */}
      <g className="kt-body">
        <ellipse cx="100" cy="182" rx="50" ry="40" fill={`url(#${id("body")})`} />
        <path d="M74 150 Q100 200 126 150 Q118 176 100 182 Q82 176 74 150Z" fill={C.white} opacity="0.95" />
        {/* legs: grey-brown, then the white mittens */}
        <g className="kt-leg kt-leg-l">
          <rect x="68" y="176" width="22" height="40" rx="11" fill={C.leg} />
          <ellipse cx="79" cy="214" rx="14" ry="10" fill={C.white} />
          <path d="M73 219v-5M79 220v-6M85 219v-5" stroke={C.creamShade} strokeWidth="1.5" strokeLinecap="round" />
        </g>
        <g className="kt-leg kt-leg-r">
          <rect x="110" y="176" width="22" height="40" rx="11" fill={C.leg} />
          <ellipse cx="121" cy="214" rx="14" ry="10" fill={C.white} />
          <path d="M115 219v-5M121 220v-6M127 219v-5" stroke={C.creamShade} strokeWidth="1.5" strokeLinecap="round" />
        </g>
      </g>

      {/* head */}
      <g className="kt-head">
        {/* ears */}
        <g className="kt-ear kt-ear-l">
          <path d="M48 70 L40 14 Q42 10 47 13 L92 46 Z" fill={C.point} />
          <path d="M54 60 L49 26 L80 48 Z" fill={C.ear} opacity="0.75" />
        </g>
        <g className="kt-ear kt-ear-r">
          <path d="M152 70 L160 14 Q158 10 153 13 L108 46 Z" fill={C.point} />
          <path d="M146 60 L151 26 L120 48 Z" fill={C.ear} opacity="0.75" />
        </g>
        {/* fluffy head and cheeks */}
        <ellipse cx="100" cy="92" rx="64" ry="56" fill={C.cream} />
        <path d="M38 104 q-8 14 6 26 q4 -10 12 -12z M162 104 q8 14 -6 26 q-4 -10 -12 -12z" fill={C.cream} />
        {/* the ragdoll mask: dark round the eyes and nose */}
        <ellipse cx="100" cy="100" rx="52" ry="44" fill={`url(#${id("mask")})`} />
        <ellipse cx="77" cy="93" rx="21" ry="18" fill={C.pointDark} opacity="0.7" />
        <ellipse cx="123" cy="93" rx="21" ry="18" fill={C.pointDark} opacity="0.7" />
        {/* lighter muzzle and chin */}
        <ellipse cx="100" cy="124" rx="22" ry="14" fill={C.creamShade} opacity="0.9" />
        <ellipse cx="100" cy="133" rx="12" ry="7" fill={C.white} opacity="0.9" />

        {/* eyes: open (blue, pupils follow the pointer) or shut */}
        <g className="kt-eyes-open" style={{ opacity: open ? 1 : 0 }}>
          {[78, 122].map((cx) => (
            <g key={cx} className="kt-eye">
              <ellipse cx={cx} cy="93" rx={happy ? 11 : 10} ry={happy ? 11.5 : 11} fill={C.eye} />
              <g style={pupil} className="kt-pupil">
                <ellipse cx={cx} cy="93" rx="4.5" ry={happy ? 8 : 7} fill={C.eyeDark} />
                <ellipse cx={cx} cy="93" rx="3" ry={happy ? 6.5 : 5.5} fill="#0b0b0f" />
                <circle cx={cx + 3} cy="88" r="2.6" fill="#fff" />
                <circle cx={cx - 3} cy="97" r="1.2" fill="#fff" opacity="0.8" />
              </g>
            </g>
          ))}
        </g>
        <g className="kt-eyes-shut" style={{ opacity: open ? 0 : 1 }} fill="none" stroke={C.pointDark}
          strokeWidth="3" strokeLinecap="round">
          {mood === "no"
            ? <><path d="M68 95 q10 -6 20 0" /><path d="M112 95 q10 -6 20 0" /></>
            : <><path d="M68 92 q10 7 20 0" /><path d="M112 92 q10 7 20 0" /></>}
        </g>

        {/* black nose, mouth, whiskers */}
        <path d="M93 114 h14 q1 0 0 2 l-6 6 q-1 1 -2 0 l-6 -6 q-1 -2 0 -2z" fill="#111" />
        <g fill="none" stroke={C.pointDark} strokeWidth="2" strokeLinecap="round">
          {happy ? (
            <path d="M90 125 q10 14 20 0 q-10 4 -20 0z" fill="#d9686f" stroke={C.pointDark} />
          ) : mood === "no" ? (
            <path d="M93 129 q7 -4 14 0" />
          ) : (
            <path d="M100 122 v3 q-5 6 -10 1 M100 125 q5 6 10 1" />
          )}
        </g>
        <g className="kt-whiskers" stroke="#fffaf2" strokeWidth="1.4" strokeLinecap="round" opacity="0.9">
          <path d="M80 120 L46 114 M80 124 L47 126 M80 128 L50 137" />
          <path d="M120 120 L154 114 M120 124 L153 126 M120 128 L150 137" />
        </g>
        {happy && <g fill="#ef8f95" opacity="0.45"><ellipse cx="62" cy="116" rx="8" ry="4" /><ellipse cx="138" cy="116" rx="8" ry="4" /></g>}

        {/* the oversized glasses */}
        <g className="kt-glasses">
          <path d="M53 86 L36 78 M147 86 L164 78" stroke={C.frame} strokeWidth="4" strokeLinecap="round" />
          <circle cx="77" cy="93" r="24" fill="#cfe6ff" fillOpacity="0.16" stroke={C.frame} strokeWidth="5" />
          <circle cx="123" cy="93" r="24" fill="#cfe6ff" fillOpacity="0.16" stroke={C.frame} strokeWidth="5" />
          <path d="M94 88 q6 -6 12 0" fill="none" stroke={C.frame} strokeWidth="4.5" strokeLinecap="round" />
          <path className="kt-glint" d="M62 82 q6 -8 14 -9 M108 82 q6 -8 14 -9" stroke="#fff" strokeWidth="2.6"
            strokeLinecap="round" fill="none" opacity="0.75" />
        </g>
      </g>

      {/* mittens that come up over the glasses when shy */}
      <g className="kt-paws-up">
        <g className="kt-pawup kt-pawup-l">
          <rect x="62" y="96" width="24" height="70" rx="12" fill={C.leg} />
          <ellipse cx="75" cy="96" rx="21" ry="17" fill={C.white} />
          <path d="M66 92v6M74 90v7M82 92v6" stroke={C.creamShade} strokeWidth="1.6" strokeLinecap="round" />
        </g>
        <g className="kt-pawup kt-pawup-r">
          <rect x="114" y="96" width="24" height="70" rx="12" fill={C.leg} />
          <ellipse cx="125" cy="96" rx="21" ry="17" fill={C.white} />
          <path d="M118 92v6M126 90v7M134 92v6" stroke={C.creamShade} strokeWidth="1.6" strokeLinecap="round" />
        </g>
      </g>
    </svg>
  );
}

/** Just the head, for the logo next to "OptiFit". */
export function KittenMark({ size = 34 }) {
  return (
    <span className="kitten-mark" style={{ width: size, height: size }} aria-hidden="true">
      <Kitten still mood="idle" size={size * 1.5} />
    </span>
  );
}
