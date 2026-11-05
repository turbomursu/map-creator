import { test, expect } from "@playwright/test";

test("real Shortbread base and OBF features display and export offline", async ({ page }) => {
  test.setTimeout(120_000);
  const external: string[] = [];
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (["http:", "https:"].includes(url.protocol) && url.hostname !== "127.0.0.1") {
      external.push(url.href);
      return route.abort("blockedbyclient");
    }
    return route.continue();
  });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /A closer look/ })).toBeVisible();
  const library = await page.request.get("/api/library");
  const sources = await library.json();
  const base = sources.find((source: { kind: string }) => source.kind === "base");
  const obf = sources.find((source: { kind: string }) => source.kind === "obf");
  expect(base.schema).toBe("Shortbread 1.0");
  expect(obf.version).toBe(2);
  // The native picker alone is replaced. Both records refer to actual registered format fixtures.
  await page.route("**/api/library/import/base", route => route.fulfill({ json: [base] }));
  await page.route("**/api/library/import/obf", route => route.fulfill({ json: [obf] }));
  await page.getByRole("button", { name: "Open Shortbread MBTiles", exact: true }).click();
  await expect(page.getByText("Local archive tiles loaded", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Add local OBF", exact: true }).click();
  await page.locator('input[type="file"]').setInputFiles({
    name: "region.geojson", mimeType: "application/geo+json",
    buffer: Buffer.from(JSON.stringify({ type: "Polygon", coordinates: [[
      [7.419, 43.732], [7.425, 43.732], [7.425, 43.737], [7.419, 43.737], [7.419, 43.732],
    ]] })),
  });
  await page.getByLabel("Map name").fill("Shortbread and OBF workspace");
  await page.getByLabel("Min zoom", { exact: true }).fill("13");
  await page.getByRole("button", { name: "Review region export", exact: true }).click();
  await expect(page.getByText("LOCAL EXPORT REVIEW", { exact: true })).toBeVisible();
  await expect(page.getByText("Base exports copy whole intersecting tiles", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Build region workspace", exact: true }).click();
  await expect(page.locator(".job-panel .state")).toHaveText("ready", { timeout: 90_000 });
  await page.getByRole("button", { name: "Preview workspace", exact: true }).click();
  await expect(page.getByText(/Local archive tiles loaded.*OBF features/)).toBeVisible();
  await expect(page.getByTestId("visible-base")).toHaveText(/^[1-9]\d* base features visible/);
  await expect(page.getByTestId("visible-obf")).toHaveText(/^[1-9]\d* OBF features visible/);
  await expect(page.getByRole("checkbox", { name: "Show OBF overlay" })).toBeChecked();
  await page.getByRole("checkbox", { name: "Show OBF overlay" }).uncheck();
  await expect(page.getByTestId("visible-obf")).toHaveText(/^0 OBF features visible/);
  await page.getByRole("checkbox", { name: "Show OBF overlay" }).check();
  await expect(page.getByTestId("visible-obf")).toHaveText(/^[1-9]\d* OBF features visible/);
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export ZIP", exact: true }).click();
  expect((await download).suggestedFilename()).toBe("map.zip");
  const geojson = page.waitForEvent("download");
  await page.getByRole("link", { name: "OBF GeoJSON", exact: true }).click();
  expect((await geojson).suggestedFilename()).toBe("overlay.geojson");
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(errors).toEqual([]);
  expect(external).toEqual([]);
  await page.locator(".sidebar").evaluate(element => { element.scrollTop = 0; });
  await page.screenshot({ path: "../.tools/shortbread-obf-workspace.png", fullPage: true });
});
