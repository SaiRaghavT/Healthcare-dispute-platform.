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

- Dispute and task state is stored in browser `localStorage`.
- Document selection is local only; no file data is uploaded or retained by a server.
- IDR actions are simulated locally and do not contact an external portal.
- Provider counteroffers are read-only in the payer workspace. Use the negotiation page's demo event to simulate a provider submission; it uses preset amounts, records the provider and submission time, and adds the update to offer history.
- Mock member, claim, eligibility, QPA, negotiation, and IDR values are synthetic and illustrative.
- Use **Reset Demo Data** in the header to restore the starter dataset.

The service modules under `src/services/` isolate the current local demo behavior for later backend integration.
