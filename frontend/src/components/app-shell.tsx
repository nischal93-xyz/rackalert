"use client";
import { useEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Bell, LayoutGrid, LogOut, Shield, Users } from "lucide-react";
import { retain, useLive } from "@/lib/live";
import { cn } from "@/lib/utils";
import { useAuth } from "./auth-provider";
import { AlarmBanner } from "./alarm-banner";
import { ThemeToggle } from "./theme-toggle";
import { Button } from "./ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "./ui/dropdown-menu";

const NAV = [
  { href: "/alarms", label: "Alarms", icon: Bell },
  { href: "/hmi", label: "Overview", icon: LayoutGrid },
  { href: "/oncall", label: "On-call", icon: Users },
  { href: "/security", label: "Security", icon: Shield },
];

function LiveStatus() {
  const status = useLive((s) => s.status);
  const lat = useLive((s) => s.lastTelemetryLatencyMs);
  const label = status === "live" ? "Live" : status === "connecting" ? "Connecting" : "Offline";
  return (
    <span className="flex items-center gap-1.5 text-xs text-zinc-300" data-testid="live-status" data-status={status}>
      <span
        className={cn("size-2 rounded-full", status === "live" ? "bg-ok" : status === "connecting" ? "bg-zinc-400" : "bg-p1")}
        aria-hidden
      />
      {label}
      {status === "live" && lat !== null && <span className="hidden tabular sm:inline">· {Math.round(lat)} ms</span>}
    </span>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { user, loading, logout } = useAuth();
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    if (!user) return;
    return retain();
  }, [user]);

  // Notification taps routed through the service worker.
  useEffect(() => {
    if (!("serviceWorker" in navigator)) return;
    const onMsg = (e: MessageEvent) => {
      if (e.data?.type === "navigate" && typeof e.data.url === "string") router.push(e.data.url);
    };
    navigator.serviceWorker.addEventListener("message", onMsg);
    return () => navigator.serviceWorker.removeEventListener("message", onMsg);
  }, [router]);

  if (loading || !user) {
    return <div className="grid min-h-dvh place-items-center text-sm text-muted-foreground">Loading…</div>;
  }

  return (
    <div className="flex min-h-dvh flex-col">
      {/* Carbon UI shell header: always Gray 100 */}
      <header className="sticky top-0 z-40 bg-[#161616] text-zinc-100">
        <div className="flex h-12 items-center gap-4 px-4">
          <Link href="/alarms" className="flex items-center gap-2 text-sm font-semibold tracking-wide">
            <img src="/icons/icon-192.png" alt="" className="size-6" />
            RackAlert
            <span className="hidden rounded-sm border border-zinc-600 px-1 text-[10px] font-normal text-zinc-400 sm:inline">SIMULATED</span>
          </Link>
          <nav className="ml-2 hidden h-12 md:flex" aria-label="Primary">
            {NAV.map(({ href, label }) => (
              <Link
                key={href}
                href={href}
                aria-current={pathname.startsWith(href) ? "page" : undefined}
                className={cn(
                  "flex items-center border-b-2 border-transparent px-3 text-sm text-zinc-300 hover:bg-white/10 hover:text-white focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-white",
                  pathname.startsWith(href) && "border-white text-white"
                )}
              >
                {label}
              </Link>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-1">
            <LiveStatus />
            <ThemeToggle />
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="sm" className="text-zinc-100 hover:bg-white/10" aria-label="Account menu">
                  <span className="grid size-6 place-items-center rounded-full bg-zinc-700 text-xs">{user.display_name.slice(0, 1).toUpperCase()}</span>
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuLabel>
                  <div className="text-sm text-foreground">{user.display_name}</div>
                  <div>{user.email} · {user.role}</div>
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={() => router.push("/security")}>
                  <Shield /> Security
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={logout}>
                  <LogOut /> Sign out
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>
      </header>
      <AlarmBanner />
      <main className="mx-auto w-full max-w-[1400px] flex-1 px-3 pb-24 pt-4 sm:px-4 md:pb-8">{children}</main>
      {/* Phone bottom navigation (44px+ targets) */}
      <nav className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-4 border-t bg-card pb-[env(safe-area-inset-bottom)] md:hidden" aria-label="Primary">
        {NAV.map(({ href, label, icon: Icon }) => {
          const active = pathname.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              aria-current={active ? "page" : undefined}
              className={cn(
                "flex h-14 flex-col items-center justify-center gap-0.5 border-t-2 border-transparent text-[11px] text-muted-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
                active && "border-foreground font-medium text-foreground"
              )}
            >
              <Icon className="size-5" aria-hidden />
              {label}
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
