import { useEffect, useState } from "react";

/* ── helpers ───────────────────────────────────────────────────── */

// Look for a field across several possible locations in the result object,
// since the exact backend schema key can vary by pipeline version.
function pick(result, paths) {
  for (const p of paths) {
    const parts = p.split(".");
    let v = result;
    for (const part of parts) v = v?.[part];
    if (v !== undefined && v !== null) return v;
  }
  return undefined;
}

function useCountUp(target, duration = 900) {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (target == null || isNaN(target)) return;
    let start = null;
    const from = 0, to = Number(target);
    function step(ts) {
      if (!start) start = ts;
      const p = Math.min(1, (ts - start) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      setN(Math.round(from + (to - from) * eased));
      if (p < 1) requestAnimationFrame(step);
    }
    const raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [target, duration]);
  return n;
}

const SEV_STYLE = {
  critical: { emoji: "🔥", cls: "br", col: "var(--red)" },
  high:     { emoji: "⚠️", cls: "ba", col: "var(--amber)" },
  medium:   { emoji: "🟡", cls: "bb", col: "var(--blue)" },
  low:      { emoji: "💤", cls: "bg", col: "var(--text3)" },
};

function initials(str = "") {
  return str.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0]?.toUpperCase()).join("") || "?";
}

// Some fields (evidence, descriptions) may come back as a source-citation
// object ({ source_url, excerpt, ... }) instead of a plain string. This
// extracts something safely renderable either way.
function safeText(v) {
  if (v == null) return "";
  if (typeof v === "string" || typeof v === "number") return String(v);
  if (Array.isArray(v)) return v.map(safeText).filter(Boolean).join(" · ");
  if (typeof v === "object") {
    return v.excerpt || v.description || v.text || v.summary || v.title || v.name || v.value || "";
  }
  return String(v);
}

/* ── small building blocks ────────────────────────────────────── */

function StatTile({ emoji, label, value, suffix = "", color = "var(--green)", delay = 0 }) {
  const n = useCountUp(typeof value === "number" ? value : null);
  const display = typeof value === "number" ? n : (value ?? "—");
  return (
    <div className="stat-tile pop" style={{ animationDelay: `${delay}ms` }}>
      <div style={{ fontSize: "1.5rem", marginBottom: 8 }}>{emoji}</div>
      <div style={{ fontFamily: "var(--mono)", fontSize: "1.75rem", fontWeight: 700, color, letterSpacing: "-0.02em" }}>
        {display}{typeof value === "number" ? suffix : ""}
      </div>
      <div className="stitle" style={{ marginTop: 6 }}>{label}</div>
    </div>
  );
}

function HeroScore({ score }) {
  const n = useCountUp(score != null ? Math.round(score) : null, 1100);
  const pct = Math.max(0, Math.min(100, score || 0));
  const col = pct >= 75 ? "var(--green)" : pct >= 50 ? "var(--amber)" : "var(--red)";
  const label = pct >= 75 ? "Hot Prospect 🚀" : pct >= 50 ? "Worth Pursuing 👀" : "Needs Nurturing 🌱";
  const deg = pct * 3.6;

  return (
    <div className="a0 card pad" style={{ display: "flex", alignItems: "center", gap: 28, flexWrap: "wrap", borderColor: "var(--border2)" }}>
      <div style={{
        width: 128, height: 128, borderRadius: "50%", flexShrink: 0,
        background: `conic-gradient(${col} ${deg}deg, var(--bg3) 0)`,
        display: "flex", alignItems: "center", justifyContent: "center",
      }}>
        <div style={{
          width: 100, height: 100, borderRadius: "50%", background: "var(--bg2)",
          display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
        }}>
          <span style={{ fontFamily: "var(--mono)", fontWeight: 800, fontSize: "2rem", color: col, lineHeight: 1 }}>{n}</span>
          <span style={{ fontSize: "0.625rem", color: "var(--text3)", letterSpacing: "0.08em", textTransform: "uppercase", marginTop: 4 }}>/ 100</span>
        </div>
      </div>
      <div>
        <div className="stitle" style={{ marginBottom: 6 }}>Overall Prospect Score</div>
        <div style={{ fontSize: "1.375rem", fontWeight: 700, color: col, marginBottom: 6 }}>{label}</div>
        <p style={{ color: "var(--text2)", fontSize: "0.9375rem", maxWidth: 420 }}>
          Blended from buyer intent, ICP fit, and outreach confidence signals gathered by the agent swarm.
        </p>
      </div>
    </div>
  );
}

