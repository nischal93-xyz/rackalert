"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowDown, BellRing, Plus, Smartphone, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/components/auth-provider";
import { PriorityBadge } from "@/components/priority";
import { useStepUp } from "@/components/step-up";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { api } from "@/lib/api";
import { fmtDateTime, fmtTime } from "@/lib/format";
import { useLive } from "@/lib/live";
import type { Incident } from "@/lib/types";

interface Step {
  user_id: number;
  delay_s: number;
  label: string;
  display_name?: string | null;
}
interface Policy {
  id: number;
  name: string;
  priorities: number[];
  steps: Step[];
  updated_at: string | null;
  updated_by: string | null;
}
interface UserLite {
  id: number;
  email: string;
  display_name: string;
  role: string;
}
interface PushConfig {
  vapid_public_key: string | null;
  webpush_enabled: boolean;
  ntfy_enabled: boolean;
  ntfy_base_url: string | null;
}
interface NotificationRow {
  id: number;
  at: string;
  channel: string;
  tag: string | null;
  step_index: number | null;
  status: string;
  detail: string | null;
}

function b64ToUint8(b64: string) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

function PushCard() {
  const { user, refresh } = useAuth();
  const [cfg, setCfg] = useState<PushConfig | null>(null);
  const [subscribed, setSubscribed] = useState(false);
  const [perm, setPerm] = useState<string>("default");
  const [busy, setBusy] = useState(false);
  const [topic, setTopic] = useState(user?.ntfy_topic ?? "");
  const [log, setLog] = useState<NotificationRow[]>([]);

  const supported = typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const standalone = typeof window !== "undefined" && window.matchMedia?.("(display-mode: standalone)").matches;
  const isIOS = typeof navigator !== "undefined" && /iPhone|iPad|iPod/.test(navigator.userAgent);

  const loadLog = useCallback(() => api<NotificationRow[]>("/api/notifications").then(setLog).catch(() => undefined), []);

  useEffect(() => {
    api<PushConfig>("/api/push/config").then(setCfg).catch(() => undefined);
    loadLog();
    if (supported) {
      setPerm(Notification.permission);
      navigator.serviceWorker.ready.then((r) => r.pushManager.getSubscription()).then((s) => setSubscribed(!!s));
    }
  }, [supported, loadLog]);

  const enable = async () => {
    if (!cfg?.vapid_public_key) return toast.error("Server has no VAPID key configured");
    setBusy(true);
    try {
      const p = await Notification.requestPermission();
      setPerm(p);
      if (p !== "granted") throw new Error("Notification permission was not granted");
      const reg = await navigator.serviceWorker.register("/sw.js");
      await navigator.serviceWorker.ready;
      const sub =
        (await reg.pushManager.getSubscription()) ??
        (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToUint8(cfg.vapid_public_key) }));
      const json = sub.toJSON();
      await api("/api/push/subscriptions", { body: { endpoint: json.endpoint, keys: json.keys } });
      setSubscribed(true);
      toast.success("Phone push enabled on this device");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not enable push");
    } finally {
      setBusy(false);
    }
  };

  const disable = async () => {
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    if (sub) {
      await api("/api/push/subscriptions", { method: "DELETE", body: { endpoint: sub.endpoint } });
      await sub.unsubscribe();
    }
    setSubscribed(false);
  };

  const test = async () => {
    setBusy(true);
    try {
      const r = await api<{ results: { channel: string; status: string; detail: string }[] }>("/api/push/test", { method: "POST" });
      const sent = r.results.filter((x) => x.status === "sent").length;
      if (sent) toast.success(`Test alert sent to ${sent} channel${sent > 1 ? "s" : ""}`);
      else toast.warning("Nothing was delivered", { description: r.results.map((x) => `${x.channel}: ${x.detail || x.status}`).join(" · ") });
      loadLog();
    } finally {
      setBusy(false);
    }
  };

  const saveTopic = async () => {
    await api("/api/auth/me", { method: "PATCH", body: { ntfy_topic: topic.trim() } });
    await refresh();
    toast.success(topic.trim() ? "ntfy topic saved" : "ntfy topic removed");
  };

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-1.5">
            <Smartphone className="size-4" aria-hidden /> Phone notifications
          </CardTitle>
          <CardDescription>Web Push to this browser or installed app. No app store needed.</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-2 gap-2 text-sm">
          <dt className="text-muted-foreground">This device</dt>
          <dd data-testid="push-status">{!supported ? "Not supported" : subscribed ? "Subscribed" : perm === "denied" ? "Blocked in browser settings" : "Not subscribed"}</dd>
          <dt className="text-muted-foreground">Server Web Push</dt>
          <dd>{cfg ? (cfg.webpush_enabled ? "Configured" : "VAPID keys missing") : "…"}</dd>
        </dl>
        {isIOS && !standalone && (
          <p className="border-l-2 border-foreground bg-muted px-3 py-2 text-xs">
            On iPhone, first tap <strong>Share → Add to Home Screen</strong>, open RackAlert from the home screen, then enable push here (iOS 16.4+).
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          {subscribed ? (
            <Button variant="outline" onClick={disable} disabled={busy}>
              Disable on this device
            </Button>
          ) : (
            <Button size="lg" onClick={enable} disabled={busy || !supported || !cfg?.webpush_enabled} data-testid="enable-push">
              <BellRing /> Enable phone push
            </Button>
          )}
          <Button size="lg" variant="outline" onClick={test} disabled={busy} data-testid="send-test">
            Send test alert
          </Button>
        </div>
        {cfg?.ntfy_enabled && (
          <div className="grid gap-1.5">
            <Label htmlFor="ntfy">ntfy topic (optional fallback)</Label>
            <div className="flex gap-2">
              <Input id="ntfy" value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="rackalert-yourname-7f3k" className="font-mono" />
              <Button variant="outline" onClick={saveTopic}>
                Save
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">Subscribe to this topic in the ntfy app on {cfg.ntfy_base_url}. Use a long, unguessable name.</p>
          </div>
        )}
        {log.length > 0 && (
          <div>
            <h3 className="mb-1 text-xs font-medium text-muted-foreground">Recent deliveries to you</h3>
            <ul className="divide-y divide-border-subtle border-y border-border-subtle text-xs tabular">
              {log.slice(0, 6).map((n) => (
                <li key={n.id} className="flex items-baseline gap-2 py-1.5">
                  <span className="shrink-0 font-mono text-muted-foreground">{fmtTime(n.at)}</span>
                  <span className="min-w-0 flex-1 truncate font-mono">{n.tag === "test" ? "Test alert" : n.tag}</span>
                  <span className="shrink-0 whitespace-nowrap">
                    {n.channel} · {n.status}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function EscalationsCard({ users }: { users: UserLite[] }) {
  const live = useLive((s) => s.incidents);
  const alarms = useLive((s) => s.alarms);
  const [initial, setInitial] = useState<Incident[]>([]);
  useEffect(() => {
    api<Incident[]>("/api/escalations").then(setInitial).catch(() => undefined);
  }, []);
  const incidents = live.length || !initial.length ? live : initial;
  const name = (id: number) => users.find((u) => u.id === id)?.display_name ?? `user ${id}`;
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Active escalations</CardTitle>
          <CardDescription>Unacknowledged alarms currently paging the roster.</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="p-0">
        {incidents.length === 0 ? (
          <p className="px-4 py-3 text-sm text-muted-foreground">Nothing is escalating.</p>
        ) : (
          <ul className="divide-y" data-testid="escalations">
            {incidents.map((i) => (
              <li key={i.tag} className="space-y-1 px-4 py-2.5 text-sm">
                <div className="flex items-center gap-2">
                  <PriorityBadge priority={i.priority as 1 | 2 | 3 | 4} compact />
                  <span className="truncate font-medium">{alarms[i.tag]?.description ?? i.tag}</span>
                </div>
                <div className="text-xs text-muted-foreground tabular">
                  Paged: {i.pages.map((p) => `${p.label} (${name(p.user_id)}) ${fmtTime(p.at)}`).join(" → ")}
                  {i.next_due_at && <> · next step at {fmtTime(i.next_due_at)}</>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function RosterCard({ users }: { users: UserLite[] }) {
  const { user } = useAuth();
  const stepUp = useStepUp();
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [draft, setDraft] = useState<Policy | null>(null);
  const [busy, setBusy] = useState(false);
  const isAdmin = user?.role === "admin";
  const eligible = useMemo(() => users.filter((u) => u.role !== "viewer"), [users]);

  const load = useCallback(async () => {
    const r = await api<Policy[]>("/api/roster");
    setPolicy(r[0]);
    setDraft(r[0]);
  }, []);
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  if (!draft || !policy) return <Card className="p-4 text-sm text-muted-foreground">Loading roster…</Card>;
  const dirty = JSON.stringify(draft) !== JSON.stringify(policy);

  const setStep = (i: number, patch: Partial<Step>) => setDraft({ ...draft, steps: draft.steps.map((s, j) => (j === i ? { ...s, ...patch } : s)) });

  const save = async () => {
    setBusy(true);
    try {
      const body = { name: draft.name, priorities: draft.priorities, steps: draft.steps.map(({ user_id, delay_s, label }) => ({ user_id, delay_s, label })) };
      const res = await stepUp.run(`Change the "${draft.name}" escalation roster.`, (code) => api<Policy>(`/api/roster/${draft.id}`, { method: "PUT", body: { ...body, code } }));
      if (res) {
        setPolicy(res);
        setDraft(res);
        toast.success("Roster saved");
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Save failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Escalation policy</CardTitle>
          <CardDescription>
            {policy.updated_by ? `Last changed by ${policy.updated_by} · ${fmtDateTime(policy.updated_at)}` : "Not configured yet"}
            {!isAdmin && " · admins can edit"}
          </CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <div className="grid min-w-48 flex-1 gap-1">
            <Label htmlFor="policy-name">Name</Label>
            <Input id="policy-name" value={draft.name} disabled={!isAdmin} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
          </div>
          <div className="grid gap-1">
            <Label id="policy-prio">Pages for</Label>
            <ToggleGroup
              type="multiple"
              aria-labelledby="policy-prio"
              disabled={!isAdmin}
              value={draft.priorities.map(String)}
              onValueChange={(v) => v.length && setDraft({ ...draft, priorities: v.map(Number).sort() })}
            >
              {[1, 2, 3, 4].map((p) => (
                <ToggleGroupItem key={p} value={String(p)}>
                  P{p}
                </ToggleGroupItem>
              ))}
            </ToggleGroup>
          </div>
        </div>
        <ol className="space-y-2" data-testid="roster-steps">
          {draft.steps.map((s, i) => (
            <li key={i}>
              {i > 0 && (
                <div className="flex items-center gap-2 py-1 pl-3 text-xs text-muted-foreground">
                  <ArrowDown className="size-3.5" aria-hidden />
                  if still unacknowledged after
                  <Input
                    type="number"
                    min={0}
                    max={3600}
                    disabled={!isAdmin}
                    value={s.delay_s}
                    onChange={(e) => setStep(i, { delay_s: Number(e.target.value) })}
                    className="h-7 w-20 font-mono tabular"
                    aria-label={`Delay before step ${i + 1} in seconds`}
                  />
                  s
                </div>
              )}
              <div className="flex items-center gap-2 rounded-sm border px-2 py-1.5">
                <span className="w-6 text-center font-mono text-xs text-muted-foreground">{i + 1}</span>
                <Input
                  value={s.label}
                  disabled={!isAdmin}
                  onChange={(e) => setStep(i, { label: e.target.value })}
                  className="h-8 w-28"
                  aria-label={`Step ${i + 1} label`}
                  placeholder={i === 0 ? "Primary" : "Backup"}
                />
                <Select value={String(s.user_id)} disabled={!isAdmin} onValueChange={(v) => setStep(i, { user_id: Number(v) })}>
                  <SelectTrigger className="h-8 flex-1" aria-label={`Step ${i + 1} engineer`}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {eligible.map((u) => (
                      <SelectItem key={u.id} value={String(u.id)}>
                        {u.display_name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {isAdmin && (
                  <Button variant="ghost" size="icon" onClick={() => setDraft({ ...draft, steps: draft.steps.filter((_, j) => j !== i) })} aria-label={`Remove step ${i + 1}`}>
                    <Trash2 />
                  </Button>
                )}
              </div>
            </li>
          ))}
          {draft.steps.length === 0 && <li className="text-sm text-muted-foreground">No one is on call. Add a primary engineer.</li>}
        </ol>
        {isAdmin && (
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              disabled={!eligible.length || draft.steps.length >= 10}
              onClick={() =>
                setDraft({
                  ...draft,
                  steps: [...draft.steps, { user_id: eligible[0].id, delay_s: draft.steps.length ? 30 : 0, label: ["Primary", "Backup", "Manager"][draft.steps.length] ?? "" }],
                })
              }
            >
              <Plus /> Add step
            </Button>
            <Button disabled={!dirty || busy} onClick={save} data-testid="save-roster">
              Save roster
            </Button>
            {dirty && (
              <Button variant="ghost" onClick={() => setDraft(policy)}>
                Discard
              </Button>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export default function OnCallPage() {
  const [users, setUsers] = useState<UserLite[]>([]);
  useEffect(() => {
    api<UserLite[]>("/api/users").then(setUsers).catch(() => undefined);
  }, []);
  return (
    <div className="space-y-3">
      <div>
        <h1 className="text-xl font-normal">On-call & notifications</h1>
        <p className="text-xs text-muted-foreground">Who gets paged, in what order, and how.</p>
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
        <div className="space-y-3">
          <PushCard />
          <EscalationsCard users={users} />
        </div>
        <div className="space-y-3">
          <RosterCard users={users} />
          <Card>
            <CardHeader>
              <CardTitle>Team</CardTitle>
            </CardHeader>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Name</TableHead>
                    <TableHead>Role</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {users.map((u) => (
                    <TableRow key={u.id}>
                      <TableCell>
                        {u.display_name}
                        <div className="text-xs text-muted-foreground">{u.email}</div>
                      </TableCell>
                      <TableCell className="capitalize">{u.role}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
