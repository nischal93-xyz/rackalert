"use client";
import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { CheckCircle2, Copy, Download, KeyRound, ShieldAlert, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/components/auth-provider";
import { useStepUp } from "@/components/step-up";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, ApiError } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import type { AuditEntry } from "@/lib/types";

interface Setup {
  secret: string;
  otpauth_uri: string;
  qr_svg: string;
}
interface SessionRow {
  id: string;
  created_at: string;
  last_seen_at: string;
  ip: string | null;
  user_agent: string | null;
  current: boolean;
}

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const text = codes.join("\n");
  return (
    <div className="space-y-3 border-l-2 border-foreground bg-muted p-3" data-testid="recovery-codes">
      <p className="text-sm font-medium">Save these 10 recovery codes now. Each works once, and they won't be shown again.</p>
      <ol className="grid grid-cols-2 gap-x-6 gap-y-1 font-mono text-sm tabular">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ol>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={() => navigator.clipboard.writeText(text).then(() => toast.success("Copied"))}>
          <Copy /> Copy
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            const a = document.createElement("a");
            a.href = URL.createObjectURL(new Blob([`RackAlert recovery codes\n\n${text}\n`], { type: "text/plain" }));
            a.download = "rackalert-recovery-codes.txt";
            a.click();
          }}
        >
          <Download /> Download
        </Button>
        <Button size="sm" onClick={onDone}>
          I saved them
        </Button>
      </div>
    </div>
  );
}

