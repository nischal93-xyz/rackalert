"use client";
import { useEffect } from "react";
import { ThemeProvider } from "next-themes";
import { Toaster } from "sonner";
import { AuthProvider } from "./auth-provider";
import { StepUpProvider } from "./step-up";

function ServiceWorkerRegistrar() {
  useEffect(() => {
    if ("serviceWorker" in navigator && window.isSecureContext) {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => undefined);
    }
  }, []);
  return null;
}

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      <AuthProvider>
        <StepUpProvider>
          {children}
          <ServiceWorkerRegistrar />
          <Toaster position="top-center" toastOptions={{ className: "!rounded-sm !border !border-border !bg-popover !text-popover-foreground" }} />
        </StepUpProvider>
      </AuthProvider>
    </ThemeProvider>
  );
}
