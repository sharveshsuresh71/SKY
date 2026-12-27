import { FormEvent, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Empty, ErrorBox, Loading } from "../components/States";

type Site = { id: string; name: string; host: string; url: string; latest_score: number | null; open_issues: number };
type Message = { role: "user" | "assistant"; content: string; provider?: string; evidence?: { scan_count: number; open_issue_count: number; uptime_checks: number; github_connected: boolean; website_profile_available: boolean } };

const STARTERS = [
  "Explain what this website does and who it is for.",
  "Summarize its current health and the most important problems to fix.",
  "What failed recently, and what should I investigate first?",
  "Give me a prioritized website repair plan.",
];

export default function Assistant() {
  const { org } = useAuth();
  const sites = useQuery({ queryKey: ["websites", org?.id], queryFn: () => api<Site[]>(`/api/websites?org_id=${org!.id}`), enabled: !!org });
  const [siteId, setSiteId] = useState("");
  const [repo, setRepo] = useState("");
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const selectedId = siteId || sites.data?.[0]?.id || "";
  const selected = sites.data?.find((s) => s.id === selectedId);

  async function send(text: string) {
    if (!selectedId || text.trim().length < 2 || busy) return;
    const question = text.trim();
    setMessages((old) => [...old, { role: "user", content: question }]);
    setDraft(""); setBusy(true); setError("");
    try {
      const result = await api<{ answer: string; provider: string; evidence: Message["evidence"] }>("/api/assistant/chat", {
        method: "POST", body: JSON.stringify({ website_id: selectedId, message: question, repository_url: repo.trim() || null }),
      });
      setMessages((old) => [...old, { role: "assistant", content: result.answer, provider: result.provider, evidence: result.evidence }]);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The assistant could not respond. Please try again.");
    } finally { setBusy(false); }
  }

  function submit(e: FormEvent) { e.preventDefault(); void send(draft); }

  if (sites.isLoading) return <Loading label="Loading your websites" />;
  if (sites.isError) return <ErrorBox message={(sites.error as Error).message} onRetry={() => sites.refetch()} />;
  if (!sites.data?.length) return <Empty title="Add a website to get started"><p className="muted">SKY Assistant uses real scan, issue and uptime evidence. Add a website and run its first scan to unlock website intelligence.</p></Empty>;

  return <div className="stack">
    <div>
      <p className="muted small">SKY INTELLIGENCE</p>
      <h1>Website assistant</h1>
      <p className="muted">Ask about site purpose, health, recent failures, scan findings and what to fix next.</p>
    </div>
    <section className="panel assistant-context">
      <label>Website
        <select value={selectedId} onChange={(e) => { setSiteId(e.target.value); setMessages([]); }}>
          {sites.data.map((s) => <option key={s.id} value={s.id}>{s.name || s.host} — {s.url}</option>)}
        </select>
      </label>
      {selected && <div className="row gap small"><span className="badge">{selected.latest_score === null ? "Not scanned" : `Health ${selected.latest_score}`}</span><span className="badge">{selected.open_issues} open issues</span></div>}
      <label>Public GitHub repository (optional)
        <input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="https://github.com/owner/repository" />
      </label>
      <p className="muted small">When supplied, SKY checks recent public commits and available checks for the latest commit. Private repositories are not supported in this version.</p>
    </section>
    <section className="panel assistant-chat" aria-label="Assistant conversation">
      {messages.length === 0 ? <div className="assistant-welcome"><h2>What would you like to know?</h2><p className="muted">I’ll ground answers in SKY’s recorded evidence, not guesses.</p><div className="assistant-starters">{STARTERS.map((s) => <button key={s} className="btn secondary small" onClick={() => void send(s)}>{s}</button>)}</div></div> : <div className="assistant-messages" aria-live="polite">
        {messages.map((m, i) => <article key={i} className={`assistant-message ${m.role}`}><strong>{m.role === "user" ? "You" : "SKY Assistant"}</strong><div className="assistant-answer">{m.content}</div>{m.role === "assistant" && m.evidence && <p className="muted small">Evidence: {m.evidence.scan_count} scans · {m.evidence.open_issue_count} open issues · {m.evidence.uptime_checks} uptime checks · {m.evidence.github_connected ? "GitHub connected" : "No GitHub data"} · {m.provider}</p>}</article>)}
        {busy && <article className="assistant-message assistant"><strong>SKY Assistant</strong><p className="muted">Reviewing website evidence…</p></article>}
      </div>}
      {error && <p className="form-error" role="alert">{error}</p>}
      <form className="assistant-compose" onSubmit={submit}><textarea value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Ask about your website's health, failures, commits or fixes…" rows={3} maxLength={4000} /><button className="btn primary" disabled={busy || draft.trim().length < 2}>{busy ? "Thinking…" : "Ask SKY"}</button></form>
      <p className="muted small">SKY explains and recommends repairs; it does not modify your website or deploy code.</p>
    </section>
  </div>;
}
