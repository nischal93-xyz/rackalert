import { expect, type Page } from "@playwright/test";
import * as OTPAuth from "otpauth";

export const PASSWORD = "e2e-correct-horse-battery";

export function totpFor(secret: string) {
  return new OTPAuth.TOTP({ secret: OTPAuth.Secret.fromBase32(secret), digits: 6, period: 30 });
}

/** A code for the *next* 30 s step. The server accepts ±1 step of drift but never a
 *  step at or before the last one used, so this lets a test perform several 2FA
 *  confirmations in a row without sleeping and without tripping replay protection. */
export function codeAhead(secret: string, steps: number) {
  return totpFor(secret).generate({ timestamp: Date.now() + steps * 30_000 });
}

export async function csrfHeaders(page: Page) {
  const c = (await page.context().cookies()).find((x) => x.name === "ra_csrf");
  return { "X-CSRF-Token": c?.value ?? "" };
}

export async function apiPost(page: Page, path: string, data?: unknown, method = "POST") {
  const r = await page.request.fetch(path, { method, data, headers: await csrfHeaders(page) });
  return r;
}

/** Sign up through the UI and land on the 2FA enrollment prompt. */
export async function signUpViaUi(page: Page, email: string, name: string) {
  await page.goto("/login");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Display name").fill(name);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/security\?enroll=1/);
}

/** Enrol TOTP through the UI; returns the shared secret. */
export async function enableTwoFactorViaUi(page: Page): Promise<string> {
  await page.getByTestId("start-2fa").click();
  await expect(page.getByAltText("QR code for your authenticator app")).toBeVisible();
  const secret = (await page.getByTestId("totp-secret").innerText()).trim();
  await page.getByLabel("Code", { exact: true }).fill(totpFor(secret).generate());
  await page.getByTestId("confirm-2fa").click();
  await expect(page.getByTestId("recovery-codes")).toBeVisible();
  await expect(page.getByTestId("recovery-codes").locator("li")).toHaveCount(10);
  await page.getByRole("button", { name: "I saved them" }).click();
  await expect(page.getByTestId("2fa-status")).toHaveText(/On/);
  return secret;
}
