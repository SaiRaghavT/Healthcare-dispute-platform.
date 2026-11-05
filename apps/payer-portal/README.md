# Healthcare Dispute Platform — Payer Portal

Frontend-only payer workflow prototype for synthetic disputes, Pre-IDR review, negotiation, IDR tracking, and CRM follow-up.

## Run locally

From this directory:

```powershell
npm install
npm run dev
```

The payer portal uses `http://127.0.0.1:5180/` and fails rather than silently switching to a port used by another app. Run `npm run build` for a production build and `npm run lint` for lint checks.

## Demo behavior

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

The service modules under `src/services/` isolate the current local demo behavior for later backend integration.
