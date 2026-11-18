import type { A02PipelineResult } from "../types/providerPreidr";

export interface CanonicalClaimRecord {
  canonical_claim_id: string;
  intake_id: string;
  provider_organization_id: string;
  source_system: string;
  source_claim_id: string;
  registered_at: string;
  claim: Record<string, unknown>;
  registration_version?: number;
  resource_version?: string | null;
  supersedes_canonical_claim_id?: string | null;
}
export interface CanonicalAnalysisRecord {
  analysis_id: string;
  analysis_version: number;
  analysis_status?: string;
  source_type: "CANONICAL_CLAIM";
  source_snapshot_hash: string;
  financial: A02PipelineResult["financial"];
  consistency: A02PipelineResult["consistency"];
  limitations: string[];
}
export function parseExternalClaimFile(text: string): unknown {
  const parsed: unknown = JSON.parse(text);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) ||
      !("resourceType" in parsed) || parsed.resourceType !== "Claim" ||
      !("id" in parsed) || typeof parsed.id !== "string" || !parsed.id.trim()) {
    throw new Error("Choose a JSON file containing a FHIR Claim resource with a claim ID.");
  }
  return parsed;
}

export function encodeExternalClaimEnvelope(sourceSystem: string, originalText: string): string {
  parseExternalClaimFile(originalText);
  // Embed the validated JSON text directly: parsing/re-stringifying decimals in
  // JavaScript would lose source precision before the backend can preserve it.
  return '{"source_system":' + JSON.stringify(sourceSystem) + ',"claim":' + originalText + '}';
}
