import { expect, test } from "@playwright/test";

test("scenario catalog previews native steps and literal Gherkin at a narrow width", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 860 });
  await page.goto("/dev/ui-catalog#spec-scenarios");
  const catalog = page.locator("#spec-scenarios");
  await expect(catalog.getByRole("heading", { name: "TRAY-01 Open the tray" })).toBeVisible();
  await expect(
    catalog.getByRole("listitem").filter({ hasText: "When I open the tray" }).last(),
  ).toBeVisible();

  const disclosure = catalog.getByText("Linked Gherkin", { exact: true });
  const preview = catalog.getByRole("region", { name: "Gherkin preview" });
  await expect(preview).toContainText("# language: ru");
  await expect(preview).toContainText("| <b>синий</b>");
  await expect(preview.locator("b")).toHaveCount(0);
  expect(await preview.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(true);
  const { content, window } = await page.evaluate(() => ({
    content: document.documentElement.scrollWidth,
    window: innerWidth,
  }));
  expect(content).toBeLessThanOrEqual(window);

  await disclosure.focus();
  await page.keyboard.press("Enter");
  await expect(preview).toBeHidden();
  await page.keyboard.press("Enter");
  await expect(preview).toBeVisible();
});

for (const width of [390, 1600]) {
  test(`spec graph fixture stays inside its catalog section at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/dev/ui-catalog#spec-graph-layout");
    const section = page.locator("#spec-graph-layout");
    const canvas = section.getByRole("region", { name: "SpecGraph canvas" });
    await expect(canvas).toBeVisible();
    const geometry = await canvas.evaluate((element) => {
      const canvasRect = element.getBoundingClientRect();
      const parentRect = element.parentElement!.getBoundingClientRect();
      return {
        position: getComputedStyle(element).position,
        top: canvasRect.top,
        bottom: canvasRect.bottom,
        parentTop: parentRect.top,
        parentBottom: parentRect.bottom,
        height: canvasRect.height,
      };
    });
    expect(geometry.position).toBe("absolute");
    expect(geometry.height).toBeCloseTo(520, 0);
    expect(geometry.top).toBeCloseTo(geometry.parentTop, 0);
    expect(geometry.bottom).toBeCloseTo(geometry.parentBottom, 0);
    await page.getByRole("button", { name: "Dagre layout preset" }).click();
    await expect(canvas).toHaveAttribute("data-layout-preset", "dagre");
    await expect(page.locator("#ontology-explorer")).toBeVisible();
  });
}
