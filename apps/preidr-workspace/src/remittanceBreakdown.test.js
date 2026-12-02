import assert from "node:assert/strict";
import test from "node:test";
import { adjustmentTotal, minorDecimal, paymentBreakdown } from "./remittanceBreakdown.js";

const money = (amount, currency = "USD") => ({ amount, currency });
const adjustment = (group_code, amount, currency) => ({ item: { group_code, amount: money(amount, currency) } });
const evidence = {
  payer_reported_submitted_charge: money("250.00"),
  payer_paid_amount: money("144.00"),
  patient_responsibility_amount: money("36.00"),
};

test("reconciles adjustments across service lines without counting patient responsibility twice", () => {
  const adjustments = [adjustment("CO", "50.00"), adjustment("CO", "20.00"), adjustment("PR", "36.00")];
  const result = paymentBreakdown(evidence, adjustments, 2, true);
  assert.deepEqual(result.segments.map(({ key, value, percent }) => [key, value, percent]), [
    ["paid", 14400n, 57.6], ["patient", 3600n, 14.4], ["contract", 7000n, 28],
  ]);
  assert.equal(adjustmentTotal(adjustments, "USD", 2), 10600n);
});

test("reports other groups separately and preserves reported zero amounts", () => {
  const result = paymentBreakdown({ ...evidence, payer_paid_amount: money("0.00") }, [adjustment("OA", "214.00")], 2, true);
  assert.deepEqual(result.segments.map(({ key, value }) => [key, value]), [
    ["paid", 0n], ["patient", 3600n], ["contract", 0n], ["other", 21400n],
  ]);
  assert.equal(minorDecimal(-100n, 2), "-1.00");
});

test("does not invent missing, unreconciled, negative or differently denominated amounts", () => {
  assert.match(paymentBreakdown({ ...evidence, patient_responsibility_amount: null }, [], 2, true).reason, /requires billed/);
  assert.match(paymentBreakdown(evidence, [adjustment("CO", "69.99")], 2, true).reason, /do not reconcile/);
  assert.match(paymentBreakdown(evidence, [adjustment("CO", "-70.00")], 2, true).reason, /negative/);
  assert.match(paymentBreakdown(evidence, [adjustment("CO", "70.00", "EUR")], 2, true).reason, /different currency/);
  assert.match(paymentBreakdown({ ...evidence, payer_reported_submitted_charge: money("0") }, [], 2, true).reason, /positive/);
  assert.equal(adjustmentTotal([adjustment("CO", "-70.00")], "USD", 2), -7000n);
});

test("suppresses the chart for inactive or reversed payments", () => {
  assert.match(paymentBreakdown(evidence, [], 2, false).reason, /inactive or reversed/);
  assert.match(paymentBreakdown({ ...evidence, lineage: { event_type: "REVERSAL" } }, [], 2, true).reason, /inactive or reversed/);
});
