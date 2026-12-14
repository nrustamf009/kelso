import type { ScheduleEntry } from "./types.ts";

/** The talk to preselect: the one running now (with 10 min slack), else the next one today, else none. */
export function pickTalk(schedule: ScheduleEntry[], now: Date, slackMinutes = 10): ScheduleEntry | null {
  const t = now.getTime();
  const slack = slackMinutes * 60_000;
  const running = schedule.find((e) => Date.parse(e.start) - slack <= t && t <= Date.parse(e.end));
  if (running) return running;
  const upcoming = schedule
    .filter((e) => Date.parse(e.start) > t && Date.parse(e.start) - t < 12 * 3600_000)
    .sort((a, b) => Date.parse(a.start) - Date.parse(b.start));
  return upcoming[0] ?? null;
}

export function formatTalk(e: ScheduleEntry, timeZone: string): string {
  const when = new Date(e.start).toLocaleString("en-CA", {
    weekday: "short", hour: "2-digit", minute: "2-digit", timeZone,
  });
  return `${when} · ${e.title}${e.speakers.length ? ` — ${e.speakers.join(", ")}` : ""}`;
}
