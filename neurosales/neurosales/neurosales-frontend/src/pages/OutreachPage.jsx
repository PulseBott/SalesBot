import { useState } from "react";
import { useAuth } from "../App.jsx";
import { api } from "../lib/api.js";

function CopyBtn({ text }) {
  const [ok, setOk] = useState(false);
  return (
    <button className="btn btn-ghost" style={{ padding: "5px 12px", fontSize: "0.75rem" }}
      onClick={() => navigator.clipboard.writeText(text || "").then(() => { setOk(true); setTimeout(() => setOk(false), 1400); })}>
      {ok ? "✓ Copied" : "Copy"}
    </button>
  );
}

function ScoreRing({ score }) {
  if (score == null) return null;
  const pct = score * 10;
  const col = pct >= 70 ? "var(--green)" : pct >= 50 ? "var(--amber)" : "var(--red)";
  const deg = pct * 3.6;
  return (
    <div className="ring-wrap">
      <div style={{
        width: 52, height: 52, borderRadius: "50%", flexShrink: 0,
        background: `conic-gradient(${col} ${deg}deg, var(--bg3) 0)`,
        display: "flex", alignItems: "center", justifyContent: "center",
      }}>
        <div style={{ width: 38, height: 38, borderRadius: "50%", background: "var(--bg2)", display: "flex", alignItems: "center", justifyContent: "center", fontFamily: "var(--mono)", fontWeight: 700, fontSize: "0.9375rem", color: col }}>
          {score}
        </div>
      </div>
      <div>
        <div style={{ fontWeight: 600, fontSize: "0.9375rem", color: col }}>
          {pct >= 70 ? "Approved" : pct >= 50 ? "Acceptable" : "Needs revision"}
        </div>
        <div style={{ fontSize: "0.8125rem", color: "var(--text3)" }}>Critic score / 10</div>
      </div>
    </div>
  );
}

function Block({ label, badge, content, sub, subLabel }) {
  if (!content) return null;
  return (
    <div className="card pad" style={{ marginBottom: 14 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 14 }}>
        <span style={{ fontWeight: 600, fontSize: "0.9375rem" }}>{label}</span>
        {badge && <span className="badge bb">{badge}</span>}
        <div style={{ marginLeft: "auto" }}><CopyBtn text={content + (sub ? "\n\n" + sub : "")} /></div>
      </div>
      <pre style={{ fontFamily: "var(--mono)", fontSize: "0.875rem", lineHeight: 1.8, color: "var(--text)", whiteSpace: "pre-wrap", margin: 0 }}>
        {content}
      </pre>
      {sub && (
        <>
          <div className="hr" style={{ margin: "16px 0" }} />
          <div className="stitle" style={{ marginBottom: 10 }}>{subLabel || "Follow-up"}</div>
          <pre style={{ fontFamily: "var(--mono)", fontSize: "0.875rem", lineHeight: 1.8, color: "var(--text2)", whiteSpace: "pre-wrap", margin: 0 }}>
            {sub}
          </pre>
        </>
      )}
    </div>
  );
}

