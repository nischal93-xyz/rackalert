/**
 * Slice 6 acceptance flow:
 * login -> enable 2FA -> trigger P1 Critical leak -> HMI updates in < 2 s ->
 * step-up 2FA acknowledge -> audit log shows it -> clear -> alarm returns to normal.
 */
import { expect, test } from "@playwright/test";
import { apiPost, codeAhead, enableTwoFactorViaUi, signUpViaUi } from "./helpers";

test("critical leak: <2 s HMI update, step-up ack, audit, clear", async ({ page }, testInfo) => {
  const email = `e2e-${testInfo.project.name}-${Date.now()}@example.com`;
  await signUpViaUi(page, email, `E2E ${testInfo.project.name}`);
  const secret = await enableTwoFactorViaUi(page);

  // Start from a clean plant, and use a leak zone whose alarm is Normal (earlier runs or
  // other users may have left a zone unacknowledged on a shared stack).
  await apiPost(page, "/api/sim/faults", undefined, "DELETE");
  const all: { tag: string; asset: string; state: string }[] = await (
    await page.request.get("/api/alarms?include_normal=true")
  ).json();
  const zone = all.find((a) => a.tag.includes("-LEAK-") && a.state === "normal");
  test.skip(!zone, "no leak zone in Normal state on this stack");
  const LEAK_TARGET = zone!.asset;
  const LEAK_TAG = zone!.tag;

  // Overview screen, live.
  await page.goto("/hmi");
  await expect(page.getByTestId("live-status")).toHaveAttribute("data-status", "live");
  const tile = page.locator(`[data-testid="hmi-tile"][data-asset="${LEAK_TARGET}"]`);
  await expect(tile).toHaveAttribute("data-alarm", "none", { timeout: 15_000 });

  // Inject the leak and time how long the HMI takes to show it.
  const t0 = Date.now();
  const inj = await apiPost(page, "/api/sim/faults", { type: "leak", target: LEAK_TARGET });
  expect(inj.status()).toBe(201);
  await expect(tile).toHaveAttribute("data-alarm", "P1", { timeout: 2_000 });
  const hmiLatency = Date.now() - t0;
  const seenAt = await page.evaluate((tag) => window.__rackalert?.alarmSeenAt[tag], LEAK_TAG);
  testInfo.annotations.push({ type: "latency", description: `inject -> HMI ${hmiLatency} ms (SSE event at +${(seenAt ?? 0) - t0} ms)` });
  console.log(`[${testInfo.project.name}] inject -> HMI tile P1: ${hmiLatency} ms`);
  expect(hmiLatency).toBeLessThan(2_000);

  // Banner flashes with the critical alarm.
  await expect(page.getByTestId("alarm-banner")).toHaveAttribute("data-state", "unacked");
  await expect(page.getByTestId("alarm-banner")).toContainText("Leak detected");

  // One tap from the tile to the detail sheet.
  await tile.click();
  await expect(page).toHaveURL(new RegExp(`tag=${LEAK_TAG.replace(/\./g, "\\.")}`));
  const sheet = page.getByTestId("alarm-detail");
  await expect(sheet).toBeVisible();
  await expect(sheet).toContainText("Active Unacked");
  await expect(sheet).toContainText("Critical: actions require 2FA confirmation");

  // Acknowledge -> step-up dialog. A wrong code is rejected first.
  await sheet.getByPlaceholder("Comment (optional)").fill("E2E: dispatching tech to zone 3");
  await sheet.getByTestId("ack-button").click();
  const dialog = page.getByTestId("step-up-dialog");
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Authenticator code or recovery code").fill("000000");
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(dialog.getByRole("alert")).toContainText("didn't match");
  await dialog.getByLabel("Authenticator code or recovery code").fill(codeAhead(secret, 1));
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(dialog).toBeHidden();
  await expect(sheet).toContainText("Active Acked");
  await expect(sheet.getByTestId("alarm-history")).toContainText(/acknowledged/i);

  // Audit trail: step-up verified + acknowledgement flagged as 2FA.
  await page.goto("/security#audit");
  const ackRow = page.locator('[data-testid="audit-row"][data-action="alarm.acknowledge"]').first();
  await expect(ackRow).toBeVisible();
  await expect(ackRow).toContainText(LEAK_TAG);
  await expect(ackRow.getByLabel("Verified with 2FA")).toBeVisible();
  await expect(page.locator('[data-testid="audit-row"][data-action="auth.step_up"]').first()).toBeVisible();
  await expect(page.getByTestId("chain-status")).toContainText("Chain intact");

  // Clear the fault: acked alarm returns straight to Normal and leaves the queue.
  const clr = await apiPost(page, "/api/sim/faults", undefined, "DELETE");
  expect(clr.ok()).toBeTruthy();
  await page.goto("/alarms");
  await expect(page.locator(`[data-testid="alarm-row"][data-tag="${LEAK_TAG}"]`)).toHaveCount(0, { timeout: 5_000 });
  const detail = await (await page.request.get(`/api/alarms/${LEAK_TAG}`)).json();
  expect(detail.state).toBe("normal");
  expect(detail.history.map((h: { kind: string }) => h.kind)).toEqual(
    expect.arrayContaining(["activated", "acknowledged", "cleared"])
  );
});

test("2FA is required at sign-in once enrolled", async ({ page }, testInfo) => {
  const email = `e2e-login-${testInfo.project.name}-${Date.now()}@example.com`;
  await signUpViaUi(page, email, "E2E Login");
  const secret = await enableTwoFactorViaUi(page);
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("e2e-correct-horse-battery");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByLabel("Authenticator code")).toBeVisible();
  await page.getByLabel("Authenticator code").fill(codeAhead(secret, 1));
  await page.getByRole("button", { name: "Verify and sign in" }).click();
  await expect(page).toHaveURL(/\/alarms/);
  await expect(page.getByTestId("live-status")).toHaveAttribute("data-status", "live");
});
