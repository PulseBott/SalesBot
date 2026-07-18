import { useState, useRef, useEffect } from "react";
import { useAuth } from "../App.jsx";
import { api } from "../lib/api.js";

const SUGGESTIONS = [
  "What's driving urgency at this account?",
  "Who's the best decision maker to target?",
  "What pain point should the outreach lead with?",
];

export default function AskGraphChat({ domain }) {
  const { token } = useAuth();
  const [messages, setMessages] = useState([]); // { role: "user"|"assistant", text, sources? }
  const [input,    setInput]    = useState("");
  const [loading,  setLoading]  = useState(false);
  const [error,    setError]    = useState("");
  const bottomRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, loading]);

  const ask = async (question) => {
    const q = (question ?? input).trim();
    if (!q || loading) return;
    setInput("");
    setError("");
    setMessages(m => [...m, { role: "user", text: q }]);
    setLoading(true);
    try {
      const res = await api.askGraph(q, domain, token);
      setMessages(m => [...m, { role: "assistant", text: res.answer, sources: res.sources || [] }]);
    } catch (e) {
      setError(e.message || "Failed to reach the RAG pipeline");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <div className="stitle" style={{ marginBottom: 10 }}>Ask the Graph</div>
      <div style={{ fontSize: "0.8125rem", color: "var(--text3)", marginBottom: 12, lineHeight: 1.5 }}>
        Answers are grounded in Neo4j intent signals for <span style={{ fontFamily: "var(--mono)" }}>{domain}</span> plus
        retrieved outreach examples from the Pinecone RAG store.
      </div>

      {messages.length === 0 && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 14 }}>
          {SUGGESTIONS.map(s => (
            <button key={s} className="chip" style={{ textAlign: "left", cursor: "pointer" }} onClick={() => ask(s)}>
              {s}
            </button>
          ))}
        </div>
      )}

      <div style={{ flex: 1, overflowY: "auto", display: "flex", flexDirection: "column", gap: 12, marginBottom: 12, minHeight: 60 }}>
        {messages.map((m, i) => (
          <div key={i} style={{ display: "flex", flexDirection: "column", alignItems: m.role === "user" ? "flex-end" : "flex-start" }}>
            <div style={{
              maxWidth: "92%",
              background: m.role === "user" ? "var(--green-dim)" : "var(--bg3)",
              border: `1px solid ${m.role === "user" ? "var(--green-bd)" : "var(--border)"}`,
              borderRadius: 10,
              padding: "9px 12px",
              fontSize: "0.875rem",
              lineHeight: 1.55,
              color: m.role === "user" ? "var(--green)" : "var(--text)",
              whiteSpace: "pre-wrap",
            }}>
              {m.text}
            </div>
            {m.sources?.length > 0 && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 5, marginTop: 6, maxWidth: "92%" }}>
                {m.sources.map((s, j) => (
                  <span key={j} className={`badge ${s.type === "graph" ? "bb" : "bp"}`} title={s.detail} style={{ fontSize: "0.6875rem" }}>
                    {s.type === "graph" ? "◈" : "▤"} {s.label}
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}
        {loading && (
          <div style={{ display: "flex", gap: 8, alignItems: "center", color: "var(--text3)", fontSize: "0.8125rem" }}>
            <span className="spin" /> Querying graph + RAG…
          </div>
        )}
        {error && (
          <div className="alert alert-red" style={{ fontSize: "0.8125rem" }}>{error}</div>
        )}
        <div ref={bottomRef} />
      </div>

      <form onSubmit={e => { e.preventDefault(); ask(); }} style={{ display: "flex", gap: 8 }}>
        <input
          className="input"
          placeholder="Ask about this account…"
          value={input}
          onChange={e => setInput(e.target.value)}
          disabled={loading}
          style={{ flex: 1 }}
        />
        <button className="btn btn-primary" type="submit" disabled={loading || !input.trim()}>
          Ask
        </button>
      </form>
    </div>
  );
}
