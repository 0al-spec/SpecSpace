import { expect, test } from "@playwright/test";

test("scenario catalog shows native steps and Gherkin example tables at a narrow width", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 860 });
  await page.goto("/dev/ui-catalog#spec-scenarios");
  const catalog = page.locator("#spec-scenarios");
  await expect(catalog.getByRole("heading", { name: "Open the tray" })).toBeVisible();
  await expect(catalog.getByText("TRAY-01", { exact: true })).toBeVisible();
  await expect(
    catalog.getByRole("listitem").filter({ hasText: "When I open the tray" }).last(),
  ).toBeVisible();

  const scenario = catalog.locator("summary").filter({ hasText: "Подписать лоток" });
  await expect(scenario).toContainText("@TRAY-02");
  const exampleRegion = catalog.getByRole("region", { name: "Примеры" });
  const examples = exampleRegion.getByRole("table", { name: "Примеры" });
  await expect(examples.getByRole("columnheader", { name: "цвет" })).toBeVisible();
  await expect(examples.getByRole("cell", { name: "<b>синий</b>" })).toBeVisible();
  await expect(examples.locator("b")).toHaveCount(0);
  expect(await exampleRegion.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(
    true,
  );
  const { content, window } = await page.evaluate(() => ({
    content: document.documentElement.scrollWidth,
    window: innerWidth,
  }));
  expect(content).toBeLessThanOrEqual(window);

  await scenario.press("Enter");
  await expect(examples).toBeHidden();
  await scenario.press("Enter");
  await expect(examples).toBeVisible();

  const source = catalog.getByRole("region", { name: "Gherkin source" });
  await expect(source).toBeHidden();
  await catalog.locator("summary").filter({ hasText: "Gherkin source" }).press("Enter");
  await expect(source).toContainText("# language: ru");
  await expect(source).toContainText("| <b>синий</b>");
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
