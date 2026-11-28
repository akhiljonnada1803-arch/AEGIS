/** #6 — Format ISO timestamp to human-readable locale string */
const DTF = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "Asia/Kolkata",
});

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return DTF.format(new Date(iso));
  } catch {
    return iso;
  }
}

export function fmtAge(iso: string | null | undefined): string {
  if (!iso) return "never";
  const sec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (sec < 60) return `${sec}s ago`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ago`;
  return `${Math.floor(sec / 3600)}h ago`;
}
