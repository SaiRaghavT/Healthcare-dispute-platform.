from decimal import Decimal


class ClaimAdjudicationAgent:
    """Apply explicit per-line payer decisions; no benefit rules are invented."""

    agent_id = "CL-02"

    def run(self, claim: dict, payload: dict) -> dict:
        lines = {line["line_id"]: line for line in claim["lines"]}
        decisions = payload.get("decisions", [])
        errors = []
        ids = [decision.get("line_id") for decision in decisions]
        if len(ids) != len(set(ids)):
            errors.append("Adjudication line IDs must be unique.")
        if set(ids) != set(lines):
            errors.append("Adjudication decisions must cover every submitted claim line exactly once.")
        output = []
        total_allowed = Decimal("0")
        total_member = Decimal("0")
        total_paid = Decimal("0")
        for decision in decisions:
            line = lines.get(decision.get("line_id"))
            if line is None:
                continue
            billed = Decimal(str(line["billed_amount"]))
            allowed = Decimal(str(decision["allowed_amount"]))
            member = Decimal(str(decision["member_responsibility"]))
            denial_code = (decision.get("denial_code") or "").strip()
            if allowed > billed:
                errors.append(f"Allowed amount exceeds billed amount on line {line['line_id']}.")
            if member > allowed:
                errors.append(f"Member responsibility exceeds allowed amount on line {line['line_id']}.")
            if not decision["covered"] and (allowed != 0 or member != 0 or not denial_code):
                errors.append(f"Non-covered line {line['line_id']} requires zero allowed/member amounts and a denial code.")
            payer = max(allowed - member, Decimal("0"))
            total_allowed += allowed
            total_member += member
            total_paid += payer
            output.append({**decision, "payer_amount": payer.quantize(Decimal("0.01"))})
        return {
            "agent_id": self.agent_id,
            "status": "FAILED" if errors else "ADJUDICATED",
            "validation_errors": errors,
            "line_decisions": output,
            "total_allowed": total_allowed.quantize(Decimal("0.01")),
            "member_responsibility": total_member.quantize(Decimal("0.01")),
            "payer_amount": total_paid.quantize(Decimal("0.01")),
            "payment_calculation": "sum(allowed_amount - member_responsibility)",
            "reviewer_note": payload.get("reviewer_note"),
        }


claim_adjudication_agent = ClaimAdjudicationAgent()
