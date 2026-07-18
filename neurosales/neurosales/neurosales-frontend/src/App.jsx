import { useState, useEffect, createContext, useContext } from "react";
import LoginPage    from "./pages/LoginPage.jsx";
import ResearchPage from "./pages/ResearchPage.jsx";
import PipelinePage from "./pages/PipelinePage.jsx";
import ResultsPage  from "./pages/ResultsPage.jsx";
import OutreachPage from "./pages/OutreachPage.jsx";
import Sidebar      from "./components/Sidebar.jsx";

export const AuthCtx = createContext(null);
export const useAuth = () => useContext(AuthCtx);

export default function App() {
  const [token,  setToken]  = useState(() => sessionStorage.getItem("ns_tok") || "");
  const [page,   setPage]   = useState("research");
  const [result, setResult] = useState(null); // job result shared between pages

  useEffect(() => {
    token ? sessionStorage.setItem("ns_tok", token)
          : sessionStorage.removeItem("ns_tok");
  }, [token]);

  const logout = () => { setToken(""); setPage("research"); setResult(null); };

  // Not logged in → show login page full screen
  if (!token) return (
    <AuthCtx.Provider value={{ token, setToken, logout }}>
      <LoginPage />
    </AuthCtx.Provider>
  );

  return (
    <AuthCtx.Provider value={{ token, setToken, logout }}>
      <div className="app-shell">
        <Sidebar page={page} setPage={setPage} />
        <div className="content-area">
          {page === "research" && (
            <ResearchPage onResult={(r) => { setResult(r); setPage("results"); }} />
          )}
          {page === "pipeline" && (
            <PipelinePage onViewOutreach={(r) => { setResult(r); setPage("outreach"); }} />
          )}
          {page === "results" && (
            <ResultsPage result={result} goResearch={() => setPage("research")} />
          )}
          {page === "outreach" && (
            <OutreachPage result={result} goResearch={() => setPage("research")} />
          )}
        </div>
      </div>
    </AuthCtx.Provider>
  );
}
