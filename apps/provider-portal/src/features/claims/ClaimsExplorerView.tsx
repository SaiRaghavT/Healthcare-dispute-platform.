import { NewClaimView } from "./NewClaimView";

export function ClaimsExplorerView({
  canAnalyze, permissions, disputeId, onOpenDisputeClaim,
}: {
  canAnalyze: boolean;
  permissions: readonly string[];
  disputeId?: string | null;
  onOpenDisputeClaim: (claimId: string, disputeId: string) => void;
}) {
  return (
    <div className="space-y-5">
      <h1 className="text-xl font-bold text-[#16325b]">Claims Explorer</h1>
      <NewClaimView
        canAnalyze={canAnalyze}
        permissions={permissions}
        disputeId={disputeId}
        onOpenDisputeClaim={onOpenDisputeClaim}
      />
    </div>
  );
}