function LiveSendPanel({ company, domain, subject, body, campaignId }) {
  const { token } = useAuth();
  const [toEmail, setToEmail] = useState("");
  const [toName,  setToName]  = useState("");
  const [status,  setStatus]  = useState("idle"); // idle | sending | sent | error
  const [result,  setResult]  = useState(null);
  const [err,     setErr]     = useState("");

  const canSend = toEmail.trim().length > 3 && !!subject && status !== "sending";

  const handleSend = async () => {
    if (!canSend) return;
    const ok = window.confirm(
      `Send this email live to ${toEmail.trim()}?\n\nThis actually delivers via Resend/SendGrid ` +
      `(or logs it server-side if no delivery key is configured). This cannot be undone.`
    );
    if (!ok) return;

    setStatus("sending"); setErr(""); setResult(null);
    try {
      const res = await api.sendOutreachEmail({
        to_email:    toEmail.trim(),
        to_name:     toName.trim(),
        subject,
        body_html:   (body || "").replace(/\n/g, "<br/>"),
        body_text:   body || "",
        campaign_id: campaignId || "",
        tags:        ["live-demo"],
        metadata:    { domain: domain || "", company: company || "" },
      }, token);
      setResult(res);
      setStatus("sent");
    } catch (e) {
      setErr(e.message);
      setStatus("error");
    }
  };

  return (
    <div className="card pad" style={{ marginBottom: 14, border: "1px solid var(--green-bd)" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 14 }}>
        <span style={{ fontWeight: 600, fontSize: "0.9375rem" }}>📨 Send This Live</span>
        <span className="badge bg">Real delivery</span>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, marginBottom: 12 }}>
        <div>
          <div className="label" style={{ marginBottom: 5 }}>Recipient email</div>
          <input className="input" placeholder="jane@acmecorp.com" value={toEmail}
            onChange={e => setToEmail(e.target.value)} disabled={status === "sending"} />
        </div>
        <div>
          <div className="label" style={{ marginBottom: 5 }}>Recipient name (optional)</div>
          <input className="input" placeholder="Jane Doe" value={toName}
            onChange={e => setToName(e.target.value)} disabled={status === "sending"} />
        </div>
      </div>
      <button className="btn btn-primary" disabled={!canSend} onClick={handleSend} style={{ width: "100%" }}>
        {status === "sending" ? "Sending…" : "Send Live Email →"}
      </button>
      {status === "sent" && result && (
        <div className={`alert ${result.delivery_mode === "log" ? "alert-amber" : "alert-green"}`} style={{ marginTop: 12 }}>
          <div style={{ fontWeight: 600, marginBottom: 3 }}>
            {result.delivery_mode === "log" ? "Queued in log-mode — no RESEND_API_KEY/SENDGRID_API_KEY set" : "Delivered!"}
          </div>
          <div style={{ fontSize: "0.8125rem" }}>
            To {result.to} — provider id <span style={{ fontFamily: "var(--mono)" }}>{result.provider_id || result.email_id}</span>
          </div>
        </div>
      )}
      {status === "error" && (
        <div className="alert alert-red" style={{ marginTop: 12 }}>
          <div style={{ fontWeight: 600, marginBottom: 3 }}>Send failed</div>
          <div style={{ fontSize: "0.8125rem" }}>{err}</div>
        </div>
      )}
    </div>
  );
}

