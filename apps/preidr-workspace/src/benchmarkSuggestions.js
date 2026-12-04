const unique = (values) => {
  const distinct = [...new Set(values.filter(Boolean))];
  return distinct.length === 1 ? distinct[0] : "";
};

const dateText = /\b(?:\d{4}-\d{2}-\d{2}|(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})\b/gi;

function explicitDate(text) {
  const value = unique(text.match(dateText) || []);
  if (!value) return "";
  const day = new Date(value.length === 10 ? value + "T00:00:00Z" : value + " UTC");
  if (Number.isNaN(day.getTime())) return "";
  const iso = day.toISOString().slice(0, 10);
  const expectedDay = Number(value.length === 10 ? value.slice(-2) : value.match(/\d+(?=,)/)?.[0]);
  return day.getUTCDate() === expectedDay ? iso : "";
}

export function benchmarkSuggestions(candidate, documentRun) {
  // A wider excerpt can provide context only when the reviewed passage and
  // the additional terms are on the same single-page source.
  const preview = candidate.page_number === 1 && documentRun?.page_count === 1
    ? documentRun.ocr_preview || "" : "";
  const lines = [...new Set((preview || candidate.source_text).split(/\r?\n/).map((line) => line.trim()))];
  const amounts = candidate.source_text.match(/(?<![\w$−-])\$\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?(?![\w%]|[.,]\d)/g) || [];
  const amount = unique(amounts.map((value) => value.replace(/[$,\s]/g, "")));
  const passage = candidate.source_text.replace(/\s+/g, " ");
  const modifier = unique([...passage.matchAll(/\b(?:CPT|HCPCS)\s+[A-Z0-9]{5}\s*(?:\|\s*)?modifier\s+([A-Z0-9]{2})(?![A-Z0-9])/gi)]
    .map((match) => match[1].toUpperCase()));
  const rateLines = lines.filter((line) => amount && passage.includes(line.replace(/\s+/g, " ")) &&
    amounts.some((value) => line.includes(value)));
  const currencyLine = lines.find((line) => /^currency\s*:\s*USD\b/i.test(line));
  const currency = currencyLine || (rateLines.length > 0 && rateLines.every((line) => /\bUSD\b/.test(line))) || amounts.length > 0 ? "USD" : "";
  const dateLines = lines.filter((line) => /^(?:effective|start|end|expiration|termination)\s+(?:date|period)\s*:/i.test(line));
  const periodLine = lines.find((line) => /^effective\s+period\s*:/i.test(line));
  const periodMatches = periodLine ? (periodLine.match(dateText) || []) : [];
  const effectiveFrom = unique(dateLines.map((line) => explicitDate(line.match(/(?:effective|start)\s+date\s*:\s*([^.;]+)/i)?.[1] || "")))
    || (periodMatches[0] ? explicitDate(periodMatches[0]) : "");
  const effectiveTo = unique(dateLines.map((line) => explicitDate(line.match(/(?:end|expiration|termination)\s+date\s*:\s*([^.;]+)/i)?.[1] || "")))
    || (periodMatches[1] ? explicitDate(periodMatches[1]) : "");
  const title = lines.find((line) => /\b(?:provider contract|payer contract|contract amendment)\b/i.test(line) &&
    !line.includes(":") && line.length < 100);
  const sourceType = title?.match(/\b(provider contract|payer contract|contract amendment)\b/i)?.[1].toUpperCase().replaceAll(" ", "_") || "PAYER_CONTRACT";
  return {
    amount,
    modifier,
    currency,
    effectiveFrom,
    effectiveTo: effectiveFrom && effectiveTo < effectiveFrom ? "" : effectiveTo,
    sourceType,
    supportingLines: [...new Set([title, ...dateLines, ...lines.filter((line) => /^amount basis\s*:/i.test(line)), ...rateLines])]
      .filter((line) => line && !candidate.source_text.includes(line)),
  };
}
