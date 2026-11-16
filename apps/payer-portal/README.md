# Healthcare Dispute Platform — Payer Portal

Frontend payer workflow for entering and reviewing dispute information. The portal starts with empty dispute, task, and document collections. User-entered records are stored in the browser's existing `localStorage` keys; no sample records are added automatically.

## Run locally

From this directory:

```powershell
npm install
npm run dev
```

The payer portal uses `http://127.0.0.1:5180/` and fails rather than silently switching to a port used by another app. Run `npm run build` for a production build and `npm run lint` for lint checks.

The service modules under `src/services/` currently provide browser-local persistence. Document selection records metadata locally; it does not upload files to a server. IDR submission and determination workflows require externally confirmed, user-entered information.
