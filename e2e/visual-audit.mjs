// Visual audit: screenshots every screen at desktop (1280x800) and phone (390x844),
// light and dark, into docs/screenshots/. Usage:
//   BASE_URL=http://localhost:3000 node visual-audit.mjs
import { chromium } from "@playwright/test";
import * as OTPAuth from "otpauth";
import { mkdirSync } from "node:fs";

const BASE = process.env.BASE_URL ?? "http://localhost:3000";
const OUT = process.env.OUT_DIR ?? "../docs/screenshots";
mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? "chrome" });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
const page = await ctx.newPage();
const email = `audit-${Date.now()}@example.com`;
const password = "visual-audit-passphrase-42";

const csrf = async () => (await ctx.cookies()).find((c) => c.name === "ra_csrf")?.value ?? "";
const post = async (path, data, method = "POST") =>
  page.request.fetch(`${BASE}${path}`, { method, data, headers: { "X-CSRF-Token": await csrf() } });

// Account + 2FA via the UI API (same origin)
await page.request.post(`${BASE}/api/auth/signup`, { data: { email, password, display_name: "Avery Ops" } });
await page.request.post(`${BASE}/api/auth/login`, { data: { email, password } });
const setup = await (await post("/api/auth/2fa/setup")).json();
const totp = new OTPAuth.TOTP({ secret: OTPAuth.Secret.fromBase32(setup.secret) });
await post("/api/auth/2fa/enable", { code: totp.generate() });
const me = await (await page.request.get(`${BASE}/api/auth/me`)).json();

// A realistic standing-alarm picture
await post("/api/sim/faults", null, "DELETE");
for (const [type, target] of [
  ["leak", "DH1-LEAK-Z3"],
  ["crac_fan_fail", "DH2-CRAC-03"],
  ["ups_on_battery", "PLANT-UPS-B"],
  ["filter_clog", "PLANT-AHU-01"],
  ["comm_loss", "NET-GW-MODBUS-01"],
]) {
  await post("/api/sim/faults", { type, target });
}
await post(`/api/roster/1`, {
  name: "Critical alarms",
  priorities: [1],
  steps: [{ user_id: me.id, delay_s: 0, label: "Primary" }],
  code: totp.generate({ timestamp: Date.now() + 30000 }), // next step: replay-safe
}, "PUT");
await page.waitForTimeout(12000); // let ramps cross their setpoints

const shots = [
  ["alarms", "/alarms"],
  ["alarm-detail", "/alarms?tag=DH1-LEAK-Z3.Detected.ALM"],
  ["hmi", "/hmi"],
  ["oncall", "/oncall"],
  ["security", "/security"],
];
for (const theme of ["light", "dark"]) {
  for (const [vw, vh, label] of [[1280, 800, "desktop"], [390, 844, "phone"]]) {
    await page.setViewportSize({ width: vw, height: vh });
    await page.emulateMedia({ colorScheme: theme });
    for (const [name, path] of shots) {
      await page.goto(`${BASE}${path}`);
      await page.evaluate((t) => localStorage.setItem("theme", t), theme);
      await page.reload();
      await page.waitForSelector('[data-testid="live-status"][data-status="live"]', { timeout: 10000 });
      await page.waitForTimeout(name === "hmi" ? 1500 : 800);
      await page.screenshot({ path: `${OUT}/${name}-${label}-${theme}.png`, fullPage: false, animations: "disabled" });
    }
  }
}
await post("/api/sim/faults", null, "DELETE"); // leave the plant healthy
await browser.close();
console.log("screenshots written to", OUT);
