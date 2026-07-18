import { useEffect, useRef, useState } from "react";

/**
 * CompanyGraph
 * ─────────────
 * Force-directed node-link visualization of a company's knowledge graph
 * (Company → Persons, Intents, Campaigns).
 *
 * Pure SVG + a small hand-rolled physics loop — no d3 / react-force-graph
 * dependency required, so this drops straight into the existing project.
 *
 * Props:
 *   detail: { company, persons, intents, campaigns }  (same shape as api.getCompany)
 *   height: number (px) — optional, default 460
 */

const COLORS = {
  company:  { fill: "#00d98b", dim: "rgba(0,217,139,0.14)",  bd: "#00d98b" },
  person:   { fill: "#4d9fff", dim: "rgba(77,159,255,0.14)", bd: "#4d9fff" },
  intent:   { fill: "#f5a623", dim: "rgba(245,166,35,0.14)", bd: "#f5a623" },
  campaign: { fill: "#9b7fff", dim: "rgba(155,127,255,0.14)",bd: "#9b7fff" },
};

const RADIUS = { company: 36, person: 19, intent: 16, campaign: 16 };

function buildGraph(detail, domain) {
  const nodes = [];
  const links = [];

  const companyId = "company";
  nodes.push({
    id: companyId,
    type: "company",
    label: detail?.company?.name || domain,
    sub: domain,
  });

  (detail?.persons || []).forEach((p, i) => {
    const id = `person-${i}`;
    nodes.push({
      id,
      type: "person",
      label: p.title || "Decision Maker",
      sub: p.buying_influence || "",
      raw: p,
    });
    links.push({ source: companyId, target: id });
  });

  (detail?.intents || []).forEach((it, i) => {
    const id = `intent-${i}`;
    nodes.push({
      id,
      type: "intent",
      label: it.urgency || "Intent",
      sub: (it.description || "").slice(0, 60),
      raw: it,
    });
    links.push({ source: companyId, target: id });
  });

  (detail?.campaigns || []).forEach((c, i) => {
    const id = `campaign-${i}`;
    nodes.push({
      id,
      type: "campaign",
      label: c.name || "Campaign",
      sub: c.status || "",
      raw: c,
    });
    links.push({ source: companyId, target: id });
  });

  return { nodes, links };
}

