"use client";
/**
 * Persistent Active Alarms banner. Shows unacknowledged counts per priority and the
 * most urgent unacked alarm. When a new alarm is annunciated, the banner flashes
 * three times (1 Hz, honours reduced-motion) and the text is announced via role=alert.
 */
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { BellRing, CheckCircle2, X } from "lucide-react";
import { dismissFlash, PRIORITY_ORDER, useLive } from "@/lib/live";
import { cn } from "@/lib/utils";
import { PriorityBadge, PriorityShape } from "./priority";

const BG = { 1: "bg-p1 text-p1-foreground", 2: "bg-p2 text-p2-foreground", 3: "bg-p3 text-p3-foreground", 4: "bg-p4 text-p4-foreground" } as const;

export function AlarmBanner() {
  const alarms = useLive((s) => s.alarms);
  const flash = useLive((s) => s.flash);
  const [flashing, setFlashing] = useState(false);

  const unacked = useMemo(
    () => Object.values(alarms).filter((a) => a.state === "active_unacked" || a.state === "cleared_unacked").sort(PRIORITY_ORDER),
    [alarms]
  );
  const counts = useMemo(() => {
    const c = { 1: 0, 2: 0, 3: 0, 4: 0 } as Record<1 | 2 | 3 | 4, number>;
    unacked.forEach((a) => (c[a.priority] += 1));
    return c;
  }, [unacked]);

  useEffect(() => {
    if (!flash) return;
    setFlashing(true);
    const t = setTimeout(() => setFlashing(false), 3000);
    return () => clearTimeout(t);
  }, [flash]);

  const top = unacked[0];

  if (!top) {
    return (
      <div className="flex h-10 items-center gap-2 border-b bg-card px-4 text-sm text-muted-foreground" data-testid="alarm-banner" data-state="clear">
        <CheckCircle2 className="size-4 text-ok" aria-hidden />
        No unacknowledged alarms
      </div>
    );
  }

  return (
    <div
      data-testid="alarm-banner"
      data-state="unacked"
      className={cn("flex min-h-10 items-center gap-3 border-b px-4 py-1.5 text-sm", BG[top.priority], flashing && "unack-blink")}
    >
      <BellRing className="size-4 shrink-0" aria-hidden />
      <Link href={`/alarms?tag=${encodeURIComponent(top.tag)}`} className="min-w-0 flex-1 truncate font-medium underline-offset-2 hover:underline">
        <span className="sr-only">Most urgent unacknowledged alarm: </span>
        P{top.priority} · {top.description}
      </Link>
      <div className="hidden items-center gap-1.5 sm:flex" aria-label="Unacknowledged alarms by priority">
        {([1, 2, 3, 4] as const).map((p) =>
          counts[p] ? (
            <span key={p} className="inline-flex items-center gap-1 rounded-sm bg-black/20 px-1.5 py-0.5 text-xs tabular">
              P{p} {counts[p]}
            </span>
          ) : null
        )}
      </div>
      <span className="text-xs tabular sm:hidden">{unacked.length} unacked</span>
      {flash && (
        <div role="alert" className="sr-only">
          New priority {flash.priority} alarm: {flash.description}
        </div>
      )}
      {flash && (
        <button onClick={dismissFlash} className="rounded-sm p-1 hover:bg-black/15 focus-visible:outline-2 focus-visible:outline-current" aria-label="Dismiss new-alarm flash">
          <X className="size-4" />
        </button>
      )}
    </div>
  );
}

export function PriorityLegend() {
  return (
    <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
      {([1, 2, 3, 4] as const).map((p) => (
        <span key={p} className="inline-flex items-center gap-1">
          <PriorityShape priority={p} /> <PriorityBadge priority={p} compact />
        </span>
      ))}
    </div>
  );
}
