"use client";
/**
 * Simulated HMI overview (ISA-101 style): equipment is drawn in neutral grays while
 * normal; only an alarm brings colour (priority border + badge). Bad-quality values are
 * shown hatched with "?" so stale data is never mistaken for live data.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { FlaskConical, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/components/auth-provider";
import { PriorityLegend } from "@/components/alarm-banner";
import { PriorityBadge } from "@/components/priority";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api } from "@/lib/api";
import { fmtValue } from "@/lib/format";
import { PRIORITY_ORDER, useLive } from "@/lib/live";
import type { Alarm, PointMeta } from "@/lib/types";
import { cn } from "@/lib/utils";

const BORDER = { 1: "border-p1", 2: "border-p2", 3: "border-p3", 4: "border-p4" } as const;

interface Fault {
  id: string;
  type: string;
  target: string;
}
interface FaultType {
  type: string;
  description: string;
  targets: string[];
}

function useAssetAlarms() {
  const alarms = useLive((s) => s.alarms);
  return useMemo(() => {
    const by: Record<string, Alarm[]> = {};
    Object.values(alarms)
      .filter((a) => a.state !== "normal")
      .sort(PRIORITY_ORDER)
      .forEach((a) => (by[a.asset] ??= []).push(a));
    return by;
  }, [alarms]);
}

function Tile({ asset, meta, alarms, compact = false }: { asset: string; meta: PointMeta[]; alarms?: Alarm[]; compact?: boolean }) {
  const points = useLive((s) => s.points);
  const worst = alarms?.[0];
  const unacked = alarms?.some((a) => a.state === "active_unacked");
  const label = asset.replace(/^(DH\d|PLANT|NET)-/, "");
  const body = (
    <div
      data-testid="hmi-tile"
      data-asset={asset}
      data-alarm={worst ? `P${worst.priority}` : "none"}
      className={cn(
        "flex h-full flex-col gap-1 rounded-sm border bg-card px-2.5 py-2",
        worst ? cn("border-2", BORDER[worst.priority]) : "border-border",
        worst?.state === "shelved" && "border-dashed"
      )}
    >
      <div className="flex items-center justify-between gap-1">
        <span className="truncate text-xs font-semibold">{label}</span>
        {worst && <PriorityBadge priority={worst.priority} compact blink={unacked} />}
      </div>
      {!compact &&
        meta.map((m) => {
          const live = points[m.id];
          const v = live?.value ?? m.value;
          const q = live?.quality ?? m.quality;
          const bad = q !== "good";
          return (
            <div key={m.id} className="flex items-baseline justify-between gap-2 text-xs">
              <span className="truncate text-muted-foreground">{m.signal}</span>
              <span
                className={cn(
                  "whitespace-nowrap font-mono tabular",
                  bad && "rounded-sm border border-dashed border-muted-foreground px-1 text-muted-foreground"
                )}
                data-testid="hmi-value"
                data-point={m.id}
                title={bad ? "Bad quality – communication lost" : undefined}
              >
                {bad && <span aria-hidden>? </span>}
                {fmtValue(v, m.units, m.discrete)}
                {bad && <span className="sr-only"> (bad quality)</span>}
              </span>
            </div>
          );
        })}
      {compact && (
        <span className="whitespace-nowrap font-mono text-sm tabular" data-testid="hmi-value" data-point={meta[0]?.id}>
          {fmtValue(points[meta[0]?.id]?.value ?? meta[0]?.value, meta[0]?.units, meta[0]?.discrete)}
        </span>
      )}
    </div>
  );
  return worst ? (
    <Link href={`/alarms?tag=${encodeURIComponent(worst.tag)}`} className="block rounded-sm focus-visible:outline-2 focus-visible:outline-ring" aria-label={`${asset}: ${worst.priority_label} alarm – ${worst.description}`}>
      {body}
    </Link>
  ) : (
    body
  );
}

function Section({ title, desc, children }: { title: string; desc?: string; children: React.ReactNode }) {
  return (
    <Card>
      <CardHeader className="py-2">
        <div>
          <CardTitle>{title}</CardTitle>
          {desc && <CardDescription>{desc}</CardDescription>}
        </div>
      </CardHeader>
      <CardContent className="space-y-3 p-3">{children}</CardContent>
    </Card>
  );
}

function SubHead({ children }: { children: React.ReactNode }) {
  return <h3 className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">{children}</h3>;
}

function FaultPanel() {
  const [catalog, setCatalog] = useState<FaultType[]>([]);
  const [faults, setFaults] = useState<Fault[]>([]);
  const [type, setType] = useState("leak");
  const [target, setTarget] = useState("");
  const load = useCallback(async () => {
    try {
      setFaults(await api<Fault[]>("/api/sim/faults"));
    } catch {
      /* simulator offline */
    }
  }, []);
  useEffect(() => {
    api<FaultType[]>("/api/sim/catalog").then(setCatalog).catch(() => undefined);
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load]);
  const ft = catalog.find((c) => c.type === type);
  useEffect(() => {
    if (ft && !ft.targets.includes(target)) setTarget(ft.targets[0]);
  }, [ft, target]);

  const inject = async () => {
    try {
      await api("/api/sim/faults", { body: { type, target } });
      toast.success(`Injected ${type} on ${target}`);
      load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Injection failed");
    }
  };
  const clear = async (id?: string) => {
    await api(id ? `/api/sim/faults/${id}` : "/api/sim/faults", { method: "DELETE" });
    load();
  };

  return (
    <Card data-testid="fault-panel">
      <CardHeader className="py-2">
        <div>
          <CardTitle className="flex items-center gap-1.5">
            <FlaskConical className="size-4" aria-hidden /> Simulator fault injection
          </CardTitle>
          <CardDescription>Demo control. Drives the synthetic plant; every injection is audited.</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="flex flex-wrap items-end gap-2 p-3">
        <div className="grid min-w-44 flex-1 gap-1">
          <Label htmlFor="fault-type">Fault</Label>
          <Select value={type} onValueChange={setType}>
            <SelectTrigger id="fault-type" className="h-8" data-testid="fault-type">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {catalog.map((c) => (
                <SelectItem key={c.type} value={c.type}>
                  {c.description}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="grid min-w-40 gap-1">
          <Label htmlFor="fault-target">Target</Label>
          <Select value={target} onValueChange={setTarget}>
            <SelectTrigger id="fault-target" className="h-8" data-testid="fault-target">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(ft?.targets ?? []).map((t) => (
                <SelectItem key={t} value={t}>
                  {t}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <Button size="sm" onClick={inject} disabled={!target} data-testid="inject-button">
          Inject
        </Button>
        {faults.length > 0 && (
          <Button size="sm" variant="outline" onClick={() => clear()} data-testid="clear-all-faults">
            Clear all
          </Button>
        )}
        {faults.length > 0 && (
          <ul className="w-full divide-y border-y text-xs" aria-label="Active faults">
            {faults.map((f) => (
              <li key={f.id} className="flex items-center justify-between py-1.5">
                <span className="font-mono">
                  {f.id} · {f.type} · {f.target}
                </span>
                <Button size="sm" variant="ghost" onClick={() => clear(f.id)} aria-label={`Clear fault ${f.id}`}>
                  <Trash2 />
                </Button>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export default function HmiPage() {
  const { user } = useAuth();
  const [meta, setMeta] = useState<PointMeta[]>([]);
  const byAsset = useAssetAlarms();
  const lat = useLive((s) => s.lastAlarmLatencyMs);

  useEffect(() => {
    api<PointMeta[]>("/api/points").then(setMeta).catch(() => undefined);
  }, []);

  const assets = useMemo(() => {
    const m: Record<string, PointMeta[]> = {};
    meta.forEach((p) => (m[p.asset] ??= []).push(p));
    return m;
  }, [meta]);
  const of = (type: string, area?: string) =>
    Object.keys(assets)
      .filter((a) => assets[a][0].asset_type === type && (!area || assets[a][0].area === area))
      .sort();

  const tiles = (list: string[], cols: string, compact = false) => (
    <div className={cn("grid gap-2", cols)}>
      {list.map((a) => (
        <Tile key={a} asset={a} meta={assets[a]} alarms={byAsset[a]} compact={compact} />
      ))}
    </div>
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-xl font-normal">Facility overview</h1>
          <p className="text-xs text-muted-foreground">
            SITE-A (synthetic) · updates live
            {lat !== null && <span className="tabular"> · last alarm event {Math.round(lat)} ms after source</span>}
          </p>
        </div>
        <PriorityLegend />
      </div>
      {meta.length === 0 ? (
        <Card className="p-6 text-sm text-muted-foreground">Loading plant model…</Card>
      ) : (
        <div className="grid gap-3 lg:grid-cols-2">
          {(["DH1", "DH2"] as const).map((hall) => (
            <Section key={hall} title={hall === "DH1" ? "Data Hall 1" : "Data Hall 2"} desc="Rack rows, cooling, power and leak detection">
              <SubHead>Rack rows · max inlet</SubHead>
              {tiles(of("rack", hall), "grid-cols-2 sm:grid-cols-4", true)}
              <SubHead>CRAC units</SubHead>
              {tiles(of("crac", hall), "grid-cols-1 sm:grid-cols-2")}
              <SubHead>PDUs</SubHead>
              {tiles(of("pdu", hall), "grid-cols-2")}
              <SubHead>Leak detection zones</SubHead>
              {tiles(of("leak", hall), "grid-cols-2 sm:grid-cols-4", true)}
              {hall === "DH1" && (
                <>
                  <SubHead>Liquid cooling manifold</SubHead>
                  {tiles(of("cdu", hall), "grid-cols-1")}
                </>
              )}
            </Section>
          ))}
          <Section title="Electrical & mechanical plant" desc="UPS modules and air handling">
            {tiles([...of("ups"), ...of("ahu")], "grid-cols-1 sm:grid-cols-3")}
          </Section>
          <Section title="Controls network" desc="Field-bus gateways (Modbus TCP, BACnet/IP)">
            {tiles(of("gateway"), "grid-cols-1 sm:grid-cols-2")}
          </Section>
        </div>
      )}
      {user && user.role !== "viewer" && <FaultPanel />}
    </div>
  );
}
