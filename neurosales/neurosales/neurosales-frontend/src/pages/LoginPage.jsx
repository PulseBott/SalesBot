import { useState } from "react";
import { useAuth } from "../App.jsx";
import { api } from "../lib/api.js";

export default function LoginPage() {
  const { setToken } = useAuth();
  const [user,    setUser]    = useState("admin");
  const [pass,    setPass]    = useState("");
  const [err,     setErr]     = useState("");
  const [loading, setLoading] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    if (!user || !pass) { setErr("Please enter username and password"); return; }
    setLoading(true); setErr("");
    try {
      const d = await api.login(user, pass);
      setToken(d.access_token);
    } catch (e) {
      setErr(e.message || "Login failed — check credentials");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{
      width: "100%", height: "100%",
      display: "flex", alignItems: "center", justifyContent: "center",
      background: "var(--bg)",
      position: "relative", overflow: "hidden",
    }}>
      {/* Ambient glow */}
      <div style={{
        position: "absolute", top: "40%", left: "50%",
        transform: "translate(-50%, -50%)",
        width: 600, height: 600, borderRadius: "50%",
        background: "radial-gradient(circle, rgba(0,217,139,0.04) 0%, transparent 65%)",
        pointerEvents: "none",
      }} />

      <div className="a0" style={{ width: 380, position: "relative", zIndex: 1 }}>
        {/* Logo */}
        <div style={{ textAlign: "center", marginBottom: 36 }}>
          <div style={{
            width: 54, height: 54, borderRadius: 14,
            background: "var(--green)", margin: "0 auto 16px",
            display: "flex", alignItems: "center", justifyContent: "center",
            fontWeight: 800, fontSize: 26, color: "#000",
            boxShadow: "0 0 40px rgba(0,217,139,0.2)",
          }}>N</div>
          <h1 style={{ fontSize: "1.375rem", fontWeight: 700, letterSpacing: "-0.02em" }}>
            NeuroSales PRO
          </h1>
          <p style={{ color: "var(--text3)", fontSize: "0.875rem", marginTop: 6 }}>
            Autonomous B2B Sales Intelligence
          </p>
        </div>

        {/* Form */}
        <form onSubmit={submit} className="card pad" style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          <div>
            <label className="label">Username</label>
            <input className="input" value={user} onChange={e => setUser(e.target.value)} placeholder="admin" autoFocus />
          </div>
          <div>
            <label className="label">Password</label>
            <input className="input" type="password" value={pass} onChange={e => setPass(e.target.value)} placeholder="••••••••••" />
          </div>

          {err && (
            <div className="alert alert-red" style={{ fontSize: "0.8125rem" }}>{err}</div>
          )}

          <button type="submit" className="btn btn-primary" disabled={loading}
            style={{ width: "100%", justifyContent: "center", marginTop: 4 }}>
            {loading
              ? <><span className="spin" style={{ width: 15, height: 15, borderWidth: 2 }} />Signing in…</>
              : "Sign in →"}
          </button>
        </form>

        <p style={{ textAlign: "center", color: "var(--text3)", fontSize: "0.75rem", marginTop: 18 }}>
          Default: <span style={{ fontFamily: "var(--mono)" }}>admin / neurosales2025</span>
        </p>
      </div>
    </div>
  );
}