export default function OutreachPage({ result, goResearch }) {
  const [tab, setTab] = useState("email");

  if (!result) return (
    <div className="page-wrap" style={{ maxWidth: 680 }}>
      <div className="a0 card pad" style={{ textAlign: "center", padding: 60 }}>
        <div style={{ fontSize: "3rem", marginBottom: 16, opacity: 0.15 }}>✉</div>
        <h2 style={{ fontSize: "1.125rem", fontWeight: 600, marginBottom: 8 }}>No outreach data yet</h2>
        <p style={{ color: "var(--text2)", fontSize: "0.9375rem", marginBottom: 22 }}>
          Run the Research pipeline on a company first.
        </p>
        <button className="btn btn-primary" onClick={goResearch}>Research a Company →</button>
      </div>
    </div>
  );

  // Read from real _summarise_result() schema
  const company  = result.company  || {};
  const strategy = result.strategy || {};
  const drafts   = result.outreach_drafts || {};
  const orch     = result.orchestration_output || {};
  const meta     = drafts._meta || {};
  const channel  = strategy.channel || "multi-touch";
  const dm       = strategy.recommended_decision_maker || {};
  const timing   = strategy.timing || {};

  const email    = channel === "multi-touch" ? drafts.email     : (channel === "email"     ? drafts : null);
  const linkedin = channel === "multi-touch" ? drafts.linkedin  : (channel === "linkedin"  ? drafts : null);
  const callScr  = channel === "multi-touch" ? drafts.cold_call : (channel === "cold_call" ? drafts : null);

  const tabs = [
    email    && { id: "email",    l: "✉ Email",     },
    linkedin && { id: "linkedin", l: "💼 LinkedIn",  },
    callScr  && { id: "call",     l: "📞 Cold Call", },
               { id: "strategy", l: "🎯 Strategy",  },
    (orch.send_times?.length || orch.trigger_rules?.length) && { id: "orch", l: "📅 Sequence" },
  ].filter(Boolean);

  return (
    <div className="page-wrap" style={{ maxWidth: 860 }}>

      {/* Header */}
      <div className="a0" style={{ marginBottom: 22 }}>
        <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 16, flexWrap: "wrap" }}>
          <div>
            <h1 style={{ fontSize: "1.5rem", fontWeight: 700, letterSpacing: "-0.02em" }}>Outreach Copy</h1>
            <p style={{ color: "var(--text2)", fontSize: "0.9375rem", marginTop: 6 }}>
              {company.name || result.domain || "Company"} — {channel} approach
            </p>
          </div>
          <ScoreRing score={meta.critic_score} />
        </div>
      </div>

      {/* Strategy quick bar */}
      {strategy.channel && (
        <div className="a1 card pad" style={{ marginBottom: 16, display: "flex", flexWrap: "wrap", gap: 18, alignItems: "center" }}>
          {[
            { l: "Channel",  v: strategy.channel,         cls: "bb" },
            { l: "Tone",     v: strategy.tone,            cls: "bp" },
            { l: "Target",   v: dm.title,                 cls: "ba" },
            { l: "Send on",  v: timing.recommended_day,   cls: "bg" },
            { l: "Urgency",  v: timing.urgency_window,    cls: "bg" },
          ].filter(s => s.v).map(s => (
            <div key={s.l} style={{ display: "flex", flexDirection: "column", gap: 5 }}>
              <span className="stitle">{s.l}</span>
              <span className={`badge ${s.cls}`}>{s.v}</span>
            </div>
          ))}
          {meta.iterations != null && (
            <div style={{ marginLeft: "auto", display: "flex", flexDirection: "column", gap: 5, alignItems: "flex-end" }}>
              <span className="stitle">Revisions</span>
              <span className="badge bb">{meta.iterations} iter{meta.iterations !== 1 ? "s" : ""}</span>
            </div>
          )}
        </div>
      )}

      {/* Tabs */}
      <div className="a2 tab-bar" style={{ marginBottom: 18 }}>
        {tabs.map(t => (
          <button key={t.id} className={`tab-item ${tab === t.id ? "active" : ""}`} onClick={() => setTab(t.id)}>
            {t.l}
          </button>
        ))}
      </div>

      {/* Email */}
      {tab === "email" && email && (
        <div className="a0">
          <LiveSendPanel
            company={company.name || result.domain}
            domain={result.domain}
            subject={email.subject_line}
            body={(email.body || email.opening || "") + (email.ps_line ? `\n\nP.S. ${email.ps_line}` : "")}
            campaignId={result.job_id || result.domain}
          />
          <Block label="Subject Line" badge={email.word_count ? `${email.word_count} words` : null} content={email.subject_line} />
          <Block label="Email Body" content={email.body || email.opening} />
          {email.ps_line && (
            <div className="card pad" style={{ marginBottom: 14 }}>
              <span className="stitle" style={{ marginRight: 10 }}>P.S.</span>
              <span style={{ fontFamily: "var(--mono)", fontSize: "0.875rem", color: "var(--text2)" }}>{email.ps_line}</span>
            </div>
          )}
        </div>
      )}

      {/* LinkedIn */}
      {tab === "linkedin" && linkedin && (
        <div className="a0">
          <Block
            label="Connection Request Note"
            badge={linkedin.connection_request_note ? `${linkedin.connection_request_note.length} chars` : null}
            content={linkedin.connection_request_note}
            sub={linkedin.follow_up_dm}
            subLabel="Follow-up DM (after they accept)"
          />
        </div>
      )}

      {/* Cold call */}
      {tab === "call" && callScr && (
        <div className="a0">
          {[
            { l: "Opener",          c: callScr.opener },
            { l: "Hook",            c: callScr.hook },
            { l: "Pivot Question",  c: callScr.pivot_question },
            { l: "If Interested",   c: callScr.if_interested },
            { l: "Voicemail Script",c: callScr.voicemail },
          ].filter(b => b.c).map(b => <Block key={b.l} label={b.l} content={b.c} />)}
        </div>
      )}

      {/* Strategy */}
      {tab === "strategy" && (
        <div className="a0 card pad">
          {drafts.sequence_suggestion && (
            <>
              <div className="stitle" style={{ marginBottom: 8 }}>Outreach Sequence</div>
              <p style={{ fontFamily: "var(--mono)", fontSize: "0.9375rem", color: "var(--green)", marginBottom: 18 }}>{drafts.sequence_suggestion}</p>
              <div className="hr" style={{ marginBottom: 18 }} />
            </>
          )}
          {strategy.rationale && (
            <>
              <div className="stitle" style={{ marginBottom: 8 }}>Rationale</div>
              <p style={{ fontSize: "0.9375rem", color: "var(--text2)", lineHeight: 1.7, marginBottom: 18 }}>{strategy.rationale}</p>
              <div className="hr" style={{ marginBottom: 18 }} />
            </>
          )}
          {strategy.top_pain_to_address && (
            <>
              <div className="stitle" style={{ marginBottom: 8 }}>Top Pain to Address</div>
              <p style={{ fontSize: "0.9375rem", color: "var(--text2)", marginBottom: 18 }}>{strategy.top_pain_to_address}</p>
              <div className="hr" style={{ marginBottom: 18 }} />
            </>
          )}
          {strategy.personalization_notes?.length > 0 && (
            <>
              <div className="stitle" style={{ marginBottom: 12 }}>Personalization Notes</div>
              {strategy.personalization_notes.map((n, i) => (
                <div key={i} style={{ display: "flex", gap: 12, padding: "6px 0", borderTop: i > 0 ? "1px solid var(--border)" : "none" }}>
                  <span style={{ color: "var(--green)", flexShrink: 0 }}>•</span>
                  <span style={{ fontSize: "0.9375rem", color: "var(--text2)" }}>{n}</span>
                </div>
              ))}
            </>
          )}
          {meta.top_issue && (
            <>
              <div className="hr" style={{ margin: "18px 0" }} />
              <div className="alert alert-amber">
                <div className="stitle" style={{ marginBottom: 5 }}>Critic Note</div>
                <p style={{ fontSize: "0.9375rem" }}>{meta.top_issue}</p>
              </div>
            </>
          )}
          {(result.total_sources_examined || result.research_duration_sec) && (
            <>
              <div className="hr" style={{ margin: "18px 0" }} />
              <div className="stitle" style={{ marginBottom: 12 }}>Research Stats</div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(3,1fr)", gap: 12 }}>
                {[
                  { l: "Sources",    v: result.total_sources_examined },
                  { l: "Duration",   v: result.research_duration_sec ? `${Math.round(result.research_duration_sec)}s` : null },
                  { l: "Iterations", v: result.total_iterations },
                ].filter(s => s.v).map(s => (
                  <div key={s.l} style={{ background: "var(--bg3)", borderRadius: 8, padding: "12px 16px" }}>
                    <div className="stitle" style={{ marginBottom: 5 }}>{s.l}</div>
                    <div style={{ fontFamily: "var(--mono)", fontSize: "1.25rem", fontWeight: 700, color: "var(--green)" }}>{s.v}</div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {/* Sequence */}
      {tab === "orch" && (
        <div className="a0 card pad">
          {orch.send_times?.length > 0 && (
            <>
              <div className="stitle" style={{ marginBottom: 12 }}>Recommended Send Times</div>
              {orch.send_times.map((t, i) => (
                <div key={i} style={{ display: "flex", gap: 12, alignItems: "center", padding: "6px 0", borderTop: i > 0 ? "1px solid var(--border)" : "none" }}>
                  <span className="badge bb">Step {i + 1}</span>
                  <span style={{ fontFamily: "var(--mono)", fontSize: "0.875rem", color: "var(--text2)" }}>{t}</span>
                </div>
              ))}
              <div className="hr" style={{ margin: "18px 0" }} />
            </>
          )}
          {orch.trigger_rules?.length > 0 && (
            <>
              <div className="stitle" style={{ marginBottom: 12 }}>Trigger Rules</div>
              {orch.trigger_rules.map((r, i) => (
                <div key={i} style={{ display: "flex", gap: 12, padding: "6px 0", borderTop: i > 0 ? "1px solid var(--border)" : "none" }}>
                  <span style={{ color: "var(--green)", flexShrink: 0 }}>→</span>
                  <span style={{ fontSize: "0.875rem", color: "var(--text2)" }}>{r}</span>
                </div>
              ))}
              <div className="hr" style={{ margin: "18px 0" }} />
            </>
          )}
          {orch.crm_tasks?.length > 0 && (
            <>
              <div className="stitle" style={{ marginBottom: 12 }}>CRM Tasks</div>
              {orch.crm_tasks.map((t, i) => (
                <div key={i} style={{ display: "flex", gap: 12, padding: "6px 0", borderTop: i > 0 ? "1px solid var(--border)" : "none" }}>
                  <span style={{ color: "var(--amber)", flexShrink: 0 }}>◆</span>
                  <span style={{ fontSize: "0.875rem", color: "var(--text2)" }}>{t}</span>
                </div>
              ))}
            </>
          )}
          {orch.next_action && (
            <>
              <div className="hr" style={{ margin: "18px 0" }} />
              <div className="stitle" style={{ marginBottom: 8 }}>Next Action</div>
              <p style={{ fontSize: "0.9375rem", color: "var(--text)" }}>{orch.next_action}</p>
            </>
          )}
          {orch.risk_score != null && (
            <>
              <div className="hr" style={{ margin: "18px 0" }} />
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="stitle">Risk Score</span>
                <span style={{
                  fontFamily: "var(--mono)", fontSize: "0.9375rem",
                  color: orch.risk_score < 0.4 ? "var(--green)" : orch.risk_score < 0.7 ? "var(--amber)" : "var(--red)",
                }}>{(orch.risk_score * 100).toFixed(0)}%</span>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
