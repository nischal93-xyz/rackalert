"use client";
/**
 * Live data store fed by the API's Server-Sent Events stream (/api/stream).
 * A tiny external store consumed via useSyncExternalStore — no global state library.
 */
import { useSyncExternalStore } from "react";
import type { Alarm, Incident, PointValue } from "./types";

export interface Flash {
  tag: string;
  priority: number;
  description: string;
  at: number;
}

export interface LiveState {
  status: "connecting" | "live" | "offline";
  alarms: Record<string, Alarm>;
  points: Record<string, PointValue>;
  incidents: Incident[];
  lastAlarmLatencyMs: number | null;
  lastTelemetryLatencyMs: number | null;
  lastEventAt: number | null;
  flash: Flash | null;
  version: number;
}

const initial: LiveState = {
  status: "connecting",
  alarms: {},
  points: {},
  incidents: [],
  lastAlarmLatencyMs: null,
  lastTelemetryLatencyMs: null,
  lastEventAt: null,
  flash: null,
  version: 0,
};

let state: LiveState = initial;
const listeners = new Set<() => void>();
let source: EventSource | null = null;
let refs = 0;
let retryTimer: ReturnType<typeof setTimeout> | null = null;

declare global {
  interface Window {
    __rackalert?: { alarmSeenAt: Record<string, number>; latencies: number[] };
  }
}

function set(patch: Partial<LiveState>) {
  state = { ...state, ...patch, version: state.version + 1 };
  listeners.forEach((l) => l());
}

function record(tag: string, latencyMs: number | null) {
  if (typeof window === "undefined") return;
  window.__rackalert ??= { alarmSeenAt: {}, latencies: [] };
  window.__rackalert.alarmSeenAt[tag] = Date.now();
  if (latencyMs !== null) window.__rackalert.latencies.push(latencyMs);
}

function handle(type: string, data: any) {
  const now = Date.now();
  switch (type) {
    case "snapshot": {
      const alarms: Record<string, Alarm> = {};
      for (const a of data.alarms as Alarm[]) alarms[a.tag] = a;
      const points: Record<string, PointValue> = {};
      for (const p of data.points as PointValue[]) points[p.point] = p;
      set({ alarms, points, status: "live", lastEventAt: now });
      break;
    }
    case "telemetry": {
      const points = { ...state.points };
      let lat: number | null = null;
      for (const p of data.points as PointValue[]) {
        points[p.point] = p;
        lat = Math.max(0, now - p.ts * 1000);
      }
      set({ points, lastTelemetryLatencyMs: lat, lastEventAt: now });
      break;
    }
    case "alarm": {
      const a = data.alarm as Alarm;
      const ev = data.event as { kind: string; annunciate: boolean; to_state: string };
      const lat = data.source_ts ? Math.max(0, now - data.source_ts * 1000) : null;
      record(a.tag, lat);
      const patch: Partial<LiveState> = {
        alarms: { ...state.alarms, [a.tag]: a },
        lastAlarmLatencyMs: lat,
        lastEventAt: now,
      };
      if (ev.annunciate && ev.to_state === "active_unacked") {
        patch.flash = { tag: a.tag, priority: a.priority, description: a.description, at: now };
      }
      set(patch);
      break;
    }
    case "escalations":
      set({ incidents: data.incidents as Incident[] });
      break;
  }
}

function connect() {
  if (source || typeof window === "undefined") return;
  set({ status: "connecting" });
  const es = new EventSource("/api/stream", { withCredentials: true });
  source = es;
  for (const type of ["snapshot", "telemetry", "alarm", "escalations", "page"]) {
    es.addEventListener(type, (e) => {
      try {
        handle(type, JSON.parse((e as MessageEvent).data));
      } catch {
        /* ignore malformed frame */
      }
    });
  }
  es.onerror = () => {
    set({ status: "offline" });
    if (es.readyState === EventSource.CLOSED) {
      source = null;
      if (refs > 0 && !retryTimer) {
        retryTimer = setTimeout(() => {
          retryTimer = null;
          connect();
        }, 3000);
      }
    }
  };
}

export function retain() {
  refs += 1;
  connect();
  return () => {
    refs -= 1;
    if (refs <= 0) {
      source?.close();
      source = null;
      state = initial;
    }
  };
}

export function reconnect() {
  source?.close();
  source = null;
  connect();
}

export function dismissFlash() {
  set({ flash: null });
}

export function upsertAlarm(a: Alarm) {
  set({ alarms: { ...state.alarms, [a.tag]: a } });
}

export function useLive<T>(selector: (s: LiveState) => T): T {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => selector(state),
    () => selector(initial)
  );
}

export const PRIORITY_ORDER = (a: Alarm, b: Alarm) =>
  a.priority - b.priority ||
  (a.active_since ? Date.parse(a.active_since) : Infinity) - (b.active_since ? Date.parse(b.active_since) : Infinity);
