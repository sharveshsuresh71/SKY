import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Loading, ErrorBox } from "../components/States";

export default function Settings() {
  const { me, org } = useAuth();
  const q = useQuery({ queryKey: ["me"], queryFn: () => api<unknown>("/api/auth/me") });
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
        <p>{org?.name} · {org?.plan} plan · your role: {org?.role}</p>
        <p className="muted small">Plans: Free includes 1 website and up to 10 scans per day.</p>
      </section>
      {q.isLoading && <Loading />}
      {q.isError && <ErrorBox message="Could not load account details." />}
    </div>
  );
}
