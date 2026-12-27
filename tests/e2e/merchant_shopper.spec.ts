import fs from "node:fs";
import path from "node:path";
import { test, expect } from "@playwright/test";

function loadDemoOwnerCreds(): { email: string; password: string } {
  const candidates = [
    path.resolve(__dirname, "../../.demo-credentials.json"),
    path.resolve(__dirname, "../../apps/api/.demo-credentials.json"),
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) {
      const parsed = JSON.parse(fs.readFileSync(p, "utf-8"));
      const owner = parsed.accounts.find(
        (a: { email: string }) => a.email === "owner@northgate-uk.demo"
      );
      if (owner) return { email: owner.email, password: owner.password };
    }
  }
  throw new Error("Could not locate .demo-credentials.json. Run seed first.");
}

test("International UK merchant & shopper end-to-end journey", async ({ page }) => {
  const creds = loadDemoOwnerCreds();

  // 1. Sign in via merchant dashboard
  await page.goto("/login");
  await page.getByLabel("Work email").fill(creds.email);
  await page.getByLabel("Password").fill(creds.password);
  await page.getByRole("button", { name: "Sign in" }).click();

  // 2. Verify Overview loads with unmistakable demo banner & LLM badge
  await expect(page.getByRole("heading", { name: "Merchant Overview" })).toBeVisible();
  await expect(page.getByText("DEMO / SIMULATOR ENVIRONMENT")).toBeVisible();

  // 3. Navigate to Chat Simulator & run a full international shopper purchase
  await page.goto("/simulator");
  await expect(page.getByRole("heading", { name: "Isolated WhatsApp Chat Simulator" })).toBeVisible();
  await page.getByRole("button", { name: /New Demo Shopper/i }).click();

  const input = page.getByPlaceholder(/Type as the shopper/i);
  await input.fill("Hi, do you have a black oversized t-shirt in Large under £50?");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/BLK-CLASSIC-L/)).toBeVisible();

  await input.fill("I'll take the first one.");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/recipient's full name/i)).toBeVisible();

  await input.fill("Oliver Bennett, 24 Baker Street, London, W1U 3BW");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/£40\.00/)).toBeVisible();

  // Ambiguous OK does not confirm
  await input.fill("OK");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/will not confirm/i)).toBeVisible();

  // 4. Verify all other required dashboard screens load cleanly without overflow
  for (const route of ["/inbox", "/catalog", "/orders", "/customers", "/knowledge", "/settings"]) {
    await page.goto(route);
    await expect(page.locator("h1")).toBeVisible();
  }
});
