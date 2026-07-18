import { useState, useRef, useEffect, useCallback } from "react";
import { useAuth } from "../App.jsx";
import { api, openJobSocket } from "../lib/api.js";

const PHASES = [
  { k: "init",          l: "Init"        },
  { k: "research",      l: "Research"    },
  { k: "strategy",      l: "Strategy"    },
  { k: "copywriter",    l: "Copywriter"  },
  { k: "orchestration", l: "Orchestrate" },
  { k: "finalizing",    l: "Finalise"    },
];

function PhaseBar({ phase, progress }) {
  const idx = PHASES.findIndex(p => p.k === phase);
  return (
    <div>
      {/* Progress bar */}
      <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
        <span style={{ fontSize: "0.8125rem", color: "var(--text2)", fontWeight: 500 }}>
          {PHASES[idx]?.l || "Running"}
        </span>
        <span style={{ fontFamily: "var(--mono)", fontSize: "0.75rem", color: "var(--green)" }}>
          {progress}%
        </span>
      </div>
      <div className="bar-track" style={{ height: 5, marginBottom: 20 }}>
        <div className="bar-fill" style={{ width: `${progress}%`, background: "var(--green)" }} />
      </div>
      {/* Steps */}
      <div style={{ display: "flex" }}>
        {PHASES.map((p, i) => {
          const done   = i <  idx;
          const active = i === idx;
          const pend   = i >  idx;
          return (
            <div key={p.k} style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center", gap: 7, position: "relative" }}>
              {i > 0 && (
                <div style={{ position: "absolute", right: "50%", top: 13, width: "50%", height: 1,
                  background: done || active ? "var(--green)" : "var(--border)" }} />
              )}
              {i < PHASES.length - 1 && (
                <div style={{ position: "absolute", left: "50%", top: 13, width: "50%", height: 1,
                  background: done ? "var(--green)" : "var(--border)" }} />
              )}
              <div style={{
                width: 26, height: 26, borderRadius: "50%", zIndex: 1,
                display: "flex", alignItems: "center", justifyContent: "center",
                fontSize: "0.6875rem",
                background: done   ? "var(--green)"              :
                            active ? "rgba(0,217,139,0.15)"      : "var(--bg3)",
                border: `1px solid ${done || active ? "var(--green)" : "var(--border)"}`,
                color:  done ? "#000" : active ? "var(--green)" : "var(--text3)",
                animation: active ? "glow 2s infinite" : "none",
              }}>
                {done   ? "✓"
                : active ? <span className="spin" style={{ width: 11, height: 11, borderWidth: 1.5 }} />
                : i + 1}
              </div>
              <span style={{
                fontSize: "0.625rem", fontWeight: 600, letterSpacing: "0.06em",
                textTransform: "uppercase", textAlign: "center",
                color: pend ? "var(--text3)" : "var(--text2)",
              }}>{p.l}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function ResearchPage({ onResult }) {
  const { token }                   = useAuth();
  const [domain,   setDomain]       = useState("");
  const [status,   setStatus]       = useState("idle"); // idle | running | done | error
  const [phase,    setPhase]        = useState("init");
  const [progress, setProgress]     = useState(0);
  const [logs,     setLogs]         = useState([]);
  const [jobId,    setJobId]        = useState("");
  const [error,    setError]        = useState("");
  const logsEndRef = useRef(null);
  const wsRef      = useRef(null);
  const statusRef  = useRef(status);
  statusRef.current = status;

  useEffect(() => {
    logsEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs]);

  useEffect(() => () => wsRef.current?.close(), []);

  const addLog = (msg, t = "info") =>
    setLogs(prev => [...prev, {
      msg, t,
      ts: new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
    }]);

  const poll = useCallback(async (id) => {
    addLog("Falling back to polling…", "sys");
    for (let i = 0; i < 90; i++) {
      await new Promise(r => setTimeout(r, 3000));
      if (statusRef.current === "done") return;
      try {
        const d = await api.getJob(id, token);
        if (d.phase && d.phase !== "queued") setPhase(d.phase);
        if (typeof d.progress === "number")  setProgress(d.progress);
        if (d.status === "complete" && d.result) {
          setPhase("finalizing"); setProgress(100);
          setStatus("done");
          addLog("✅ Pipeline complete!", "ok");
          onResult(d.result);
          return;
        }
        if (d.status === "failed")    { setError(d.error || "Job failed");    setStatus("error"); return; }
        if (d.status === "cancelled") { setError("Job was cancelled.");        setStatus("error"); return; }
      } catch {}
    }
    setError("Timed out after ~4.5 minutes.");
    setStatus("error");
  }, [token, onResult]);

  const run = async () => {
    if (!domain.trim() || status === "running") return;
    const d = domain.trim().replace(/^https?:\/\//, "").replace(/\/$/, "");
    setStatus("running"); setLogs([]); setPhase("init");
    setProgress(0); setError(""); setJobId("");

    try {
      addLog(`Starting pipeline for ${d}…`, "sys");
      const job = await api.startResearch(d, token);
      const id  = job.job_id;
      if (!id) throw new Error("No job_id from server");
      setJobId(id);
      addLog(`Job ID: ${id}`, "sys");

      wsRef.current = openJobSocket(id, (ev) => {
        switch (ev.type) {
          case "connected": addLog("Connected to agent pipeline", "sys"); break;
          case "progress":
            if (ev.message) addLog(ev.message);
            if (ev.phase)    setPhase(ev.phase);
            if (typeof ev.progress === "number") setProgress(ev.progress);
            break;
          case "complete":
            setPhase("finalizing"); setProgress(100);
            setStatus("done");
            addLog("✅ Pipeline complete!", "ok");
            onResult(ev.result);
            break;
          case "error":
            setError(ev.error || ev.message || "Pipeline failed");
            setStatus("error");
            break;
          case "cancelled":
            setError("Job cancelled."); setStatus("error"); break;
          case "ws_error":
            addLog("WebSocket error — switching to polling", "warn");
            poll(id); break;
          case "ws_closed":
            if (statusRef.current === "running") poll(id); break;
        }
      });
    } catch (e) {
      setError(e.message); setStatus("error");
    }
  };

  const cancel = async () => {
    wsRef.current?.close();
    if (jobId) try { await api.cancelJob(jobId, token); } catch {}
    setStatus("idle"); setLogs([]); setPhase("init"); setProgress(0); setJobId("");
  };

  const LC = { info:"var(--text2)", ok:"var(--green)", sys:"var(--text3)", warn:"var(--amber)", err:"var(--red)" };

  return (
    <div className="page-wrap">

      {/* Heading */}
      <div className="a0" style={{ marginBottom: 28 }}>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700, letterSpacing: "-0.02em" }}>
          Research a Company
        </h1>
        <p style={{ color: "var(--text2)", fontSize: "0.9375rem", marginTop: 6 }}>
          Enter any company domain — the 4-agent swarm researches, strategizes, and writes personalized outreach.
        </p>
      </div>

      {/* Input */}
      <div className="a1 card pad" style={{ marginBottom: 20, display: "flex", gap: 14, alignItems: "flex-end" }}>
        <div style={{ flex: 1 }}>
          <label className="label">Company Domain</label>
          <input
            className="input"
            value={domain}
            onChange={e => setDomain(e.target.value)}
            onKeyDown={e => e.key === "Enter" && status !== "running" && run()}
            placeholder="e.g. stripe.com"
            disabled={status === "running"}
          />
        </div>
        {status === "running"
          ? <button className="btn btn-cancel" onClick={cancel} style={{ height: 44 }}>Cancel</button>
          : <button className="btn btn-primary" onClick={run}
              disabled={!domain.trim()} style={{ height: 44, minWidth: 140 }}>
              Run Pipeline →
            </button>
        }
      </div>

      {/* Phase tracker */}
      {(status === "running" || status === "done") && (
        <div className="a1 card pad" style={{ marginBottom: 20 }}>
          <PhaseBar phase={status === "done" ? "finalizing" : phase} progress={status === "done" ? 100 : progress} />
        </div>
      )}

      {/* Live log */}
      {logs.length > 0 && (
        <div className="a2 card pad" style={{ marginBottom: 20 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
            <div style={{
              width: 7, height: 7, borderRadius: "50%",
              background: status === "running" ? "var(--green)" : "var(--text3)",
              animation: status === "running" ? "blink 1.2s infinite" : "none",
            }} />
            <span className="stitle">Agent Log</span>
            {jobId && (
              <span style={{ marginLeft: "auto", fontFamily: "var(--mono)", fontSize: "0.6875rem", color: "var(--text3)" }}>
                {jobId.slice(0, 8)}…
              </span>
            )}
          </div>
          <div className="log-box">
            {logs.map((l, i) => (
              <div key={i} style={{ display: "flex", gap: 14 }}>
                <span style={{ color: "var(--text3)", flexShrink: 0, minWidth: 60 }}>{l.ts}</span>
                <span style={{ color: LC[l.t] || "var(--text2)" }}>{l.msg}</span>
              </div>
            ))}
            <div ref={logsEndRef} />
          </div>
        </div>
      )}

      {/* Error */}
      {status === "error" && (
        <div className="a1" style={{ marginBottom: 20 }}>
          <div className="alert alert-red">
            <p style={{ fontWeight: 600, marginBottom: 5 }}>Pipeline failed</p>
            <p style={{ opacity: 0.85, marginBottom: 10 }}>{error}</p>
            <p style={{ fontSize: "0.8125rem", color: "var(--text3)" }}>
              Make sure Docker is running: <span style={{ fontFamily: "var(--mono)" }}>docker-compose up</span>
            </p>
            <button className="btn btn-ghost" style={{ marginTop: 14, fontSize: "0.8125rem" }}
              onClick={() => { setStatus("idle"); setError(""); }}>Try again</button>
          </div>
        </div>
      )}

      {/* Success summary */}
      {status === "done" && (
        <div className="a0 card pad" style={{ borderColor: "rgba(0,217,139,0.2)" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 14 }}>
            <div>
              <p style={{ fontWeight: 700, fontSize: "1rem", color: "var(--green)" }}>
                ✓ Research complete
              </p>
              <p style={{ color: "var(--text2)", fontSize: "0.875rem", marginTop: 3 }}>{domain}</p>
            </div>
            <p style={{ fontSize: "0.875rem", color: "var(--text2)" }}>
              Redirecting to <strong style={{ color: "var(--text)" }}>Results</strong> — a fun breakdown of what the agents found.
            </p>
          </div>
        </div>
      )}
    </div>
  );
}