function PainCard({ p, i }) {
  const item = p && typeof p === "object" ? p : {};
  const sevKey = (item.severity || item.urgency || "medium").toString().toLowerCase();
  const sev = SEV_STYLE[sevKey] || SEV_STYLE.medium;
  const text = typeof p === "string" ? p : safeText(item.description || item.title || item.pain);
  const evidenceText = safeText(item.evidence);
  return (
    <div className="fun-card pop" style={{ animationDelay: `${i * 60}ms` }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 10 }}>
        <span style={{ fontSize: "1.25rem" }}>{sev.emoji}</span>
        <span className={`badge ${sev.cls}`}>{sevKey}</span>
      </div>
      <p style={{ fontSize: "0.9375rem", color: "var(--text)", lineHeight: 1.6 }}>{text}</p>
      {evidenceText && (
        <p style={{ fontSize: "0.8125rem", color: "var(--text3)", marginTop: 10, lineHeight: 1.5, fontStyle: "italic" }}>
          "{evidenceText}"
        </p>
      )}
    </div>
  );
}

function PersonCard({ p, i }) {
  const item = p && typeof p === "object" ? p : {};
  const infl = (item.buying_influence || item.influence || "").toString();
  const inflPct = /high/i.test(infl) ? 90 : /medium/i.test(infl) ? 60 : /low/i.test(infl) ? 30 : 50;
  const col = inflPct >= 75 ? "var(--green)" : inflPct >= 50 ? "var(--amber)" : "var(--text3)";
  return (
    <div className="fun-card pop" style={{ animationDelay: `${i * 60}ms` }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 12 }}>
        <div style={{
          width: 44, height: 44, borderRadius: "50%", background: "var(--bg4)",
          display: "flex", alignItems: "center", justifyContent: "center",
          fontWeight: 700, fontSize: "0.9375rem", color: "var(--text)", flexShrink: 0,
        }}>
          {initials(safeText(item.name || item.title))}
        </div>
        <div>
          <div style={{ fontWeight: 600, fontSize: "0.9375rem" }}>{safeText(item.name || item.title) || "Decision Maker"}</div>
          {item.name && item.title && <div style={{ fontSize: "0.8125rem", color: "var(--text3)" }}>{safeText(item.title)}</div>}
        </div>
      </div>
      {infl && (
        <div style={{ marginBottom: 10 }}>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.75rem", color: "var(--text3)", marginBottom: 4 }}>
            <span>Buying Influence</span><span style={{ color: col, fontWeight: 700 }}>{infl}</span>
          </div>
          <div className="bar-track"><div className="bar-fill" style={{ width: `${inflPct}%`, background: col }} /></div>
        </div>
      )}
      {item.outreach_angle && (
        <p style={{ fontSize: "0.8125rem", color: "var(--text2)", lineHeight: 1.55 }}>{safeText(item.outreach_angle)}</p>
      )}
    </div>
  );
}

function OppCard({ o, i }) {
  const item = o && typeof o === "object" ? o : {};
  const text = typeof o === "string" ? o : safeText(item.description || item.opportunity || item.title);
  const value = safeText(item.estimated_value || item.value || item.deal_size);
  return (
    <div className="fun-card pop" style={{ animationDelay: `${i * 60}ms`, borderColor: "rgba(0,217,139,0.18)" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 10 }}>
        <span style={{ fontSize: "1.25rem" }}>💰</span>
        <span className="badge bg">Opportunity</span>
        {value && <span className="badge bb" style={{ marginLeft: "auto" }}>{value}</span>}
      </div>
      <p style={{ fontSize: "0.9375rem", color: "var(--text)", lineHeight: 1.6 }}>{text}</p>
    </div>
  );
}

/* ── main page ─────────────────────────────────────────────────── */

