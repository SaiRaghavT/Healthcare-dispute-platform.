import { AlertCircle, RefreshCw } from "lucide-react";

function extractApiStatus(error: unknown): number | null {
  if (
    error instanceof Error &&
    error.name === "ApiError" &&
    "status" in error &&
    typeof (error as { status?: unknown }).status === "number"
  ) {
    return (error as { status: number }).status;
  }
  return null;
}

export function ErrorBanner({
  error,
  title = "Unable to complete request",
  onRetry,
  showHttpCode = false,
  developerMode = false,
}: {
  error: unknown;
  title?: string;
  onRetry?: () => void;
  showHttpCode?: boolean;
  developerMode?: boolean;
}) {
  if (!error) return null;

  const apiStatus = extractApiStatus(error);
  const rawMessage = error instanceof Error ? error.message : String(error);
  const message =
    developerMode || apiStatus === null
      ? rawMessage
      : apiStatus === 401
      ? "Your sign-in is no longer valid. Sign in again and retry."
      : apiStatus === 403
      ? "You do not have permission to perform this action. Contact an administrator if access is needed."
      : apiStatus >= 500
      ? "The service could not complete this request. Try again later; contact support if the problem continues."
      : rawMessage;

  return (
    <div
      role="alert"
      className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900"
    >
      <div className="flex min-w-0 flex-1 items-start gap-2.5">
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
        <div className="min-w-0 flex-1">
          <div className="font-semibold">
            {title}
            {showHttpCode && apiStatus !== null && apiStatus > 0
              ? ` (HTTP ${apiStatus})`
              : ""}
          </div>
          <p className="mt-0.5 break-words text-xs text-rose-800">{message}</p>
        </div>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex items-center gap-1 rounded-md border border-rose-300 bg-white px-2.5 py-1 text-xs font-medium text-rose-800 hover:bg-rose-100"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Retry
        </button>
      )}
    </div>
  );
}
