from collections import Counter
from decimal import Decimal


class ClaimIntakeAgent:
    agent_id = "CL-01"

    def run(self, payload: dict) -> dict:
        lines = payload.get("lines", [])
        line_ids = [line.get("line_id") for line in lines]
        errors = []
        if len(line_ids) != len(set(line_ids)):
            errors.append("Claim line IDs must be unique.")
        for index, line in enumerate(lines, start=1):
            if not line.get("procedure_code", "").strip():
                errors.append(f"Line {index} requires a procedure code.")
        total = sum((Decimal(str(line["billed_amount"])) for line in lines), Decimal("0"))
        return {
            "agent_id": self.agent_id,
            "status": "FAILED" if errors else "VALIDATED",
            "validation_errors": errors,
            "line_count": len(lines),
            "total_billed": total.quantize(Decimal("0.01")),
            "requires_adjudication": not errors,
        }


claim_intake_agent = ClaimIntakeAgent()
