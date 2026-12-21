export {};
declare global {
  interface Window {
    __rackalert?: { alarmSeenAt: Record<string, number>; latencies: number[] };
  }
}
