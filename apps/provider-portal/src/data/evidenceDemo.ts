import type { DemoEvidenceRecord } from "../types/evidence";

const sampleActivity = (id: string, createdAt: string, action = "Sample evidence record created") => [
  { id: `${id}-event-1`, timestamp: createdAt, action, actor: "Demo workspace", detail: "Illustrative event; not an application audit record." },
];

export const DEMO_EVIDENCE_RECORDS: DemoEvidenceRecord[] = [
  {
    id: "DEMO-EV-1001", title: "Claim submission summary", category: "Claim documents", claimReference: "DEMO-CLM-1042", disputeId: "demo-01", disputeReference: "DEMO-DSP-2048", source: "Provider portal sample", createdAt: "2026-11-08T09:12:00Z", illustrativeFormat: "PDF · illustrative only", status: "Received", verificationRequired: false,
    metadata: { "Sample source": "Provider portal intake", "Record class": "Claim summary", "File attached": "No" }, notes: ["This row is sample metadata. No claim document is attached."], serviceLines: ["Emergency evaluation · line 1", "Facility service · line 2"],
    financialRelevance: { label: "Billed amount in sample claim", amount: 8500, currency: "USD", explanation: "Copied from the corresponding demo claim row; not a document-derived amount." }, remittance: null, activity: sampleActivity("DEMO-EV-1001", "2026-11-08T09:12:00Z"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-1002", title: "835 remittance status reference", category: "Remittance evidence", claimReference: "DEMO-CLM-1042", disputeId: "demo-01", disputeReference: "DEMO-DSP-2048", source: "Mock remittance catalog", createdAt: "2026-11-12T10:42:00Z", illustrativeFormat: "835 · illustrative reference", status: "Pending Review", verificationRequired: true,
    metadata: { "Sample source": "Mock remittance catalog", "Document attached": "No", "Reference only": "Yes" }, notes: ["Synthetic batch and adjudication identifiers; no EDI payload is present."], serviceLines: ["Emergency evaluation · line 1"],
    financialRelevance: { label: "Payer paid amount in sample", amount: 3800, currency: "USD", explanation: "Demonstration value copied from sample data. No financial reconciliation is run here." }, remittance: { batchReference: "DEMO-BATCH-835-014", transactionReference: "DEMO-TRN-835-014-02", adjudicationReference: "DEMO-ADJ-1042-01", reconciliationStatus: "Sample balanced", matchingStatus: "Sample matched", billed: 8500, allowed: 4200, paid: 3800, currency: "USD" }, activity: sampleActivity("DEMO-EV-1002", "2026-11-12T10:42:00Z", "Sample remittance reference created"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-1003", title: "Explanation of Benefits reference", category: "EOB documents", claimReference: "DEMO-CLM-1049", disputeId: "demo-01", disputeReference: "DEMO-DSP-2048", source: "Mock remittance catalog", createdAt: "2026-11-11T14:16:00Z", illustrativeFormat: "PDF · illustrative only", status: "Received", verificationRequired: false,
    metadata: { "Payer label": "Northstar Health Plan · sample", "Document attached": "No" }, notes: ["The UI does not contain or preview an EOB document."], serviceLines: ["CT imaging · line 1"],
    financialRelevance: { label: "Allowed amount in sample claim", amount: 6600, currency: "USD", explanation: "Reference to mock claim data only." }, remittance: null, activity: sampleActivity("DEMO-EV-1003", "2026-11-11T14:16:00Z"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-1004", title: "Executed rate schedule reference", category: "Contract benchmarks", claimReference: "DEMO-CLM-1042", disputeId: "demo-01", disputeReference: "DEMO-DSP-2048", source: "Mock contract evidence list", createdAt: "2026-11-10T15:30:00Z", illustrativeFormat: "XLSX · illustrative only", status: "Pending Review", verificationRequired: true,
    metadata: { "Payer label": "Northstar Health Plan · sample", "Benchmark version": "DEMO-RATE-v2", "Contract file attached": "No" }, notes: ["A benchmark reference is not proof of contractual underpayment without source review."], serviceLines: ["Emergency evaluation · line 1"],
    financialRelevance: { label: "Expected allowed in sample A03 reference", amount: 4200, currency: "USD", explanation: "Sample value only; this screen does not recalculate A02 or A03." }, remittance: null, activity: sampleActivity("DEMO-EV-1004", "2026-11-10T15:30:00Z"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-1005", title: "Emergency department record index", category: "Medical records", claimReference: "DEMO-CLM-1056", disputeId: "demo-01", disputeReference: "DEMO-DSP-2048", source: "Mock clinical evidence list", createdAt: "2026-11-08T08:00:00Z", illustrativeFormat: "PDF · illustrative only", status: "Pending Review", verificationRequired: false,
    metadata: { "Record class": "Clinical index", "Clinical document attached": "No", "Patient data": "Not present" }, notes: ["No clinical note or patient data is stored in this demo record."], serviceLines: ["Emergency facility · line 1"],
    financialRelevance: null, remittance: null, activity: sampleActivity("DEMO-EV-1005", "2026-11-08T08:00:00Z"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-1006", title: "Payer negotiation correspondence reference", category: "Correspondence", claimReference: "DEMO-CLM-1042", disputeId: "demo-01", disputeReference: "DEMO-DSP-2048", source: "Mock correspondence list", createdAt: "2026-11-13T11:25:00Z", illustrativeFormat: "EML · illustrative only", status: "Received", verificationRequired: false,
    metadata: { "Direction": "Inbound · sample", "Message attached": "No" }, notes: ["This item is a sample reference; no payer message is stored."], serviceLines: [],
    financialRelevance: null, remittance: null, activity: sampleActivity("DEMO-EV-1006", "2026-11-13T11:25:00Z"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-2001", title: "835 adjudication record reference", category: "835 records", claimReference: "DEMO-CLM-1086", disputeId: "demo-02", disputeReference: "DEMO-DSP-2052", source: "Mock remittance catalog", createdAt: "2026-11-09T13:18:00Z", illustrativeFormat: "835 · illustrative reference", status: "Pending Review", verificationRequired: true,
    metadata: { "Sample source": "Mock remittance catalog", "EDI payload attached": "No" }, notes: ["This is not an X12 payload or persisted remittance record."], serviceLines: ["Diagnostic radiology · line 1"],
    financialRelevance: { label: "Payer paid amount in sample", amount: 4800, currency: "USD", explanation: "Demonstration amount only." }, remittance: { batchReference: "DEMO-BATCH-835-021", transactionReference: "DEMO-TRN-835-021-07", adjudicationReference: "DEMO-ADJ-1086-01", reconciliationStatus: "Sample variance", matchingStatus: "Sample matched", billed: 9800, allowed: 5200, paid: 4800, currency: "USD" }, activity: sampleActivity("DEMO-EV-2001", "2026-11-09T13:18:00Z"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-2002", title: "Imaging service documentation index", category: "Medical records", claimReference: "DEMO-CLM-1093", disputeId: "demo-02", disputeReference: "DEMO-DSP-2052", source: "Mock clinical evidence list", createdAt: "2026-11-07T10:30:00Z", illustrativeFormat: "PDF · illustrative only", status: "Received", verificationRequired: false,
    metadata: { "Record class": "Imaging index", "File attached": "No" }, notes: ["No clinical record or image is stored here."], serviceLines: ["Advanced imaging · line 1"],
    financialRelevance: null, remittance: null, activity: sampleActivity("DEMO-EV-2002", "2026-11-07T10:30:00Z"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-3001", title: "Anesthesia remittance reference", category: "Remittance evidence", claimReference: "DEMO-CLM-1128", disputeId: "demo-03", disputeReference: "DEMO-DSP-2061", source: "Mock remittance catalog", createdAt: "2026-11-06T16:05:00Z", illustrativeFormat: "835 · illustrative reference", status: "Received", verificationRequired: false,
    metadata: { "Sample source": "Mock remittance catalog", "Document attached": "No" }, notes: ["Synthetic remittance reference; no file is available."], serviceLines: ["Anesthesia · line 1"],
    financialRelevance: { label: "Paid amount in sample claim", amount: 3600, currency: "USD", explanation: "Copied from demonstration data only." }, remittance: { batchReference: "DEMO-BATCH-835-030", transactionReference: "DEMO-TRN-835-030-01", adjudicationReference: "DEMO-ADJ-1128-01", reconciliationStatus: "Sample unreconciled", matchingStatus: "Sample matched", billed: 9400, allowed: 3900, paid: 3600, currency: "USD" }, activity: sampleActivity("DEMO-EV-3001", "2026-11-06T16:05:00Z"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-4001", title: "Emergency claim 835 reference", category: "835 records", claimReference: "DEMO-CLM-1201", disputeId: "demo-04", disputeReference: "DEMO-DSP-2070", source: "Mock remittance catalog", createdAt: "2026-11-13T08:40:00Z", illustrativeFormat: "835 · illustrative reference", status: "Pending Review", verificationRequired: true,
    metadata: { "Sample source": "Mock remittance catalog", "EDI payload attached": "No" }, notes: ["Synthetic EDI references only. No remittance processing is available from this view."], serviceLines: ["Emergency facility · line 1"],
    financialRelevance: { label: "Paid amount in sample claim", amount: 5600, currency: "USD", explanation: "Sample claim value; not an evidence-backed recalculation." }, remittance: { batchReference: "DEMO-BATCH-835-040", transactionReference: "DEMO-TRN-835-040-03", adjudicationReference: "DEMO-ADJ-1201-01", reconciliationStatus: "Sample review required", matchingStatus: "Sample matched", billed: 11800, allowed: 6100, paid: 5600, currency: "USD" }, activity: sampleActivity("DEMO-EV-4001", "2026-11-13T08:40:00Z"), previewAvailable: false,
  },
  {
    id: "DEMO-EV-4002", title: "Additional payer policy reference", category: "Other supporting documents", claimReference: "DEMO-CLM-1215", disputeId: "demo-04", disputeReference: "DEMO-DSP-2070", source: "Mock supporting evidence list", createdAt: "2026-11-10T15:00:00Z", illustrativeFormat: "HTML · illustrative reference", status: "Received", verificationRequired: false,
    metadata: { "Reference class": "Payer policy", "Policy content attached": "No" }, notes: ["Contextual reference only. It does not establish a contractual benchmark or eligibility."], serviceLines: ["CT imaging · line 1"],
    financialRelevance: null, remittance: null, activity: sampleActivity("DEMO-EV-4002", "2026-11-10T15:00:00Z"), previewAvailable: false,
  },
];

