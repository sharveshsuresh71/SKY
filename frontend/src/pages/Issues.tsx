import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Empty, ErrorBox, Loading } from "../components/States";

type Issue = { id: string; website_id: string; title: string; severity: string; status: string; affected_url: string; last_seen: string };

export default function Issues() {
  const { org } = useAuth();
  const [filter, setFilter] = useState("open");
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["issues", org?.id, filter],
    queryFn: () => api<Issue[]>(`/api/issues?org_id=${org!.id}&status=${filter}`),
    enabled: !!org,
  });
  const update = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      api(`/api/issues/${id}?status=${status}`, { method: "PATCH" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["issues"] }),
  });

  return (
    <div className="stack">
      <div className="row between">
        <h1>Issues</h1>
        <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter by status">
          <option value="open">Open</option>
          <option value="needs_verification">Needs verification</option>
          <option value="ignored">Ignored</option>
          <option value="all">All</option>
        </select>
      </div>
      {q.isLoading && <Loading label="Loading issues" />}
      {q.isError && <ErrorBox message={(q.error as ApiError).message} onRetry={() => q.refetch()} />}
      {q.data && q.data.length === 0 && (
        <Empty title="No issues here">
          <p className="muted">Issues appear after a scan finds a problem. <Link to="/app/websites">Run a scan</Link>.</p>
        </Empty>
      )}
      {q.data && q.data.length > 0 && (
        <ul className="issues">
          {q.data.map((i) => (
            <li key={i.id}>
              <div className="row between">
                <Link to={`/app/websites/${i.website_id}`}><strong>{i.title}</strong></Link>
                <span className={`badge ${i.severity}`}>{i.severity}</span>
              </div>
              <p className="muted small break">{i.affected_url}</p>
              <Explain issueId={i.id} />
              <div className="row gap">
                <span className="muted small">{i.status}</span>
                {i.status === "open" && (
                  <button className="btn secondary small" onClick={() => update.mutate({ id: i.id, status: "ignored" })}>Ignore</button>
                )}
                {i.status !== "resolved" && (
                  <button className="btn secondary small" onClick={() => update.mutate({ id: i.id, status: "resolved" })}>Mark resolved</button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      <p className="muted small">Marking an issue resolved sends it for verification. It is confirmed fixed only after a scan no longer finds it.</p>
    </div>
  );
}

function Explain({ issueId }: { issueId: string }) {
  const [text, setText] = useState<string | null>(null);
  const [label, setLabel] = useState<string>("");
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true);
    try {
      const r = await api<{ explanation: string; label: string }>(`/api/issues/${issueId}/explain`, { method: "POST" });
      setText(r.explanation);
      setLabel(r.label);
    } catch (e) {
      setText(e instanceof ApiError ? e.message : "Could not generate an explanation.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="stack small">
      {text === null ? (
        <button className="btn secondary small" onClick={go} disabled={busy}>{busy ? "Explaining…" : "Explain this issue"}</button>
      ) : (
        <>
          <p>{text}</p>
          <p className="muted small">{label}</p>
        </>
      )}
    </div>
  );
}
