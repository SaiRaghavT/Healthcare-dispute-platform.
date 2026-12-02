// Use exact minor units for reconciliation. Percentages are presentation only.
function minorUnits(value, currency, digits) {
  if (!currency || !value || value.currency !== currency || value.amount == null) return null;
  const parts = /^(-?)(\d+)(?:\.(\d+))?$/.exec(String(value.amount));
  if (!parts) return null;
  const [, sign, whole, fraction = ""] = parts;
  if (/[1-9]/.test(fraction.slice(digits))) return null;
  return BigInt(sign + whole + fraction.slice(0, digits).padEnd(digits, "0"));
}

export function adjustmentTotal(adjustments, currency, digits) {
  let total = 0n;
  for (const { item } of adjustments) {
    const amount = minorUnits(item.amount, currency, digits);
    if (amount === null) return null;
    total += amount;
  }
  return total;
}

export function minorDecimal(value, digits) {
  const sign = value < 0 ? "-" : "";
  const absolute = (value < 0 ? -value : value).toString().padStart(digits + 1, "0");
  return sign + (digits ? absolute.slice(0, -digits) + "." + absolute.slice(-digits) : absolute);
}

export function remittanceSummary(evidence, digits, active) {
  const entries = [
    { key: "billed", label: "Billed", value: evidence.payer_reported_submitted_charge },
    { key: "allowed", label: "Allowed", value: evidence.payer_reported_allowed_amount },
    { key: "paid", label: "Paid", value: evidence.payer_paid_amount },
    { key: "patient", label: "Patient responsibility (remittance)", value: evidence.patient_responsibility_amount },
  ];
  const currency = entries[0].value?.currency;
  const [billed, allowed, paid, patient] = entries.map(({ value }) => minorUnits(value, currency, digits));
  const chartable = active && evidence.lineage?.event_type !== "REVERSAL";
  const percent = (value, total) => Number(value * 10000n / total) / 100;
  const rows = entries.map((entry, index) => {
    const value = [billed, allowed, paid, patient][index];
    return { ...entry, width: chartable && billed > 0n && value !== null && value >= 0n && value <= billed
      ? percent(value, billed) : null };
  });
  const split = chartable && allowed > 0n && paid !== null && patient !== null
    && paid >= 0n && patient >= 0n && paid + patient === allowed
    ? [paid, patient].map((value, index) => ({ ...entries[index + 2], width: percent(value, allowed) }))
    : null;
  return { rows, split };
}

export function paymentBreakdown(evidence, adjustments, digits, active) {
  if (!active || evidence.lineage?.event_type === "REVERSAL") {
    return { reason: "A payment breakdown is unavailable for inactive or reversed remittance." };
  }
  const currency = evidence.payer_reported_submitted_charge?.currency;
  const billed = minorUnits(evidence.payer_reported_submitted_charge, currency, digits);
  const paid = minorUnits(evidence.payer_paid_amount, currency, digits);
  const patient = minorUnits(evidence.patient_responsibility_amount, currency, digits);
  if ([billed, paid, patient].includes(null)) {
    return { reason: "A breakdown requires billed, paid, and patient amounts in the same currency." };
  }
  if (billed <= 0n || paid < 0n || patient < 0n) {
    return { reason: "The reported amounts cannot be shown in a positive payment breakdown." };
  }
  let contractual = 0n, other = 0n, patientAdjustments = 0n;
  let hasPatientAdjustments = false;
  for (const { item } of adjustments) {
    const amount = minorUnits(item.amount, currency, digits);
    if (amount === null || amount < 0n || !item.group_code) {
      return { reason: "Some adjustments are missing, negative, or in a different currency. Review the reported adjustments below." };
    }
    if (item.group_code === "CO") contractual += amount;
    else if (item.group_code === "PR") { patientAdjustments += amount; hasPatientAdjustments = true; }
    else other += amount;
  }
  if ((hasPatientAdjustments && patientAdjustments !== patient) || paid + patient + contractual + other !== billed) {
    return { reason: "The reported payment, patient responsibility, and adjustments do not reconcile to billed charges." };
  }
  return { segments: [
    { key: "paid", label: "Payer paid", value: paid },
    { key: "patient", label: "Patient responsibility", value: patient },
    { key: "contract", label: "Contractual adjustment", value: contractual },
    { key: "other", label: "Other adjustments", value: other },
  ].filter(({ key, value }) => key !== "other" || value > 0n).map((segment) => ({
    ...segment, percent: Number((segment.value * 1000n + billed / 2n) / billed) / 10,
    width: Number(segment.value * 1000000n / billed) / 10000,
  })) };
}
