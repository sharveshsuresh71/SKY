import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Empty, ErrorBox, Loading } from "../components/States";

type Dash = {
  total_websites: number; scored_websites: number; healthy: number; warning: number; critical: number;
  open_issues: number; broken_links: number; average_score: number | null;
  recent_issues: { id: string; website_id: string; title: string; severity: string; status: string; last_seen: string }[];
  activity: { action: string; target: string; at: string }[];
};

export default function Dashboard() {
  const { org } = useAuth();
  const q = useQuery({
    queryKey: ["dashboard", org?.id],
    queryFn: () => api<Dash>(`/api/dashboard?org_id=${org!.id}`),
    enabled: !!org,
  });

  if (q.isLoading) return <Loading label="Loading your dashboard" />;
  if (q.isError) return <ErrorBox message={(q.error as Error).message} onRetry={() => q.refetch()} />;
  const d = q.data!;

  if (d.total_websites === 0) {
    return (
      <Empty title="No websites yet">
        <p className="muted">Add a website to start monitoring. The Free plan includes one.</p>
        <Link className="btn primary" to="/app/websites?new=1">Add your first website</Link>
      </Empty>
    );
  }

  const cards = [
    { label: "Websites", value: d.total_websites },
    { label: "Healthy", value: d.healthy },
    { label: "Warnings", value: d.warning },
    { label: "Critical", value: d.critical },
    { label: "Open issues", value: d.open_issues },
    { label: "Broken links", value: d.broken_links },
    { label: "Average score", value: d.average_score ?? "—" },
  ];

  return (
    <div className="stack">
      <h1>Overview</h1>
      <div className="stat-grid">
        {cards.map((c) => (
          <div key={c.label} className="stat">
            <span className="muted">{c.label}</span>
            <strong>{c.value}</strong>
          </div>
        ))}
      </div>
      {d.scored_websites === 0 && (
        <p className="muted">No completed scans yet. Run a scan on a website to see its health score.</p>
      )}
      <section className="panel">
        <h2>Recent issues</h2>
        {d.recent_issues.length === 0 ? (
          <p className="muted">No issues detected in your latest scans.</p>
        ) : (
          <ul className="list">
            {d.recent_issues.map((i) => (
              <li key={i.id}>
                <Link to={`/app/websites/${i.website_id}`}>{i.title}</Link>
                <span className={`badge ${i.severity}`}>{i.severity}</span>
                <span className="muted">{i.status}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="panel">
        <h2>Recent activity</h2>
        {d.activity.length === 0 ? <p className="muted">No activity yet.</p> : (
          <ul className="list">
            {d.activity.map((a, i) => (
              <li key={i}><span>{a.action}</span> <span className="muted">{new Date(a.at).toLocaleString()}</span></li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