export default function ResultsPage({ result, goResearch }) {
  if (!result) return (
    <div className="page-wrap" style={{ maxWidth: 680 }}>
      <div className="a0 card pad" style={{ textAlign: "center", padding: 60 }}>
        <div style={{ fontSize: "3rem", marginBottom: 16 }}>🎉</div>
        <h2 style={{ fontSize: "1.125rem", fontWeight: 600, marginBottom: 8 }}>No results yet</h2>
        <p style={{ color: "var(--text2)", fontSize: "0.9375rem", marginBottom: 22 }}>
          Run the Research pipeline on a company to see a fun breakdown of what the agents found.
        </p>
        <button className="btn btn-primary" onClick={goResearch}>Research a Company →</button>
      </div>
    </div>
  );

  const company = result.company || {};
  const meta    = result.outreach_drafts?._meta || {};

  const asArray = (v) => Array.isArray(v) ? v : [];

  const painPoints     = asArray(pick(result, ["pain_points", "company.pain_points"]));
  const decisionMakers = asArray(pick(result, ["decision_makers", "company.decision_makers"]));
  const opportunities  = asArray(pick(result, ["sales_opportunities", "company.sales_opportunities"]));
  const techStack       = asArray(pick(result, ["tech_stack", "company.tech_stack"]));

  const sources    = result.total_sources_examined;
  const duration   = result.research_duration_sec ? Math.round(result.research_duration_sec) : null;
  const iterations = result.total_iterations;
  const criticScore = meta.critic_score;

  // Blended "fun" score out of 100 — combine whatever signals are available
  const intentPct = company.intent_score != null ? company.intent_score * 100 : null;
  const icpPct    = company.icp_score != null ? company.icp_score * 100 : null;
  const criticPct = criticScore != null ? criticScore * 10 : null;
  const parts = [intentPct, icpPct, criticPct].filter(v => v != null);
  const heroScore = parts.length ? Math.round(parts.reduce((a, b) => a + b, 0) / parts.length) : (criticPct ?? 62);

  return (
    <div className="page-wrap-wide">

      {/* Header */}
      <div className="a0" style={{ marginBottom: 24 }}>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700, letterSpacing: "-0.02em" }}>
          🎊 Research Results
        </h1>
        <p style={{ color: "var(--text2)", fontSize: "0.9375rem", marginTop: 6 }}>
          {company.name || result.domain || "Company"} — here's everything the agent swarm dug up.
        </p>
      </div>

      {/* Hero score */}
      <div style={{ marginBottom: 22 }}>
        <HeroScore score={heroScore} />
      </div>

      {/* Stat row */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 14, marginBottom: 26 }}>
        <StatTile emoji="🔎" label="Sources Examined" value={sources} delay={0} />
        <StatTile emoji="⏱️" label="Research Time" value={duration} suffix="s" delay={70} />
        <StatTile emoji="🔁" label="Refinement Loops" value={iterations} delay={140} />
        <StatTile emoji="🧠" label="Critic Score" value={criticScore} suffix="/10" delay={210} />
        <StatTile emoji="🎯" label="Pain Points Found" value={painPoints.length || null} delay={280} />
        <StatTile emoji="👥" label="Decision Makers" value={decisionMakers.length || null} delay={350} />
      </div>

      {/* Tech stack chips */}
      {techStack.length > 0 && (
        <div className="a1" style={{ marginBottom: 26 }}>
          <div className="stitle" style={{ marginBottom: 10 }}>⚙️ Tech Stack Detected</div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {techStack.map((t, i) => (
              <span key={i} className="chip pop" style={{ animationDelay: `${i * 40}ms` }}>
                🧩 {typeof t === "string" ? t : (safeText(t?.name) || "Unknown")}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Pain points */}
      {painPoints.length > 0 && (
        <div className="a1" style={{ marginBottom: 26 }}>
          <div className="stitle" style={{ marginBottom: 12 }}>🎯 Pain Points Uncovered</div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: 14 }}>
            {painPoints.map((p, i) => <PainCard key={i} p={p} i={i} />)}
          </div>
        </div>
      )}

      {/* Decision makers */}
      {decisionMakers.length > 0 && (
        <div className="a2" style={{ marginBottom: 26 }}>
          <div className="stitle" style={{ marginBottom: 12 }}>🃏 Decision Maker Cards</div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 14 }}>
            {decisionMakers.map((p, i) => <PersonCard key={i} p={p} i={i} />)}
          </div>
        </div>
      )}

      {/* Sales opportunities */}
      {opportunities.length > 0 && (
        <div className="a2" style={{ marginBottom: 10 }}>
          <div className="stitle" style={{ marginBottom: 12 }}>💰 Sales Opportunities</div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: 14 }}>
            {opportunities.map((o, i) => <OppCard key={i} o={o} i={i} />)}
          </div>
        </div>
      )}

      {/* Nothing structured found — fallback */}
      {painPoints.length === 0 && decisionMakers.length === 0 && opportunities.length === 0 && (
        <div className="a1 card pad" style={{ textAlign: "center", padding: 40 }}>
          <p style={{ color: "var(--text2)", fontSize: "0.9375rem" }}>
            The pipeline ran, but detailed pain points / decision makers weren't found in this result shape.
            Check the <strong style={{ color: "var(--text)" }}>Outreach</strong> tab for the full generated copy and strategy.
          </p>
        </div>
      )}
    </div>
  );
}
