import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ErrorBox, Loading } from "../components/States";

type Usage = { usage: { websites: number; members: number } };

export default function Settings() {
  const { me, org } = useAuth();
  const usage = useQuery({ queryKey: ["workspace-usage", org?.id], queryFn: () => api<Usage>(`/api/workspace/usage?org_id=${org!.id}`), enabled: !!org });
  return (
    <div className="stack">
      <h1>Settings</h1>
      <section className="panel">
        <h2>Profile</h2>
        <p><strong>{me?.user.name || "No name set"}</strong></p>
        <p className="muted">{me?.user.email}</p>
      </section>
      <section className="panel">
        <h2>Workspace</h2>
        <p>{org?.name} · your role: {org?.role}</p>
        {usage.isLoading && <Loading label="Loading workspace" />}
        {usage.isError && <ErrorBox message={(usage.error as Error).message} />}
        {usage.data && <div className="stat-grid">
          <div className="stat"><span className="muted">Websites monitored</span><strong>{usage.data.usage.websites}</strong></div>
          <div className="stat"><span className="muted">Workspace members</span><strong>{usage.data.usage.members}</strong></div>
        </div>}
        <p className="muted small">No subscription tiers or website-count restrictions. Add and monitor websites independently from this workspace.</p>
      </section>
    </div>
  );
}
