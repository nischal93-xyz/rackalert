"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { BellOff, Check, MapPin, PauseCircle, PlayCircle, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { api, ApiError } from "@/lib/api";
import { fmtDateTime, fmtDuration, fmtSeconds, fmtTime, fmtValue } from "@/lib/format";
import { upsertAlarm, useLive } from "@/lib/live";
import type { Alarm, AlarmDetail } from "@/lib/types";
import { useAuth } from "./auth-provider";
import { PriorityBadge, StateBadge } from "./priority";
import { Sparkline } from "./sparkline";
import { useStepUp } from "./step-up";
import { Button } from "./ui/button";
import { Input, Textarea } from "./ui/input";
import { Label } from "./ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "./ui/select";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "./ui/sheet";

const SHELVE_OPTIONS = [900, 3600, 4 * 3600, 8 * 3600];
const SILENCE_OPTIONS = [300, 900, 3600];

type Mode = null | "shelve" | "silence";

export function AlarmDetailSheet({ tag, onClose }: { tag: string | null; onClose: () => void }) {
  const live = useLive((s) => (tag ? s.alarms[tag] : undefined));
  const points = useLive((s) => s.points);
  const { user } = useAuth();
  const stepUp = useStepUp();
  const [detail, setDetail] = useState<AlarmDetail | null>(null);
  const [mode, setMode] = useState<Mode>(null);
  const [comment, setComment] = useState("");
  const [reason, setReason] = useState("");
  const [duration, setDuration] = useState(String(3600));
  const [busy, setBusy] = useState(false);
  const [, setNow] = useState(0);

  const load = useCallback(async () => {
    if (!tag) return;
    try {
      setDetail(await api<AlarmDetail>(`/api/alarms/${encodeURIComponent(tag)}`));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Failed to load alarm");
    }
  }, [tag]);

  useEffect(() => {
    setDetail(null);
    setMode(null);
    setComment("");
    setReason("");
    load();
  }, [load]);

  // Refresh history when the live state changes; tick the elapsed timer.
  useEffect(() => {
    if (live && detail && live.state !== detail.state) load();
  }, [live?.state]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const t = setInterval(() => setNow((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);

  const a: Alarm | undefined = live ?? detail ?? undefined;

  // Trend: server history + live points appended.
  const trend = useMemo(() => {
    if (!detail) return [] as [number, number][];
    const base = [...detail.trend];
    const p = a ? points[a.point] : undefined;
    if (p && p.value !== null && p.quality === "good" && (!base.length || p.ts > base[base.length - 1][0])) base.push([p.ts, p.value]);
    return base.slice(-300);
  }, [detail, points, a]);

  if (!tag) return null;

  const canAct = user && user.role !== "viewer";
  const critical = a?.priority === 1;
  const discrete = a?.condition === "discrete";

  async function act(path: string, body: Record<string, unknown>, label: string, success: string) {
    if (!a) return;
    setBusy(true);
    try {
      const res = await stepUp.run(label, (code) =>
        api<Alarm>(`/api/alarms/${encodeURIComponent(a.tag)}/${path}`, { body: { ...body, code } })
      );
      if (res) {
        upsertAlarm(res);
        toast.success(success);
        setMode(null);
        load();
      }
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  const prioWord = a ? `P${a.priority} ${a.priority_label}` : "";

  return (
    <Sheet open={!!tag} onOpenChange={(o) => !o && onClose()}>
      <SheetContent data-testid="alarm-detail" aria-describedby="alarm-detail-desc">
        {!a ? (
          <div className="p-6 text-sm text-muted-foreground">Loading…</div>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="border-b px-4 pb-3 pt-4 pr-12">
              <div className="flex flex-wrap items-center gap-2">
                <PriorityBadge priority={a.priority} blink={a.state === "active_unacked"} />
                <StateBadge state={a.state} label={a.state_label} />
                {a.chattering && <span className="text-xs text-muted-foreground">Chattering – annunciation suppressed</span>}
              </div>
              <SheetTitle className="mt-2 text-base font-semibold leading-snug">{a.description}</SheetTitle>
              <SheetDescription id="alarm-detail-desc" className="mt-1 font-mono text-xs text-muted-foreground">
                {a.tag}
              </SheetDescription>
            </div>

            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4">
              <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm tabular">
                <div>
                  <dt className="text-xs text-muted-foreground">Value</dt>
                  <dd className="font-mono text-lg" data-testid="alarm-value">{fmtValue(a.value, a.units, discrete)}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">{discrete ? "Condition" : "Setpoint"}</dt>
                  <dd className="font-mono text-lg">
                    {discrete ? "ON = alarm" : `${a.condition === "low" ? "≤" : "≥"} ${a.setpoint} ${a.units}`}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Active for</dt>
                  <dd className="font-mono">{a.active_since ? fmtDuration(a.active_since) : "—"}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Acknowledged</dt>
                  <dd>{a.acked_by ? `${a.acked_by.split("@")[0]} · ${fmtTime(a.acked_at)}` : "—"}</dd>
                </div>
                <div className="col-span-2">
                  <dt className="text-xs text-muted-foreground">Location</dt>
                  <dd className="flex items-start gap-1.5">
                    <MapPin className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden />
                    <span>
                      {a.location} <span className="text-muted-foreground">· {a.asset}</span>
                    </span>
                  </dd>
                </div>
                {a.shelve && (
                  <div className="col-span-2 border-l-2 border-foreground bg-muted px-3 py-2">
                    <dt className="text-xs text-muted-foreground">Shelved by {a.shelve.actor} until {fmtDateTime(a.shelve.expires_at)}</dt>
                    <dd>“{a.shelve.reason}”</dd>
                  </div>
                )}
                {a.silenced_until && new Date(a.silenced_until) > new Date() && (
                  <div className="col-span-2 text-xs text-muted-foreground">Notifications silenced until {fmtTime(a.silenced_until)}</div>
                )}
              </dl>

              <section aria-label="Trend">
                <h3 className="mb-1 text-xs font-medium text-muted-foreground">Trend · last 5 min</h3>
                <Sparkline data={trend} setpoint={discrete ? null : a.setpoint} units={a.units} discrete={discrete} label={a.description} />
              </section>

              <section aria-label="State history">
                <h3 className="mb-1 text-xs font-medium text-muted-foreground">State history</h3>
                <ol className="divide-y divide-border-subtle border-y border-border-subtle text-sm" data-testid="alarm-history">
                  {(detail?.history ?? []).slice(0, 12).map((h, i) => (
                    <li key={i} className="flex items-baseline gap-3 py-1.5">
                      <span className="w-16 shrink-0 font-mono text-xs text-muted-foreground tabular">{fmtTime(h.at)}</span>
                      <span className="min-w-0 flex-1">
                        <span className="font-medium capitalize">{h.kind.replace(/_/g, " ")}</span>
                        {h.actor && <span className="text-muted-foreground"> · {h.actor.split("@")[0]}</span>}
                        {h.note && <span className="block truncate text-xs text-muted-foreground">{h.note}</span>}
                      </span>
                    </li>
                  ))}
                  {detail && detail.history.length === 0 && <li className="py-2 text-xs text-muted-foreground">No transitions recorded yet.</li>}
                </ol>
              </section>

              {mode === "shelve" && (
                <form
                  className="grid gap-3 rounded-sm border p-3"
                  onSubmit={(e) => {
                    e.preventDefault();
                    act("shelve", { reason, duration_s: Number(duration) }, `Shelve ${prioWord} alarm ${a.tag} for ${fmtSeconds(Number(duration))}.`, "Alarm shelved");
                  }}
                >
                  <div className="grid gap-1.5">
                    <Label htmlFor="shelve-reason">Reason (required)</Label>
                    <Textarea id="shelve-reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Leak rope replacement, permit #…" required minLength={3} />
                  </div>
                  <div className="grid gap-1.5">
                    <Label htmlFor="shelve-duration">Duration</Label>
                    <Select value={duration} onValueChange={setDuration}>
                      <SelectTrigger id="shelve-duration">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {SHELVE_OPTIONS.filter((s) => s <= a.max_shelve_s).map((s) => (
                          <SelectItem key={s} value={String(s)}>
                            {fmtSeconds(s)}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="flex gap-2">
                    <Button type="button" variant="outline" onClick={() => setMode(null)}>
                      Cancel
                    </Button>
                    <Button type="submit" disabled={busy || reason.trim().length < 3}>
                      Shelve
                    </Button>
                  </div>
                </form>
              )}
              {mode === "silence" && (
                <form
                  className="grid gap-3 rounded-sm border p-3"
                  onSubmit={(e) => {
                    e.preventDefault();
                    act("silence", { duration_s: Number(duration) }, `Silence notifications for ${prioWord} alarm ${a.tag} for ${fmtSeconds(Number(duration))}.`, "Notifications silenced");
                  }}
                >
                  <div className="grid gap-1.5">
                    <Label htmlFor="silence-duration">Silence notifications for</Label>
                    <Select value={duration} onValueChange={setDuration}>
                      <SelectTrigger id="silence-duration">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {SILENCE_OPTIONS.map((s) => (
                          <SelectItem key={s} value={String(s)}>
                            {fmtSeconds(s)}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="flex gap-2">
                    <Button type="button" variant="outline" onClick={() => setMode(null)}>
                      Cancel
                    </Button>
                    <Button type="submit" disabled={busy}>
                      Silence
                    </Button>
                  </div>
                </form>
              )}
            </div>

            {canAct && (
              <div className="grid gap-2 border-t bg-card px-4 pb-[calc(0.75rem+env(safe-area-inset-bottom))] pt-3">
                {critical && (
                  <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    <ShieldCheck className="size-3.5" aria-hidden /> Critical: actions require 2FA confirmation
                  </p>
                )}
                {a.state.endsWith("unacked") && (
                  <Input placeholder="Comment (optional)" value={comment} onChange={(e) => setComment(e.target.value)} aria-label="Acknowledgement comment" />
                )}
                <div className="grid grid-cols-3 gap-2">
                  <Button
                    size="lg"
                    className="col-span-3 sm:col-span-1"
                    disabled={busy || !a.state.endsWith("unacked")}
                    data-testid="ack-button"
                    onClick={() => act("ack", { comment: comment || undefined }, `Acknowledge ${prioWord} alarm: ${a.description}.`, "Alarm acknowledged")}
                  >
                    <Check /> Acknowledge
                  </Button>
                  {a.state === "shelved" ? (
                    <Button size="lg" variant="outline" disabled={busy} onClick={() => act("unshelve", {}, `Return ${a.tag} to service.`, "Alarm unshelved")}>
                      <PlayCircle /> Unshelve
                    </Button>
                  ) : (
                    <Button
                      size="lg"
                      variant="outline"
                      disabled={busy}
                      onClick={() => {
                        setDuration("3600");
                        setMode(mode === "shelve" ? null : "shelve");
                      }}
                    >
                      <PauseCircle /> Shelve
                    </Button>
                  )}
                  <Button
                    size="lg"
                    variant="outline"
                    disabled={busy || a.state === "normal" || a.state === "shelved"}
                    onClick={() => {
                      setDuration("900");
                      setMode(mode === "silence" ? null : "silence");
                    }}
                  >
                    <BellOff /> Silence
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}
