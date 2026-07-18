import { useAuth } from "../App.jsx";

const NAV = [
  { id: "research", label: "Research",
    icon: <svg width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7" viewBox="0 0 24 24"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.35-4.35"/></svg> },
  { id: "pipeline", label: "Pipeline",
    icon: <svg width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg> },
  { id: "results", label: "Results",
    icon: <svg width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7" viewBox="0 0 24 24"><path d="M8 21h8"/><path d="M12 17v4"/><path d="M7 4h10v5a5 5 0 0 1-10 0V4Z"/><path d="M17 4h2a2 2 0 0 1 2 2 4 4 0 0 1-4 4"/><path d="M7 4H5a2 2 0 0 0-2 2 4 4 0 0 0 4 4"/></svg> },
  { id: "outreach", label: "Outreach",
    icon: <svg width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7" viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-10 7L2 7"/></svg> },
];

export default function Sidebar({ page, setPage }) {
  const { logout } = useAuth();

  const navBtn = (it) => {
    const active = page === it.id;
    return (
      <button key={it.id}
        title={it.label}
        onClick={() => setPage(it.id)}
        style={{
          width: 44, height: 44, borderRadius: 10,
          display: "flex", alignItems: "center", justifyContent: "center",
          transition: "all 0.15s",
          background: active ? "rgba(0,217,139,0.12)" : "transparent",
          color:      active ? "var(--green)"          : "var(--text3)",
          border:     active ? "1px solid rgba(0,217,139,0.22)" : "1px solid transparent",
          marginBottom: 2,
        }}
        onMouseEnter={e => { if (!active) { e.currentTarget.style.background="var(--bg3)"; e.currentTarget.style.color="var(--text2)"; }}}
        onMouseLeave={e => { if (!active) { e.currentTarget.style.background="transparent"; e.currentTarget.style.color="var(--text3)"; }}}
      >
        {it.icon}
      </button>
    );
  };

  return (
    <aside className="sidebar">
      {/* Logo mark */}
      <div style={{
        width: 36, height: 36, borderRadius: 9,
        background: "var(--green)", color: "#000",
        display: "flex", alignItems: "center", justifyContent: "center",
        fontWeight: 800, fontSize: 17, marginBottom: 18, flexShrink: 0,
        letterSpacing: "-0.02em",
      }}>N</div>

      {NAV.map(navBtn)}

      <div style={{ flex: 1 }} />

      {/* Logout */}
      <button title="Sign out" onClick={logout}
        style={{ width: 44, height: 44, borderRadius: 10, display: "flex", alignItems: "center", justifyContent: "center", color: "var(--text3)", transition: "all 0.15s" }}
        onMouseEnter={e => { e.currentTarget.style.color="var(--red)"; e.currentTarget.style.background="var(--red-dim)"; }}
        onMouseLeave={e => { e.currentTarget.style.color="var(--text3)"; e.currentTarget.style.background="transparent"; }}
      >
        <svg width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.7" viewBox="0 0 24 24">
          <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/>
          <polyline points="16 17 21 12 16 7"/>
          <line x1="21" y1="12" x2="9" y2="12"/>
        </svg>
      </button>
    </aside>
  );
}
