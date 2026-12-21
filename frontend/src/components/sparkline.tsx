"use client";
/**
 * Live trend sparkline. One series → no legend; 2px line, recessive grid, setpoint as a
 * dashed reference line with a direct label, crosshair + tooltip on hover/touch.
 */
import { useMemo, useRef, useState } from "react";
import { fmtValue } from "@/lib/format";

interface Props {
  data: [number, number][]; // [epoch seconds, value]
  setpoint?: number | null;
  units?: string;
  discrete?: boolean;
  height?: number;
  label: string;
}

export function Sparkline({ data, setpoint, units = "", discrete = false, height = 72, label }: Props) {
  const ref = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  const W = 320;
  const H = height;
  const PAD = { l: 4, r: 40, t: 6, b: 6 };

  const geo = useMemo(() => {
    if (data.length < 2) return null;
    const xs = data.map((d) => d[0]);
    const ys = data.map((d) => d[1]);
    let lo = Math.min(...ys, setpoint ?? Infinity);
    let hi = Math.max(...ys, setpoint ?? -Infinity);
    if (discrete) {
      lo = 0;
      hi = 1;
    }
    if (hi - lo < 1e-6) {
      hi += 1;
      lo -= 1;
    }
    const padY = (hi - lo) * 0.1;
    lo -= padY;
    hi += padY;
    const x0 = xs[0];
    const x1 = xs[xs.length - 1] === x0 ? x0 + 1 : xs[xs.length - 1];
    const sx = (x: number) => PAD.l + ((x - x0) / (x1 - x0)) * (W - PAD.l - PAD.r);
    const sy = (y: number) => PAD.t + (1 - (y - lo) / (hi - lo)) * (H - PAD.t - PAD.b);
    let d = "";
    data.forEach(([x, y], i) => {
      if (i === 0) d += `M${sx(x).toFixed(1)},${sy(y).toFixed(1)}`;
      else if (discrete) d += `H${sx(x).toFixed(1)}V${sy(y).toFixed(1)}`;
      else d += `L${sx(x).toFixed(1)},${sy(y).toFixed(1)}`;
    });
    return { d, sx, sy, lo, hi };
  }, [data, setpoint, discrete, H]);

  if (!geo) {
    return (
      <div className="grid h-[72px] place-items-center rounded-sm border border-dashed text-xs text-muted-foreground">
        Collecting trend…
      </div>
    );
  }

  const onMove = (clientX: number) => {
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    const x = ((clientX - r.left) / r.width) * W;
    let best = 0;
    let bestDist = Infinity;
    data.forEach(([t], i) => {
      const dist = Math.abs(geo.sx(t) - x);
      if (dist < bestDist) {
        bestDist = dist;
        best = i;
      }
    });
    setHover(best);
  };

  const last = data[data.length - 1];
  const h = hover !== null ? data[hover] : null;

  return (
    <figure className="relative">
      <svg
        ref={ref}
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        className="block h-[72px] w-full touch-none"
        role="img"
        aria-label={`${label} trend, last ${data.length} samples, latest ${fmtValue(last[1], units, discrete)}`}
        onPointerMove={(e) => onMove(e.clientX)}
        onPointerDown={(e) => onMove(e.clientX)}
        onPointerLeave={() => setHover(null)}
      >
        <line x1={PAD.l} x2={W - PAD.r} y1={H - PAD.b} y2={H - PAD.b} stroke="var(--chart-grid)" strokeWidth={1} vectorEffect="non-scaling-stroke" />
        {setpoint !== undefined && setpoint !== null && !discrete && (
          <>
            <line
              x1={PAD.l}
              x2={W - PAD.r}
              y1={geo.sy(setpoint)}
              y2={geo.sy(setpoint)}
              stroke="var(--muted-foreground)"
              strokeDasharray="4 3"
              strokeWidth={1}
              vectorEffect="non-scaling-stroke"
            />
          </>
        )}
        <path d={geo.d} fill="none" stroke="var(--chart-line)" strokeWidth={2} strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
        {h && (
          <line x1={geo.sx(h[0])} x2={geo.sx(h[0])} y1={PAD.t} y2={H - PAD.b} stroke="var(--muted-foreground)" strokeWidth={1} vectorEffect="non-scaling-stroke" />
        )}
      </svg>
      {setpoint !== undefined && setpoint !== null && !discrete && (
        <span className="pointer-events-none absolute right-0 text-[10px] text-muted-foreground tabular" style={{ top: `calc(${(geo.sy(setpoint) / H) * 100}% - 7px)` }}>
          SP {setpoint}
        </span>
      )}
      {h && (
        <div className="pointer-events-none absolute -top-7 left-1/2 -translate-x-1/2 rounded-sm border bg-popover px-2 py-0.5 text-xs tabular">
          {fmtValue(h[1], units, discrete)} · {new Date(h[0] * 1000).toLocaleTimeString([], { hour12: false })}
        </div>
      )}
    </figure>
  );
}
