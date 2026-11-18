export function shouldAttachA02DevToken(
  method: string | undefined,
  requestUrl: string | undefined
): boolean {
  return (
    method?.toUpperCase() === "POST" &&
    /^\/api\/v1\/provider-preidr\/(?:claim-intakes|dispute-claims)\/[^/]+\/analysis$/.test(
      requestUrl ?? ""
    )
  );
}
