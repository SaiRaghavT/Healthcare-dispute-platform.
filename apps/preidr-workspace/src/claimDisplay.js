const DEMO_CLAIM_PATTERN = /^DEMO-SYNTHETIC-GOLDEN-(\d+)$/i;

export function demoClaimSearch(value) {
  const match = /^MHC5-CLM-(\d{6,})$/i.exec(value);
  return match ? `DEMO-SYNTHETIC-GOLDEN-${match[1].replace(/^0+(?=\d)/, "").padStart(3, "0")}` : null;
}

/**
 * Format internal demo/synthetic claim identifiers as realistic facility claim IDs
 * without mutating immutable canonical database records.
 */
export function formatClaimId(value) {
  if (!value) return value;
  const match = String(value).match(DEMO_CLAIM_PATTERN);
  if (match) {
    return `MHC5-CLM-${match[1].padStart(6, "0")}`;
  }
  return value;
}

export function formatPayerRef(value) {
  if (!value) return value;
  return String(value)
    .replace(/DEMOGOLDEN[-_]?/gi, "")
    .replace(/DEMO[-_]?SYNTHETIC[-_]?GOLDEN[-_]?/gi, "")
    .replace(/--+/g, "-");
}

export function formatDocName(value) {
  if (!value) return value;
  return String(value).replace(
    /DEMO[_-]SYNTHETIC[_-]GOLDEN[_-](\d+)[_-]?/gi,
    (_, num) => `MHC5-CLM-${String(num).padStart(6, "0")}-`
  );
}
