export async function openContractSource(request, documentId) {
  const sourceWindow = window.open("about:blank", "_blank");
  if (!sourceWindow) throw new Error("Allow pop-ups to open the contract source.");
  sourceWindow.opener = null;
  try {
    const source = await request("/document-intelligence/preview/" + documentId, { asBlob: true });
    if (sourceWindow.closed) return;
    const url = URL.createObjectURL(source);
    sourceWindow.location.replace(url);
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (error) {
    sourceWindow.close();
    throw error;
  }
}
