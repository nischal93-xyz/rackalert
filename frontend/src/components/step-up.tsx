"use client";
/**
 * Step-up (double verification) flow. Wrap a safety-critical request in
 * `stepUp.run(label, code => api(...{ code }))`: if the API answers 428
 * `step_up_required`, a dialog asks for a fresh authenticator / recovery code and
 * the request is retried with it. Wrong or replayed codes keep the dialog open.
 */
import { createContext, useCallback, useContext, useRef, useState } from "react";
import Link from "next/link";
import { ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { ApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

type Runner = <T>(label: string, fn: (code?: string) => Promise<T>) => Promise<T | undefined>;
const Ctx = createContext<{ run: Runner }>({ run: async () => undefined });

const MESSAGES: Record<string, string> = {
  invalid_code: "That code didn't match. Wait for the next code and try again.",
  code_replayed: "That code was already used. Wait for the next one.",
  "2fa_locked": "Too many wrong codes. Two-factor is locked for 5 minutes.",
};

export function StepUpProvider({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef<{ fn: (code?: string) => Promise<unknown>; resolve: (v: unknown) => void } | null>(null);

  const run: Runner = useCallback(async (lbl, fn) => {
    try {
      return await fn(undefined);
    } catch (e) {
      if (e instanceof ApiError && e.status === 428 && e.code === "step_up_required") {
        return new Promise((resolve) => {
          pending.current = { fn, resolve: resolve as (v: unknown) => void };
          setLabel(lbl);
          setCode("");
          setError(null);
          setOpen(true);
        });
      }
      if (e instanceof ApiError && e.code === "2fa_enrollment_required") {
        toast.error("Two-factor authentication required", {
          description: "Critical actions need 2FA. Enable it under Security.",
          action: { label: "Set up", onClick: () => (window.location.href = "/security") },
        });
        return undefined;
      }
      throw e;
    }
  }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pending.current) return;
    setBusy(true);
    setError(null);
    try {
      const result = await pending.current.fn(code.trim());
      pending.current.resolve(result);
      pending.current = null;
      setOpen(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403 && MESSAGES[err.code]) {
        setError(MESSAGES[err.code]);
        setCode("");
      } else {
        pending.current?.resolve(undefined);
        pending.current = null;
        setOpen(false);
        toast.error(err instanceof Error ? err.message : "Request failed");
      }
    } finally {
      setBusy(false);
    }
  };

  const cancel = (o: boolean) => {
    if (!o && pending.current) {
      pending.current.resolve(undefined);
      pending.current = null;
    }
    setOpen(o);
  };

  return (
    <Ctx.Provider value={{ run }}>
      {children}
      <Dialog open={open} onOpenChange={cancel}>
        <DialogContent aria-describedby="stepup-desc" data-testid="step-up-dialog">
          <form onSubmit={submit} className="grid gap-4">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                <ShieldCheck className="size-5" aria-hidden /> Confirm with 2FA
              </DialogTitle>
              <DialogDescription id="stepup-desc">{label}</DialogDescription>
            </DialogHeader>
            <div className="grid gap-1.5">
              <Label htmlFor="stepup-code">Authenticator code or recovery code</Label>
              <Input
                id="stepup-code"
                name="code"
                autoFocus
                autoComplete="one-time-code"
                inputMode="numeric"
                maxLength={11}
                value={code}
                onChange={(e) => setCode(e.target.value)}
                className="h-11 font-mono text-lg tracking-[0.3em] tabular"
                aria-invalid={!!error}
                aria-describedby={error ? "stepup-error" : undefined}
              />
              {error && (
                <p id="stepup-error" role="alert" className="text-xs text-destructive">
                  {error}
                </p>
              )}
              <p className="text-xs text-muted-foreground">
                This confirmation is recorded in the <Link className="underline" href="/security#audit">audit trail</Link>.
              </p>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" size="lg" onClick={() => cancel(false)}>
                Cancel
              </Button>
              <Button type="submit" size="lg" disabled={busy || code.trim().length < 6}>
                {busy ? "Verifying…" : "Confirm"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </Ctx.Provider>
  );
}

export const useStepUp = () => useContext(Ctx);
