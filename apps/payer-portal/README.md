# Healthcare Dispute Platform — Payer Portal

Payer CRM for tenant-scoped claims, simulated payments, remittances, disputes,
Pre-IDR workflow results, reviewer actions, agent monitoring, and reports.

## Run locally

From this directory:

```powershell
npm install
npm run dev
```

The payer portal uses `http://127.0.0.1:5180/` and fails rather than silently switching to a port used by another app. Run `npm run build` for a production build and `npm run lint` for lint checks.

## Demo behavior

- **CRM** connects to authenticated claims and payer-dispute APIs, persisted
  workflow result/review endpoints, and reviewer actions. Enter an OIDC bearer access
  token obtained through your approved identity provider. It is held in page
  memory only and cleared on disconnect or reload. Set `VITE_API_BASE_URL` if
  the API is not at `http://127.0.0.1:8000`.
- Claim and dispute records are loaded from PostgreSQL through the API.
  Payment actions only create simulated payment and remittance records.

- Dispute, task, and document metadata are stored in browser `localStorage`.
- Use **Dispute Queue → Start new dispute intake** to create a mock intake. Intake checks required fields and flags duplicate claim/provider/member/service-date combinations before saving.
- Follow the case workflow in order: **Dispute Intake → Pre-IDR Review → Open Negotiation → IDR Management → Payment & Closure**. Eligibility, IDR readiness, payment, and closure actions are gated by their required mock data.
- The amount in dispute is kept separate from billed, allowed, payer-paid, member-responsibility, and adjustment amounts.
- Document selection is local only; use the required document types shown for the selected case to satisfy IDR readiness. The app records document metadata, but no file data is uploaded or retained by a server.
- IDR actions are simulated locally and do not contact an external portal.
- Provider counteroffers are read-only in the payer workspace. Use the negotiation page's demo event to simulate a provider submission; it uses preset amounts, records the provider and submission time, and adds the update to offer history.
- Payment does not close a case. Complete the closure checklist and confirm closure explicitly; CRM task completion never advances the dispute stage.
- Mock member, claim, eligibility, QPA, negotiation, and IDR values are synthetic and illustrative.
- Use **Reset Demo Data** in the header to restore the starter dataset.

The CRM API adapter lives in `src/services/crmApi.js`. The legacy local demo
portal code is retained for reference and is not the default application.