export default function CompanyGraph({ detail, domain, height = 460 }) {
  const svgRef      = useRef(null);
  const wrapRef     = useRef(null);
  const simRef      = useRef({ nodes: [], links: [] });
  const rafRef      = useRef(null);
  const draggingRef = useRef(null);

  const [tick, setTick]     = useState(0);   // forces re-render each frame
  const [size, setSize]     = useState({ w: 700, h: height });
  const [hover, setHover]   = useState(null);
  const [selected, setSelected] = useState(null);

  // Build / rebuild simulation when detail changes
  useEffect(() => {
    const { nodes, links } = buildGraph(detail, domain);
    const w = size.w, h = size.h;
    const cx = w / 2, cy = h / 2;

    nodes.forEach((n, i) => {
      if (n.type === "company") {
        n.x = cx; n.y = cy; n.fx = cx; n.fy = cy; // pin company to center
      } else {
        const angle = (i / Math.max(nodes.length - 1, 1)) * Math.PI * 2;
        const r = 150 + Math.random() * 40;
        n.x = cx + Math.cos(angle) * r;
        n.y = cy + Math.sin(angle) * r;
      }
      n.vx = 0; n.vy = 0;
    });

    simRef.current = { nodes, links };
    setSelected(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail, domain, size.w, size.h]);

  // Resize observer
  useEffect(() => {
    if (!wrapRef.current) return;
    const ro = new ResizeObserver(entries => {
      for (const e of entries) {
        const w = Math.max(320, e.contentRect.width);
        setSize(s => (Math.abs(s.w - w) > 2 ? { w, h: height } : s));
      }
    });
    ro.observe(wrapRef.current);
    return () => ro.disconnect();
  }, [height]);

  // Physics loop
  useEffect(() => {
    const REPULSION   = 3200;
    const LINK_DIST   = 165;
    const LINK_K      = 0.06;
    const CENTER_K    = 0.012;
    const DAMPING     = 0.86;

    function step() {
      const { nodes, links } = simRef.current;
      const w = size.w, h = size.h, cx = w / 2, cy = h / 2;

      // Repulsion between all node pairs
      for (let i = 0; i < nodes.length; i++) {
        for (let j = i + 1; j < nodes.length; j++) {
          const a = nodes[i], b = nodes[j];
          let dx = a.x - b.x, dy = a.y - b.y;
          let distSq = dx * dx + dy * dy || 0.01;
          const dist = Math.sqrt(distSq);
          const force = REPULSION / distSq;
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          if (a.fx === undefined) { a.vx += fx; a.vy += fy; }
          if (b.fx === undefined) { b.vx -= fx; b.vy -= fy; }
        }
      }

      // Link spring force
      links.forEach(l => {
        const a = nodes.find(n => n.id === l.source);
        const b = nodes.find(n => n.id === l.target);
        if (!a || !b) return;
        const dx = b.x - a.x, dy = b.y - a.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 0.01;
        const diff = (dist - LINK_DIST) * LINK_K;
        const fx = (dx / dist) * diff;
        const fy = (dy / dist) * diff;
        if (a.fx === undefined) { a.vx += fx; a.vy += fy; }
        if (b.fx === undefined) { b.vx -= fx; b.vy -= fy; }
      });

      // Weak centering + integrate
      nodes.forEach(n => {
        if (n.fx !== undefined) { n.x = n.fx; n.y = n.fy; n.vx = 0; n.vy = 0; return; }
        n.vx += (cx - n.x) * CENTER_K;
        n.vy += (cy - n.y) * CENTER_K;
        n.vx *= DAMPING; n.vy *= DAMPING;
        n.x += n.vx; n.y += n.vy;
        const r = RADIUS[n.type] + 8;
        n.x = Math.max(r, Math.min(w - r, n.x));
        n.y = Math.max(r, Math.min(h - r, n.y));
      });

      setTick(t => (t + 1) % 1000000);
      rafRef.current = requestAnimationFrame(step);
    }
    rafRef.current = requestAnimationFrame(step);
    return () => cancelAnimationFrame(rafRef.current);
  }, [size.w, size.h]);

  // Drag handlers
  const onPointerDown = (e, node) => {
    if (node.type === "company") return;
    draggingRef.current = node;
    node.fx = node.x; node.fy = node.y;
    e.target.setPointerCapture?.(e.pointerId);
  };
  const onPointerMove = (e) => {
    const node = draggingRef.current;
    if (!node) return;
    const rect = svgRef.current.getBoundingClientRect();
    node.fx = e.clientX - rect.left;
    node.fy = e.clientY - rect.top;
  };
  const onPointerUp = () => {
    const node = draggingRef.current;
    if (node) { node.fx = undefined; node.fy = undefined; }
    draggingRef.current = null;
  };

  const { nodes, links } = simRef.current;
  const activeId = hover?.id || selected?.id;

  return (
    <div ref={wrapRef} style={{ width: "100%" }}>
      {/* Legend */}
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginBottom: 10 }}>
        {Object.entries({ company: "Company", person: "Decision Maker", intent: "Intent Signal", campaign: "Campaign" }).map(([k, label]) => (
          <div key={k} style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <span style={{ width: 9, height: 9, borderRadius: "50%", background: COLORS[k].fill, display: "inline-block" }} />
            <span style={{ fontSize: "0.75rem", color: "var(--text3)" }}>{label}</span>
          </div>
        ))}
        <span style={{ fontSize: "0.75rem", color: "var(--text3)", marginLeft: "auto" }}>Drag nodes • Hover for detail</span>
      </div>

      <svg
        ref={svgRef}
        width="100%"
        height={size.h}
        viewBox={`0 0 ${size.w} ${size.h}`}
        style={{ background: "var(--bg)", borderRadius: "var(--r)", border: "1px solid var(--border)", touchAction: "none", cursor: draggingRef.current ? "grabbing" : "default" }}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={onPointerUp}
      >
        {/* Links */}
        {links.map((l, i) => {
          const a = nodes.find(n => n.id === l.source);
          const b = nodes.find(n => n.id === l.target);
          if (!a || !b) return null;
          const lit = activeId === a.id || activeId === b.id;
          return (
            <line
              key={i}
              x1={a.x} y1={a.y} x2={b.x} y2={b.y}
              stroke={lit ? "var(--text2)" : "var(--border2)"}
              strokeWidth={lit ? 1.6 : 1}
            />
          );
        })}

        {/* Nodes */}
        {nodes.map(n => {
          const c = COLORS[n.type];
          const r = RADIUS[n.type];
          const active = activeId === n.id;
          return (
            <g
              key={n.id}
              transform={`translate(${n.x},${n.y})`}
              style={{ cursor: n.type === "company" ? "default" : "grab" }}
              onPointerDown={(e) => onPointerDown(e, n)}
              onMouseEnter={() => setHover(n)}
              onMouseLeave={() => setHover(null)}
              onClick={() => setSelected(n)}
            >
              {active && (
                <circle r={r + 6} fill={c.dim} />
              )}
              <circle r={r} fill={c.dim} stroke={c.bd} strokeWidth={active ? 2 : 1.4} />
              <circle r={r * 0.32} fill={c.fill} />
              {n.type !== "intent" && n.type !== "campaign" && (
                <text
                  y={r + 16}
                  textAnchor="middle"
                  fontSize="10"
                  fontFamily="var(--font)"
                  fill="var(--text2)"
                  style={{ pointerEvents: "none" }}
                >
                  {(n.label || "").slice(0, 16)}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      {/* Detail strip for hovered/selected node */}
      {(hover || selected) && (
        <div className="card pad a0" style={{ marginTop: 10, padding: "12px 16px" }}>
          {(() => {
            const n = hover || selected;
            const c = COLORS[n.type];
            return (
              <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
                <span style={{ width: 10, height: 10, borderRadius: "50%", background: c.fill, marginTop: 4, flexShrink: 0 }} />
                <div>
                  <div style={{ fontWeight: 600, fontSize: "0.875rem" }}>{n.label}</div>
                  {n.sub && <div style={{ fontSize: "0.8125rem", color: "var(--text2)", marginTop: 2 }}>{n.sub}</div>}
                  {n.raw?.outreach_angle && (
                    <div style={{ fontSize: "0.75rem", color: "var(--text3)", marginTop: 6, lineHeight: 1.5 }}>{n.raw.outreach_angle}</div>
                  )}
                </div>
              </div>
            );
          })()}
        </div>
      )}
    </div>
  );
}
