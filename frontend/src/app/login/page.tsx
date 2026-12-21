"use client";
import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/components/auth-provider";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const { refresh } = useAuth();
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [needCode, setNeedCode] = useState(false);
  const [invite, setInvite] = useState("");
  const [inviteRequired, setInviteRequired] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const next = params.get("next");
  const safeNext = next && next.startsWith("/") && !next.startsWith("//") ? next : "/alarms";

  useEffect(() => {
    api<{ invite_code_required: boolean }>("/api/auth/options")
      .then((o) => setInviteRequired(o.invite_code_required))
      .catch(() => {});
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "signup") {
        await api("/api/auth/signup", {
          body: { email, password, display_name: name, invite_code: inviteRequired ? invite.trim() : undefined },
        });
      }
      await api("/api/auth/login", { body: { email, password, code: needCode ? code.trim() : undefined } });
      const u = await refresh();
      router.replace(u && !u.totp_enabled ? "/security?enroll=1" : safeNext);
    } catch (err) {
      if (err instanceof ApiError && err.code === "mfa_required") {
        setNeedCode(true);
        setError(null);
      } else {
        setError(err instanceof Error ? err.message : "Sign-in failed");
        if (needCode) setCode("");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex h-12 items-center bg-[#161616] px-4 text-zinc-100">
        <span className="flex items-center gap-2 text-sm font-semibold tracking-wide">
          <img src="/icons/icon-192.png" alt="" className="size-6" /> RackAlert
        </span>
        <div className="ml-auto">
          <ThemeToggle />
        </div>
      </header>
      <main className="flex flex-1 items-start justify-center px-4 pt-[10vh]">
        <Card className="w-full max-w-sm">
          <CardContent className="grid gap-5 p-6">
            <div>
              <h1 className="text-xl font-normal">{mode === "login" ? "Sign in" : "Create account"}</h1>
              <p className="mt-1 text-sm text-muted-foreground">On-call access to the synthetic facility alarm system.</p>
            </div>
            <form onSubmit={submit} className="grid gap-4" noValidate>
              {mode === "signup" && (
                <div className="grid gap-1.5">
                  <Label htmlFor="name">Display name</Label>
                  <Input id="name" value={name} onChange={(e) => setName(e.target.value)} required autoComplete="name" />
                </div>
              )}
              {mode === "signup" && inviteRequired && (
                <div className="grid gap-1.5">
                  <Label htmlFor="invite">Invite code</Label>
                  <Input id="invite" value={invite} onChange={(e) => setInvite(e.target.value)} required autoComplete="off" />
                  <p className="text-xs text-muted-foreground">Ask the person who runs this server for it.</p>
                </div>
              )}
              <div className="grid gap-1.5">
                <Label htmlFor="email">Email</Label>
                <Input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="username" />
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="password">Password</Label>
                <Input
                  id="password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  autoComplete={mode === "login" ? "current-password" : "new-password"}
                />
                {mode === "signup" && <p className="text-xs text-muted-foreground">At least 12 characters.</p>}
              </div>
              {needCode && (
                <div className="grid gap-1.5">
                  <Label htmlFor="code">Authenticator code</Label>
                  <Input
                    id="code"
                    autoFocus
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    className="font-mono tracking-[0.3em] tabular"
                  />
                  <p className="text-xs text-muted-foreground">Or enter one of your recovery codes.</p>
                </div>
              )}
              {error && (
                <p role="alert" className="border-l-2 border-destructive bg-p1-subtle px-3 py-2 text-sm">
                  {error}
                </p>
              )}
              <Button type="submit" size="lg" disabled={busy}>
                {busy ? "Please wait…" : mode === "login" ? (needCode ? "Verify and sign in" : "Sign in") : "Create account"}
              </Button>
            </form>
            <button
              type="button"
              className="justify-self-start text-sm underline-offset-4 hover:underline"
              onClick={() => {
                setMode(mode === "login" ? "signup" : "login");
                setError(null);
                setNeedCode(false);
              }}
            >
              {mode === "login" ? "Create an account" : "I already have an account"}
            </button>
          </CardContent>
        </Card>
      </main>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