function TwoFactorCard() {
  const { user, refresh } = useAuth();
  const stepUp = useStepUp();
  const params = useSearchParams();
  const [setup, setSetup] = useState<Setup | null>(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const start = async () => {
    setBusy(true);
    try {
      setSetup(await api<Setup>("/api/auth/2fa/setup", { method: "POST" }));
    } finally {
      setBusy(false);
    }
  };

  const confirm = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ recovery_codes: string[] }>("/api/auth/2fa/enable", { body: { code: code.trim() } });
      setCodes(r.recovery_codes);
      setSetup(null);
      setCode("");
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Verification failed");
    } finally {
      setBusy(false);
    }
  };

  const regenerate = async () => {
    const r = await stepUp.run("Generate a new set of recovery codes. Your old codes will stop working.", (c) =>
      api<{ recovery_codes: string[] }>("/api/auth/2fa/recovery-codes", { body: { code: c } })
    );
    if (r) {
      setCodes(r.recovery_codes);
      refresh();
    }
  };

  const disable = async () => {
    const r = await stepUp.run("Turn off two-factor authentication. You will no longer be able to act on Critical alarms.", (c) =>
      api("/api/auth/2fa/disable", { body: { code: c } })
    );
    if (r) {
      toast.success("Two-factor authentication disabled");
      refresh();
    }
  };

  if (!user) return null;
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-1.5">
            <KeyRound className="size-4" aria-hidden /> Two-factor authentication
          </CardTitle>
          <CardDescription>TOTP (RFC 6238) with any authenticator app. Required for Critical alarm actions.</CardDescription>
        </div>
        {user.totp_enabled ? (
          <Badge variant="ok" data-testid="2fa-status">
            <ShieldCheck className="size-3" /> On
          </Badge>
        ) : (
          <Badge variant="muted" data-testid="2fa-status">
            Off
          </Badge>
        )}
      </CardHeader>
      <CardContent className="space-y-4">
        {codes && <RecoveryCodes codes={codes} onDone={() => setCodes(null)} />}
        {!user.totp_enabled && !setup && !codes && (
          <div className="space-y-3">
            {params.get("enroll") && (
              <p className="flex items-start gap-2 border-l-2 border-p2 bg-p2-subtle px-3 py-2 text-sm">
                <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
                Set up 2FA before your on-call shift. Without it you can't acknowledge or shelve Critical alarms.
              </p>
            )}
            <Button size="lg" onClick={start} disabled={busy} data-testid="start-2fa">
              Set up authenticator
            </Button>
          </div>
        )}
        {setup && (
          <form onSubmit={confirm} className="grid gap-4 sm:grid-cols-[auto_1fr]" data-testid="2fa-setup">
            <img src={setup.qr_svg} alt="QR code for your authenticator app" className="size-48 rounded-sm border bg-white p-1" />
            <div className="space-y-3">
              <ol className="list-decimal space-y-1 pl-4 text-sm">
                <li>Scan the QR code with your authenticator app.</li>
                <li>Enter the 6-digit code it shows.</li>
              </ol>
              <div className="grid gap-1">
                <Label htmlFor="totp-secret">Or enter this key manually</Label>
                <code id="totp-secret" data-testid="totp-secret" className="break-all rounded-sm bg-muted px-2 py-1 font-mono text-xs">
                  {setup.secret}
                </code>
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="totp-code">Code</Label>
                <Input
                  id="totp-code"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={6}
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  className="h-11 max-w-40 font-mono text-lg tracking-[0.3em] tabular"
                  aria-invalid={!!error}
                />
                {error && (
                  <p role="alert" className="text-xs text-destructive">
                    {error}
                  </p>
                )}
              </div>
              <div className="flex gap-2">
                <Button type="submit" disabled={busy || code.trim().length !== 6} data-testid="confirm-2fa">
                  Verify and turn on
                </Button>
                <Button type="button" variant="ghost" onClick={() => setSetup(null)}>
                  Cancel
                </Button>
              </div>
            </div>
          </form>
        )}
        {user.totp_enabled && !codes && (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-muted-foreground tabular">{user.recovery_codes_left} of 10 recovery codes left</span>
            <Button variant="outline" size="sm" onClick={regenerate}>
              New recovery codes
            </Button>
            <Button variant="ghost" size="sm" onClick={disable}>
              Turn off 2FA
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function deviceLabel(ua: string | null): string {
  if (!ua) return "Unknown device";
  const browser = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : "Browser";
  const os = /iPhone|iPad/.test(ua) ? "iOS" : /Android/.test(ua) ? "Android" : /Mac OS X/.test(ua) ? "macOS" : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}

function SessionsCard() {
  const [rows, setRows] = useState<SessionRow[]>([]);
  const load = useCallback(() => api<SessionRow[]>("/api/auth/sessions").then(setRows).catch(() => undefined), []);
  useEffect(() => {
    load();
  }, [load]);
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Active sessions</CardTitle>
          <CardDescription>Sign out devices you don't recognise.</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="p-0">
        <ul className="divide-y">
          {rows.map((s) => (
            <li key={s.id} className="flex items-center gap-3 px-4 py-2.5 text-sm">
              <div className="min-w-0 flex-1">
                <div className="truncate" title={s.user_agent ?? undefined}>{deviceLabel(s.user_agent)}</div>
                <div className="text-xs text-muted-foreground tabular">
                  {s.ip ?? "—"} · last seen {fmtDateTime(s.last_seen_at)}
                </div>
              </div>
              {s.current ? (
                <Badge variant="outline">This device</Badge>
              ) : (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={async () => {
                    await api(`/api/auth/sessions/${s.id}`, { method: "DELETE" });
                    load();
                  }}
                >
                  Sign out
                </Button>
              )}
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

const ACTION_FILTERS = [
  { value: "all", label: "All events" },
  { value: "alarm.", label: "Alarm actions" },
  { value: "auth.", label: "Sign-in & 2FA" },
  { value: "roster.", label: "Roster changes" },
  { value: "sim.", label: "Simulator" },
];

function AuditCard() {
  const { user } = useAuth();
  const [rows, setRows] = useState<AuditEntry[]>([]);
  const [filter, setFilter] = useState("all");
  const [chain, setChain] = useState<{ ok: boolean; entries: number } | null>(null);
  const load = useCallback(async () => {
    const q = filter === "all" ? "" : `&action=${encodeURIComponent(filter)}`;
    setRows(await api<AuditEntry[]>(`/api/audit?limit=100${q}`));
    setChain(await api("/api/audit/verify"));
  }, [filter]);
  useEffect(() => {
    if (user && user.role !== "viewer") load().catch(() => undefined);
  }, [load, user]);
  if (!user || user.role === "viewer") return null;
  return (
    <Card id="audit">
      <CardHeader>
        <div>
          <CardTitle>Audit trail</CardTitle>
          <CardDescription>Append-only and hash-chained. Edits or deletions are refused by the database.</CardDescription>
        </div>
        {chain &&
          (chain.ok ? (
            <Badge variant="outline" data-testid="chain-status">
              <CheckCircle2 className="size-3 text-ok" /> Chain intact · {chain.entries}
            </Badge>
          ) : (
            <Badge className="bg-p1 text-p1-foreground">Chain broken</Badge>
          ))}
      </CardHeader>
      <CardContent className="space-y-2 p-0">
        <div className="flex items-center gap-2 px-4 pt-3">
          <Label htmlFor="audit-filter" className="sr-only">
            Filter
          </Label>
          <Select value={filter} onValueChange={setFilter}>
            <SelectTrigger id="audit-filter" className="h-8 w-48">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {ACTION_FILTERS.map((f) => (
                <SelectItem key={f.value} value={f.value}>
                  {f.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button variant="ghost" size="sm" onClick={() => load()}>
            Refresh
          </Button>
        </div>
        <Table data-testid="audit-table">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-36">Time</TableHead>
              <TableHead>Action</TableHead>
              <TableHead className="hidden sm:table-cell">Actor</TableHead>
              <TableHead>Target</TableHead>
              <TableHead className="w-20">2FA</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.id} data-testid="audit-row" data-action={r.action}>
                <TableCell className="font-mono text-xs">{fmtDateTime(r.at)}</TableCell>
                <TableCell>
                  <span className="font-mono text-xs">{r.action}</span>
                  {r.outcome !== "success" && <span className="ml-1 text-xs text-destructive">({r.outcome})</span>}
                  {typeof r.details?.reason === "string" && <div className="truncate text-xs text-muted-foreground">{String(r.details.reason)}</div>}
                </TableCell>
                <TableCell className="hidden text-xs sm:table-cell">{r.actor}</TableCell>
                <TableCell className="max-w-48 truncate font-mono text-xs">{r.target ?? "—"}</TableCell>
                <TableCell>{r.step_up ? <ShieldCheck className="size-4" aria-label="Verified with 2FA" /> : <span className="text-muted-foreground">—</span>}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}

function SecurityView() {
  return (
    <div className="space-y-3">
      <div>
        <h1 className="text-xl font-normal">Security</h1>
        <p className="text-xs text-muted-foreground">Two-factor, sessions and the immutable audit trail.</p>
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
        <TwoFactorCard />
        <SessionsCard />
      </div>
      <AuditCard />
    </div>
  );
}

export default function SecurityPage() {
  return (
    <Suspense>
      <SecurityView />
    </Suspense>
  );
}
