import React from "react";

const content = {
  intake: {
    purpose: "Open a claim to review its billed amounts, payer remittance, and supporting documents.",
    views: [
      ["Claim overview", "Check intake validation and run Claim Analysis."],
      ["Remittance", "Review the payer’s reported amounts and adjustments."],
    ],
  },
  variance: {
    purpose: "Review whether the payer’s allowed amount matches the verified contract and understand its adjustments.",
    views: [
      ["Contract & Pricing", "Find the applicable rate and inspect its source."],
      ["Payment Variance", "Check for potential underpayment and review the payer?s adjustment reasons."],
    ],
  },
  pathway: {
    purpose: "Determine which pathway applies and what evidence still needs review.",
    views: [
      ["Eligibility", "Review the known facts and fill in any gaps before running the eligibility check."],
      ["Deadlines", "Review the triggering receipt evidence and calculate applicable dates."],
      ["Evidence Readiness", "Find supporting documents and identify what’s missing."],
    ],
  },
  financials: {
    purpose: "Open a claim’s financial and negotiation planning workspace.",
    views: [
      ["Financial review", "Use the saved claim analysis and underpayment findings as the financial inputs."],
      ["Strategy", "Review batching, payer context, and negotiation options when available."],
    ],
  },
  idr: {
    purpose: "Open the claim’s IDR preparation workspace after reviewing the pathway and supporting evidence.",
    views: [
      ["Package preparation", "Review the upstream evidence and assessments that support the package."],
      ["Handoff", "A signed package can be handed to Provider CRM for formal submission."],
    ],
  },
};

export default function StagePage({ stage, title, canChooseClaim, onChooseClaim }) {
  const { purpose, views } = content[stage];
  return <section className="stage-landing" aria-labelledby="workspace-title">
    <header className="queue-panel stage-landing-header">
      <div>
        <h1 id="workspace-title" tabIndex={-1}>{title}</h1>
        <p>{purpose}</p>
      </div>
      {canChooseClaim && <button className="primary-action stage-choose-claim" type="button" onClick={onChooseClaim}>Choose a claim</button>}
    </header>
    <div className="stage-landing-views">
      {views.map(([name, description]) => <section key={name} className="queue-panel">
        <h2>{name}</h2>
        <p>{description}</p>
      </section>)}
    </div>
  </section>;
}
