import { useState, useEffect } from "react";
import { useAuth } from "../App.jsx";
import { api } from "../lib/api.js";
import CompanyGraph from "../components/CompanyGraph.jsx";
import AskGraphChat from "../components/AskGraphChat.jsx";

const URGENCY_COL = {
  Critical: "var(--red)", High: "var(--amber)", Medium: "var(--blue)", Low: "var(--text3)",
};

function Bar({ v = 0 }) {
  const pct = Math.round(v * 100);
  const col = pct > 70 ? "var(--green)" : pct > 40 ? "var(--amber)" : "var(--red)";
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
      <div className="bar-track" style={{ flex: 1 }}>
        <div className="bar-fill" style={{ width: `${pct}%`, background: col }} />
      </div>
      <span style={{ fontFamily: "var(--mono)", fontSize: "0.6875rem", color: "var(--text2)", minWidth: 30 }}>
        {pct}%
      </span>
    </div>
  );
}

function stageCls(s = "") {
  s = s.toLowerCase();
  if (s.includes("public")) return "bg";
  if (s.includes("series")) return "bb";
  if (s.includes("seed"))   return "ba";
  return "bp";
}

export default function PipelinePage({ onViewOutreach }) {
  const { token }                   = useAuth();
  const [companies, setCompanies]   = useState([]);
  const [loading,   setLoading]     = useState(true);
  const [error,     setError]       = useState("");
  const [health,    setHealth]      = useState(null);
  const [sel,       setSel]         = useState(null);
  const [detail,    setDetail]      = useState(null);
  const [dLoading,  setDLoading]    = useState(false);
  const [dError,    setDError]      = useState("");
  const [dTab,      setDTab]        = useState("details"); // "details" | "graph" | "ask"

  const load = () => {
    setLoading(true); setError("");
    api.getTopCompanies(token, 50)
      .then(r => setCompanies(r.companies || []))
      .catch(e => setError(e.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    load();
    api.health().then(setHealth).catch(() => {});
  }, []);

  const openDetail = async (domain) => {
    setSel(domain); setDetail(null); setDError(""); setDLoading(true); setDTab("details");
    try   { setDetail(await api.getCompany(domain, token)); }
    catch (e) { setDError(e.message); }
    setDLoading(false);
  };

  if (loading) return (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: "60vh", gap: 12 }}>
      <span className="spin" />
      <span style={{ color: "var(--text2)", fontSize: "0.9375rem" }}>Loading from graph…</span>
    </div>
  );

  if (error) return (
    <div className="page-wrap" style={{ maxWidth: 620 }}>
      <div className="a0 card pad" style={{ textAlign: "center", padding: 48 }}>
        <div style={{ fontSize: "2rem", marginBottom: 14, opacity: 0.3 }}>⬡</div>
        <h2 style={{ fontSize: "1.125rem", fontWeight: 600, color: "var(--red)", marginBottom: 8 }}>
          Graph Service unreachable
        </h2>
        <p style={{ color: "var(--text2)", fontSize: "0.9375rem", marginBottom: 8 }}>{error}</p>
        <p style={{ color: "var(--text3)", fontSize: "0.8125rem", marginBottom: 22 }}>
          Run: <span style={{ fontFamily: "var(--mono)" }}>docker-compose up</span>
        </p>
        <button className="btn btn-ghost" onClick={load}>Retry</button>
      </div>
    </div>
  );

  return (
    <div className="page-wrap-wide">

      {/* Header */}
      <div className="a0" style={{ marginBottom: 24, display: "flex", alignItems: "flex-end", justifyContent: "space-between", gap: 16, flexWrap: "wrap" }}>
        <div>
          <h1 style={{ fontSize: "1.5rem", fontWeight: 700, letterSpacing: "-0.02em" }}>Prospect Pipeline</h1>
          <p style={{ color: "var(--text2)", fontSize: "0.9375rem", marginTop: 6 }}>
            {companies.length > 0
              ? `${companies.length} companies in the Buyer Intent Graph — sorted by intent score`
              : "Graph is empty — run Research to populate it"}
          </p>
        </div>
        <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
          {health?.services && (
            <div style={{ display: "flex", gap: 5 }}>
              {Object.entries(health.services).map(([svc, st]) => (
                <span key={svc} className={`badge ${st === "ok" ? "bg" : "br"}`} title={`${svc}: ${st}`}>
                  {svc.charAt(0).toUpperCase()}
                </span>
              ))}
            </div>
          )}
          <button className="btn btn-ghost" style={{ fontSize: "0.8125rem" }} onClick={load}>↻ Refresh</button>
        </div>
      </div>

      {/* Empty state */}
      {companies.length === 0 && (
        <div className="a1 card pad" style={{ textAlign: "center", padding: 60 }}>
          <div style={{ fontSize: "2.5rem", marginBottom: 16, opacity: 0.15 }}>◈</div>
          <h2 style={{ fontSize: "1.125rem", fontWeight: 600, marginBottom: 8 }}>No companies yet</h2>
          <p style={{ color: "var(--text2)", fontSize: "0.9375rem" }}>
            Go to Research, run the pipeline — companies appear here automatically.
          </p>
        </div>
      )}

      {companies.length > 0 && (
        <div style={{ display: "grid", gridTemplateColumns: sel ? (dTab === "graph" ? "1fr 720px" : dTab === "ask" ? "1fr 480px" : "1fr 400px") : "1fr", gap: 20, transition: "grid-template-columns 0.2s ease" }}>

          {/* Table */}
          <div className="a1 card" style={{ overflow: "hidden" }}>
            {/* Col headers */}
            <div style={{
              display: "grid", gridTemplateColumns: "2fr 110px 110px 130px 90px",
              padding: "10px 22px", borderBottom: "1px solid var(--border)",
              fontSize: "0.6875rem", fontWeight: 700, letterSpacing: "0.09em",
              textTransform: "uppercase", color: "var(--text3)",
            }}>
              <span>Company</span><span>Intent</span><span>ICP Fit</span><span>Stage</span><span></span>
            </div>

            {companies.map((co, i) => (
              <div key={co.domain || i}
                onClick={() => openDetail(co.domain)}
                style={{
                  display: "grid", gridTemplateColumns: "2fr 110px 110px 130px 90px",
                  padding: "14px 22px", borderBottom: "1px solid var(--border)",
                  cursor: "pointer", transition: "background 0.12s",
                  background: sel === co.domain ? "rgba(0,217,139,0.04)" : "transparent",
                }}
                onMouseEnter={e => { if (sel !== co.domain) e.currentTarget.style.background = "var(--bg3)"; }}
                onMouseLeave={e => { e.currentTarget.style.background = sel === co.domain ? "rgba(0,217,139,0.04)" : "transparent"; }}
              >
                <div>
                  <div style={{ fontWeight: 600, fontSize: "0.9375rem" }}>{co.name || co.domain}</div>
                  <div style={{ fontFamily: "var(--mono)", fontSize: "0.75rem", color: "var(--text3)", marginTop: 2 }}>{co.domain}</div>
                </div>
                <div style={{ alignSelf: "center" }}><Bar v={co.intent_score} /></div>
                <div style={{ alignSelf: "center" }}><Bar v={co.icp_score} /></div>
                <div style={{ alignSelf: "center" }}>
                  <span className={`badge ${stageCls(co.growth_stage)}`}>{co.growth_stage || "unknown"}</span>
                </div>
                <div style={{ alignSelf: "center" }}>
                  <button className="btn btn-ghost" style={{ padding: "5px 12px", fontSize: "0.75rem" }}
                    onClick={e => { e.stopPropagation(); onViewOutreach({ domain: co.domain }); }}>
                    ✉ View
                  </button>
                </div>
              </div>
            ))}
          </div>

          {/* Detail panel */}
          {sel && (
            <div className="a0 card pad" style={{ position: "sticky", top: 20, alignSelf: "start", maxHeight: "calc(100vh - 80px)", overflowY: "auto" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 16 }}>
                <div>
                  <div style={{ fontWeight: 700, fontSize: "1rem" }}>{detail?.company?.name || sel}</div>
                  <div style={{ fontFamily: "var(--mono)", fontSize: "0.75rem", color: "var(--text3)", marginTop: 2 }}>{sel}</div>
                </div>
                <button onClick={() => { setSel(null); setDetail(null); }} style={{ color: "var(--text3)", fontSize: "1.25rem", lineHeight: 1, padding: 4 }}>×</button>
              </div>

              {detail && !dLoading && !dError && (
                <div className="tab-bar" style={{ marginBottom: 16 }}>
                  <button className={`tab-item ${dTab === "details" ? "active" : ""}`} onClick={() => setDTab("details")}>
                    ☰ Details
                  </button>
                  <button className={`tab-item ${dTab === "graph" ? "active" : ""}`} onClick={() => setDTab("graph")}>
                    ◈ Graph
                  </button>
                  <button className={`tab-item ${dTab === "ask" ? "active" : ""}`} onClick={() => setDTab("ask")}>
                    🤖 Ask
                  </button>
                </div>
              )}

              {dTab === "graph" && detail && !dLoading && !dError && (
                <CompanyGraph detail={detail} domain={sel} height={560} />
              )}

              {dTab === "ask" && detail && !dLoading && !dError && (
                <div style={{ height: 560 }}>
                  <AskGraphChat domain={sel} />
                </div>
              )}

              {dLoading && (
                <div style={{ display: "flex", gap: 10, padding: "18px 0" }}>
                  <span className="spin" />
                  <span style={{ color: "var(--text2)", fontSize: "0.9375rem" }}>Loading graph data…</span>
                </div>
              )}

              {dError && (
                <div className="alert alert-red" style={{ fontSize: "0.8125rem" }}>
                  <p style={{ fontWeight: 600, marginBottom: 3 }}>Could not load detail</p>
                  <p>{dError}</p>
                </div>
              )}

              {dTab === "details" && detail && !dLoading && (() => {
                const co = detail.company || {};
                return (
                  <>
                    {/* Scores */}
                    <div className="stitle" style={{ marginBottom: 12 }}>Graph Scores</div>
                    {[{ l: "Intent Score", v: co.intent_score }, { l: "ICP Fit", v: co.icp_score }, { l: "Pain Urgency", v: co.pain_urgency }].map(s => (
                      <div key={s.l} style={{ marginBottom: 12 }}>
                        <div style={{ fontSize: "0.8125rem", color: "var(--text3)", marginBottom: 5 }}>{s.l}</div>
                        <Bar v={s.v || 0} />
                      </div>
                    ))}

                    {/* Company details */}
                    {(co.industry || co.growth_stage) && (
                      <>
                        <div className="hr" style={{ margin: "16px 0" }} />
                        <div className="stitle" style={{ marginBottom: 12 }}>Company</div>
                        {[{ l: "Industry", v: co.industry }, { l: "Stage", v: co.growth_stage }, { l: "Employees", v: co.employee_count }, { l: "Funding", v: co.funding_total }]
                          .filter(f => f.v).map(f => (
                            <div key={f.l} style={{ display: "flex", justifyContent: "space-between", fontSize: "0.875rem", padding: "4px 0" }}>
                              <span style={{ color: "var(--text3)" }}>{f.l}</span>
                              <span style={{ fontWeight: 500, maxWidth: "55%", textAlign: "right" }}>{f.v}</span>
                            </div>
                          ))}
                      </>
                    )}

                    {/* Decision makers */}
                    {detail.persons?.length > 0 && (
                      <>
                        <div className="hr" style={{ margin: "16px 0" }} />
                        <div className="stitle" style={{ marginBottom: 12 }}>Decision Makers ({detail.persons.length})</div>
                        {detail.persons.slice(0, 4).map((p, i) => (
                          <div key={i} style={{ padding: "8px 0", borderTop: i > 0 ? "1px solid var(--border)" : "none" }}>
                            <div style={{ fontWeight: 600, fontSize: "0.875rem" }}>{p.title}</div>
                            <div style={{ fontSize: "0.8125rem", color: "var(--text2)", marginTop: 2 }}>{p.buying_influence}</div>
                            {p.outreach_angle && <div style={{ fontSize: "0.75rem", color: "var(--text3)", marginTop: 4, lineHeight: 1.5 }}>{p.outreach_angle.slice(0, 90)}</div>}
                          </div>
                        ))}
                      </>
                    )}

                    {/* Intent signals */}
                    {detail.intents?.length > 0 && (
                      <>
                        <div className="hr" style={{ margin: "16px 0" }} />
                        <div className="stitle" style={{ marginBottom: 12 }}>Intent Signals ({detail.intents.length})</div>
                        {detail.intents.slice(0, 4).map((it, i) => (
                          <div key={i} style={{ display: "flex", gap: 10, padding: "6px 0", borderTop: i > 0 ? "1px solid var(--border)" : "none", alignItems: "flex-start" }}>
                            <span style={{ fontSize: "0.6875rem", fontWeight: 700, color: URGENCY_COL[it.urgency] || "var(--text2)", minWidth: 50, marginTop: 2, textTransform: "uppercase", letterSpacing: "0.04em" }}>{it.urgency}</span>
                            <span style={{ fontSize: "0.8125rem", color: "var(--text2)", lineHeight: 1.5 }}>{it.description?.slice(0, 90)}</span>
                          </div>
                        ))}
                      </>
                    )}
                  </>
                );
              })()}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
