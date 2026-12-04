from decimal import Decimal
from uuid import uuid4


class PaymentRemittanceAgent:
    """Create a simulated payment and remittance record; never transfers funds."""

    agent_id = "CL-03"

    def run(self, claim: dict, adjudication: dict) -> dict:
        amount = Decimal(str(adjudication["payer_amount"])).quantize(Decimal("0.01"))
        reference = f"SIM-{uuid4().hex[:16].upper()}"
        remittance = {
            "format": "SIMULATED_835_SUMMARY",
            "claim_number": claim["claim_number"],
            "payment_reference": reference,
            "payment_amount": f"{amount:.2f}",
            "line_adjustments": [
                {
                    "line_id": item["line_id"],
                    "allowed_amount": f"{Decimal(str(item['allowed_amount'])):.2f}",
                    "member_responsibility": f"{Decimal(str(item['member_responsibility'])):.2f}",
                    "payer_amount": f"{Decimal(str(item['payer_amount'])):.2f}",
                    "denial_code": item.get("denial_code"),
                }
                for item in adjudication["line_decisions"]
            ],
            "simulation_only": True,
        }
        return {
            "agent_id": self.agent_id,
            "status": "REMITTANCE_GENERATED",
            "payment_status": "SIMULATED",
            "payment_reference": reference,
            "payment_amount": amount,
            "remittance": remittance,
        }


payment_remittance_agent = PaymentRemittanceAgent()
