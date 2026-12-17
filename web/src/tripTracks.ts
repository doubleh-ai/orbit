// UI only. "all" is a valid username. Send no filter for the overview.
export const ALL_TRACKS = "*";

export function needsTravelerReview(key: string) {
  return /^待确认_[0-9a-f]{16}$/.test(key);
}

// History and receipts may have only the stored key, without a current roster.
// Never show the internal marker or infer an account from a similar spelling.
export function travelerName(key: string, t: (label: string) => string, fallback = key) {
  if (needsTravelerReview(key)) return t("tripPendingTraveler");
  if (/^已移除_[0-9a-f]{16}$/.test(key)) return t("tripFormerTraveler");
  return fallback;
}
