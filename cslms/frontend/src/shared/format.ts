export function relativeTime(iso: string, now: Date = new Date()): string {
  const diff = (new Date(iso).getTime() - now.getTime()) / 1000;
  const abs = Math.abs(diff);
  const unit: [number, string][] = [
    [60, "second"], [3600, "minute"], [86400, "hour"], [604800, "day"], [2629800, "week"], [31557600, "month"],
  ];
  let value = diff;
  let label = "second";
  for (const [limit, name] of unit) {
    if (abs < limit) break;
    label = name;
  }
  const div: Record<string, number> = { second: 1, minute: 60, hour: 3600, day: 86400, week: 604800, month: 2629800 };
  value = Math.round(diff / div[label]);
  return new Intl.RelativeTimeFormat(undefined, { numeric: "auto" }).format(value, label as Intl.RelativeTimeFormatUnit);
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

const ACRONYMS: Record<string, string> = { qa: "QA", ccb: "CCB", sla: "SLA", api: "API", pr: "PR", ci: "CI" };
export function humanize(s: string): string {
  return s.split("_").map((w, i) => ACRONYMS[w] ?? (i === 0 ? w.charAt(0).toUpperCase() + w.slice(1) : w)).join(" ");
}

/** SLA urgency bucket for a due date. */
export function slaTone(due: string | null, now: Date = new Date()): "none" | "ok" | "warn" | "danger" {
  if (!due) return "none";
  const mins = (new Date(due).getTime() - now.getTime()) / 60000;
  if (mins < 0) return "danger";
  if (mins < 60) return "warn";
  return "ok";
}

export const STAGE_TONE: Record<string, string> = {
  Submitted: "badge-info",
  "Under Review": "badge-info",
  "Awaiting Your Response": "badge-warn",
  Scheduled: "badge-info",
  "In Progress": "badge-info",
  "In Testing": "badge-info",
  Released: "badge-ok",
  Closed: "badge-ok",
  Declined: "badge-danger",
  Duplicate: "",
  Reopened: "badge-warn",
};

/** Project-specific staff label for a status (Phase 7.2), falling back to the standard name. */
export function statusName(t: { status_labels?: Record<string, string> }, s: string): string {
  return t.status_labels?.[s] ?? humanize(s);
}
