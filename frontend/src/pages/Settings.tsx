import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ErrorBox, Loading } from "../components/States";

type Plan = { plan: string; limits: Record<string, number>; usage: { websites: number; members: number } };

export default function Settings() {
  const { me, org } = useAuth();
  const [params] = useSearchParams();
  const [err, setErr] = useState<string | null>(null);
  const plan = useQuery({ queryKey: ["plan", org?.id], queryFn: () => api<Plan>(`/api/plan?org_id=${org!.id}`), enabled: !!org });
  const checkout = useMutation({
    mutationFn: (p: string) => api<{ url: string }>(`/api/billing/checkout?org_id=${org!.id}`, { method: "POST", body: JSON.stringify({ plan: p }) }),
    onSuccess: (d) => { window.location.href = d.url; },
    onError: (e) => setErr(e instanceof ApiError ? e.message : "Checkout failed."),
  });
  const isOwner = org?.role === "owner";

  return (
    <div className="stack">
      <h1>Settings</h1>
      {params.get("billing") === "success" && <p className="muted">Thanks. Your plan updates once payment is confirmed.</p>}
      <section className="panel">
        <h2>Profile</h2>
        <p><strong>{me?.user.name || "No name set"}</strong></p>
        <p className="muted">{me?.user.email}</p>
      </section>
      <section className="panel">
        <h2>Workspace and plan</h2>
        <p>{org?.name} · your role: {org?.role}</p>
        {plan.isLoading && <Loading label="Loading plan" />}
        {plan.isError && <ErrorBox message={(plan.error as ApiError).message} />}
        {plan.data && (
          <>
            <p>Plan: <strong>{plan.data.plan}</strong></p>
            <p className="muted small">Websites {plan.data.usage.websites} / {plan.data.limits.websites === 0 ? "Unlimited" : plan.data.limits.websites} · Members {plan.data.usage.members} / {plan.data.limits.members} · Scans per day {plan.data.limits.scans_per_day} · Crawl up to {plan.data.limits.crawl_pages} pages per scan</p>
            {isOwner && plan.data.plan === "free" && (
              <div className="row gap">
                <button className="btn secondary small" onClick={() => checkout.mutate("pro")} disabled={checkout.isPending}>Upgrade to Pro</button>
                <button className="btn secondary small" onClick={() => checkout.mutate("agency")} disabled={checkout.isPending}>Upgrade to Agency</button>
              </div>
            )}
            {!isOwner && <p className="muted small">Only the workspace owner can change the plan.</p>}
            {err && <p className="form-error" role="alert">{err}</p>}
          </>
        )}
      </section>
    </div>
  );
}
