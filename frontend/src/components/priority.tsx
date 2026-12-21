import { cn } from "@/lib/utils";

/*
 * Priority is never encoded by colour alone: every indicator carries the P-number and
 * label, and each tier has its own shape (ISA-101 redundant coding):
 *   P1 ◆ diamond   P2 ▲ triangle   P3 ■ square   P4 ● circle
 */
const FILL = {
  1: "bg-p1 text-p1-foreground border-p1",
  2: "bg-p2 text-p2-foreground border-p2",
  3: "bg-p3 text-p3-foreground border-[color-mix(in_srgb,var(--p3)_60%,black)]",
  4: "bg-p4 text-p4-foreground border-p4",
} as const;

const LABEL = { 1: "Critical", 2: "High", 3: "Medium", 4: "Low" } as const;

export function PriorityShape({ priority, className }: { priority: 1 | 2 | 3 | 4; className?: string }) {
  const color = { 1: "var(--p1)", 2: "var(--p2)", 3: "var(--p3)", 4: "var(--p4)" }[priority];
  const stroke = "var(--foreground)";
  return (
    <svg viewBox="0 0 12 12" className={cn("size-3 shrink-0", className)} aria-hidden>
      {priority === 1 && <path d="M6 0.6 11.4 6 6 11.4 0.6 6Z" fill={color} />}
      {priority === 2 && <path d="M6 1 11.2 10.8H0.8Z" fill={color} />}
      {priority === 3 && <rect x="1.5" y="1.5" width="9" height="9" fill={color} stroke={stroke} strokeOpacity={0.35} />}
      {priority === 4 && <circle cx="6" cy="6" r="4.8" fill={color} />}
    </svg>
  );
}

export function PriorityBadge({
  priority,
  compact = false,
  blink = false,
  className,
}: {
  priority: 1 | 2 | 3 | 4;
  compact?: boolean;
  blink?: boolean;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex h-5 items-center gap-1 rounded-sm border px-1.5 text-[11px] font-semibold uppercase leading-none tracking-wide tabular",
        FILL[priority],
        blink && "unack-blink",
        className
      )}
      aria-label={`Priority ${priority} ${LABEL[priority]}`}
    >
      P{priority}
      {!compact && <span className="font-medium normal-case tracking-normal">{LABEL[priority]}</span>}
    </span>
  );
}

const STATE_STYLE: Record<string, string> = {
  active_unacked: "border-foreground text-foreground font-semibold",
  active_acked: "border-border text-foreground",
  cleared_unacked: "border-dashed border-foreground text-foreground",
  shelved: "border-border text-muted-foreground bg-muted",
  normal: "border-transparent text-muted-foreground",
};

export function StateBadge({ state, label }: { state: string; label: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-5 items-center rounded-sm border px-1.5 text-[11px] leading-none whitespace-nowrap",
        STATE_STYLE[state] ?? STATE_STYLE.normal
      )}
    >
      {label}
    </span>
  );
}
