import React, { useState } from "react";
import ClaimBatching from "./ClaimBatching.jsx";
import ClaimFinancialConsolidation from "./ClaimFinancialConsolidation.jsx";
import ClaimNegotiationStrategy from "./ClaimNegotiationStrategy.jsx";
import ClaimPayerIntelligence from "./ClaimPayerIntelligence.jsx";

const tabs = ["Batching", "Consolidated Financials", "Strategy & BATNA", "Payer Intelligence"];

export default function ClaimFinancialsStrategy({ claim, analysis, organizationId, payer, request }) {
  const [tab, setTab] = useState(tabs[0]);

  return <div>
    <nav className="claim-tabs" aria-label="Financials and strategy">
      {tabs.map((name) => (
        <button key={name} type="button" aria-pressed={name === tab} onClick={() => setTab(name)}>
          {name}
        </button>
      ))}
    </nav>

    {tab === tabs[0] && <ClaimBatching claim={claim} organizationId={organizationId} payer={payer} request={request} />}
    {tab === tabs[1] && <ClaimFinancialConsolidation claim={claim} analysis={analysis} organizationId={organizationId} request={request} />}
    {tab === tabs[2] && <ClaimNegotiationStrategy claim={claim} analysis={analysis} organizationId={organizationId} payer={payer} request={request} />}
    {tab === tabs[3] && <ClaimPayerIntelligence claim={claim} organizationId={organizationId} payer={payer} request={request} />}
  </div>;
}
