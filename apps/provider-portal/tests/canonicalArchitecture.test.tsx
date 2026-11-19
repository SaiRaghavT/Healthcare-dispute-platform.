import assert from "node:assert/strict";
import test from "node:test";
import { parseExternalClaimFile, encodeExternalClaimEnvelope } from "../src/services/canonicalClaimContract";

test("FHIR file import preserves existing claim identity and source amounts", () => {
  const resource = { resourceType: "Claim", id: "EHR-CLAIM-1", total: { value: "125.00", currency: "USD" } };
  assert.equal(JSON.stringify(parseExternalClaimFile(JSON.stringify(resource))), JSON.stringify(resource));
});

test("file import rejects bundles, arbitrary JSON and malformed files", () => {
  for (const value of ["{", "[]", "null", '{"resourceType":"Bundle"}', '{"resourceType":"Claim","id":""}']) {
    let rejected = false;
    try { parseExternalClaimFile(value); } catch { rejected = true; }
    assert.equal(rejected, true);
  }
});

test("FHIR transport preserves original decimal tokens and whitespace", () => {
  const original = '{ "resourceType":"Claim", "id":"SYNTHETIC", "total":{"value":0.123456789123456789,"currency":"USD"} }';
  const body = encodeExternalClaimEnvelope('SYNTHETIC"SOURCE', original);
  assert.ok(body.includes(original));
  assert.equal(JSON.parse(body).source_system, 'SYNTHETIC"SOURCE');
  assert.ok(body.includes("0.123456789123456789"));
});

