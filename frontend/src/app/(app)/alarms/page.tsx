"use client";
import { Suspense, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { ChevronRight } from "lucide-react";
import { AlarmDetailSheet } from "@/components/alarm-detail";
import { PriorityBadge, StateBadge } from "@/components/priority";
import { Card } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { fmtDuration, fmtTime, fmtValue } from "@/lib/format";
import { PRIORITY_ORDER, useLive } from "@/lib/live";
import type { Alarm } from "@/lib/types";
import { cn } from "@/lib/utils";

const STATES = [
  { value: "standing", label: "All standing" },
  { value: "active_unacked", label: "Active Unacked" },
  { value: "active_acked", label: "Active Acked" },
  { value: "cleared_unacked", label: "Cleared Unacked" },
  { value: "shelved", label: "Shelved" },
];

const ROW_ACCENT = { 1: "border-l-p1", 2: "border-l-p2", 3: "border-l-p3", 4: "border-l-p4" } as const;

function useNow(ms = 1000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

function AlarmsView() {
  const alarms = useLive((s) => s.alarms);
  const status = useLive((s) => s.status);
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const now = useNow();

  const [prios, setPrios] = useState<string[]>([]);
  const [state, setState] = useState("standing");
  const [area, setArea] = useState("all");
  const [unackedOnly, setUnackedOnly] = useState(false);
  const tag = params.get("tag");

  const areas = useMemo(() => Array.from(new Set(Object.values(alarms).map((a) => a.area))).sort(), [alarms]);

  const rows = useMemo(() => {
    let list = Object.values(alarms).filter((a) => a.state !== "normal");
    if (prios.length) list = list.filter((a) => prios.includes(String(a.priority)));
    if (state !== "standing") list = list.filter((a) => a.state === state);
    if (area !== "all") list = list.filter((a) => a.area === area);
    if (unackedOnly) list = list.filter((a) => a.state === "active_unacked" || a.state === "cleared_unacked");
    return list.sort(PRIORITY_ORDER);
  }, [alarms, prios, state, area, unackedOnly]);

  const open = (a: Alarm) => router.push(`${pathname}?tag=${encodeURIComponent(a.tag)}`, { scroll: false });
  const close = () => router.push(pathname, { scroll: false });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-xl font-normal">Alarm queue</h1>
          <p className="text-xs text-muted-foreground tabular" aria-live="polite">
            {rows.length} standing {rows.length === 1 ? "alarm" : "alarms"} · sorted by priority, then age
          </p>
        </div>
      </div>

      {/* Filters: one row, wraps on phones */}
      <Card className="flex flex-wrap items-end gap-3 px-3 py-2.5" role="group" aria-label="Filters">
        <div className="grid gap-1">
          <Label id="prio-label">Priority</Label>
          <ToggleGroup type="multiple" value={prios} onValueChange={setPrios} aria-labelledby="prio-label">
            {["1", "2", "3", "4"].map((p) => (
              <ToggleGroupItem key={p} value={p} aria-label={`Priority ${p}`}>
                P{p}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        </div>
        <div className="grid min-w-40 gap-1">
          <Label htmlFor="state-filter">State</Label>
          <Select value={state} onValueChange={setState}>
            <SelectTrigger id="state-filter" className="h-8">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {STATES.map((s) => (
                <SelectItem key={s.value} value={s.value}>
                  {s.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="grid min-w-44 gap-1">
          <Label htmlFor="area-filter">Area</Label>
          <Select value={area} onValueChange={setArea}>
            <SelectTrigger id="area-filter" className="h-8">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All areas</SelectItem>
              {areas.map((a) => (
                <SelectItem key={a} value={a}>
                  {a}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <label className="flex h-8 items-center gap-2 text-sm">
          <Switch checked={unackedOnly} onCheckedChange={setUnackedOnly} aria-label="Unacknowledged only" />
          Unacked only
        </label>
      </Card>

      {status !== "live" && Object.keys(alarms).length === 0 ? (
        <Card className="p-6 text-sm text-muted-foreground">Connecting to live alarm stream…</Card>
      ) : rows.length === 0 ? (
        <Card className="p-6 text-sm text-muted-foreground" data-testid="queue-empty">
          No alarms match these filters. The plant is running normally.
        </Card>
      ) : (
        <>
          {/* Desktop: dense table */}
          <Card className="hidden overflow-hidden md:block">
            <Table data-testid="alarm-table">
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead className="w-28">Priority</TableHead>
                  <TableHead className="w-24">Time</TableHead>
                  <TableHead>Description</TableHead>
                  <TableHead className="w-40">Area</TableHead>
                  <TableHead className="w-28 text-right">Value</TableHead>
                  <TableHead className="w-36">State</TableHead>
                  <TableHead className="w-20 text-right">Age</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((a) => (
                  <TableRow
                    key={a.tag}
                    data-testid="alarm-row"
                    data-tag={a.tag}
                    data-state={a.state}
                    tabIndex={0}
                    onClick={() => open(a)}
                    onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && open(a)}
                    className={cn("cursor-pointer border-l-4 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring", ROW_ACCENT[a.priority], a.state === "shelved" && "text-muted-foreground")}
                    aria-label={`${a.priority_label} ${a.description}, ${a.state_label}`}
                  >
                    <TableCell>
                      <PriorityBadge priority={a.priority} blink={a.state === "active_unacked"} />
                    </TableCell>
                    <TableCell className="font-mono text-xs">{fmtTime(a.active_since)}</TableCell>
                    <TableCell>
                      <div className={cn(a.state.endsWith("unacked") && "font-semibold")}>{a.description}</div>
                      <div className="font-mono text-[11px] text-muted-foreground">{a.tag}</div>
                    </TableCell>
                    <TableCell className="text-xs">{a.area}</TableCell>
                    <TableCell className="text-right font-mono">{fmtValue(a.value, a.units, a.condition === "discrete")}</TableCell>
                    <TableCell>
                      <StateBadge state={a.state} label={a.state_label} />
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs">{fmtDuration(a.active_since, now)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Card>

          {/* Phone: stacked rows with 56px+ tap targets */}
          <ul className="divide-y overflow-hidden rounded-sm border bg-card md:hidden" data-testid="alarm-list">
            {rows.map((a) => (
              <li key={a.tag}>
                <button
                  data-testid="alarm-row"
                  data-tag={a.tag}
                  data-state={a.state}
                  onClick={() => open(a)}
                  className={cn("flex min-h-16 w-full items-center gap-3 border-l-4 px-3 py-2.5 text-left focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring active:bg-muted", ROW_ACCENT[a.priority])}
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex items-center gap-2">
                      <PriorityBadge priority={a.priority} compact blink={a.state === "active_unacked"} />
                      <StateBadge state={a.state} label={a.state_label} />
                      <span className="ml-auto font-mono text-xs text-muted-foreground tabular">{fmtDuration(a.active_since, now)}</span>
                    </div>
                    <div className={cn("truncate text-sm", a.state.endsWith("unacked") && "font-semibold")}>{a.description}</div>
                    <div className="flex justify-between gap-2 text-xs text-muted-foreground">
                      <span className="truncate">{a.area}</span>
                      <span className="font-mono tabular">{fmtValue(a.value, a.units, a.condition === "discrete")}</span>
                    </div>
                  </div>
                  <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      <AlarmDetailSheet tag={tag} onClose={close} />
    </div>
  );
}

export default function AlarmsPage() {
  return (
    <Suspense>
      <AlarmsView />
    </Suspense>
  );
}
