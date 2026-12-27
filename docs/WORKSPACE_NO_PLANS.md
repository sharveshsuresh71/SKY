# SKY workspace model (no subscription plans)

SKY now uses a single workspace model rather than Free / Pro / Agency tiers.

- Website count is not capped by a plan. The add-website API has no per-workspace or per-hour website-count quota.
- Scan requests are not capped by a daily plan quota.
- Team membership is not capped by a plan.
- Upgrade buttons, plan labels, plan usage summaries and checkout UI/API have been removed.
- The existing database `organizations.plan` and Stripe columns are retained only for backwards compatibility with already-deployed databases. They are not returned by the auth API, displayed in the UI, or used to enforce workspace limits.
- Every website is listed independently with its own latest health score, open issue count, broken-link count, pages crawled, links checked and scan status. Selecting a website opens its own scan history and detailed issue list.

The crawler still applies per-scan operational bounds and SSRF protections. These protect the service and target websites; they are not subscription tiers. Add only websites you own or are authorized to monitor.

## Deployment

No database migration is required. Keep the existing Neon database and environment variables. Deploy the backend and frontend normally. Existing organization and website records are preserved.
