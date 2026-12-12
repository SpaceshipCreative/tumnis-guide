import { expect, seedUser, test, totp } from "./fixtures";

test(
  "T-P0-13-30 sign-in explains the requested TOTP format and accepts grouped digits",
  { tag: ["@SEC-1", "@FR-9.2", "@P0-13"] },
  async ({ seededApp, page }) => {
    const user = seedUser();
    await page.goto(`${seededApp.baseURL}/login`);
    await page.getByLabel("Email").fill(user.email);
    await page.getByLabel("Password").fill(user.password);
    await page.getByRole("button", { name: "Sign in" }).click();

    const field = page.getByLabel("Authentication code");
    const verify = page.getByRole("button", { name: "Verify" });
    let attempts = 0;
    page.on("request", (request) => {
      if (new URL(request.url()).pathname === "/v1/auth/totp") attempts++;
    });
    await field.fill("EXAMPLESETUPKEY");
    await verify.click();
    await expect(page.getByRole("alert")).toContainText(/setup key/i);
    await expect(field).toBeFocused();
    await expect(field).toHaveAccessibleDescription(/6-digit.*authenticator/i);
    expect(attempts).toBe(0);

    const code = totp(user.totpSecret, new Date());
    await field.fill(` ${code.slice(0, 3)}\u202f${code.slice(3)} `);
    await expect(page.getByRole("alert")).toHaveCount(0);
    await verify.click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByRole("main")).toBeVisible();
    expect(attempts).toBe(1);
  },
);
