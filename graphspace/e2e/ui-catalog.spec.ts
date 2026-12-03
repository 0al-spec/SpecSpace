import { expect, test } from "@playwright/test";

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

test("Control-drag moves and persists the visible refinement subgraph", async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.goto("/dev/ui-catalog#spec-graph-layout");
  const canvas = page.locator("#spec-graph-layout").getByRole("region", { name: "SpecGraph canvas" });
  const node = (id: string) => canvas.locator(`.react-flow__node[data-id="SG-SPEC-SAMPLE-${id}"]`);
  const root = node("ROOT");
  const child = node("RUNTIME");
  const related = node("EVIDENCE");
  await expect(root).toBeVisible();

  const point = (item: typeof root) =>
    item.evaluate((element) => {
      const matrix = new DOMMatrixReadOnly((element as HTMLElement).style.transform);
      return { x: matrix.m41, y: matrix.m42 };
    });
  const drag = async (control: boolean, duringDrag?: () => Promise<void>) => {
    const box = await root.boundingBox();
    if (!box) throw new Error("The graph root is not visible");
    const x = box.x + box.width / 2;
    const y = box.y + box.height / 2;
    if (control) await page.keyboard.down("Control");
    await page.mouse.move(x, y);
    await page.mouse.down();
    try {
      await page.mouse.move(x + 65, y + 50, { steps: 8 });
      await duringDrag?.();
    } finally {
      await page.mouse.up();
      if (control) await page.keyboard.up("Control");
    }
  };

  const start = await point(root);
  const childStart = await point(child);
  const relatedStart = await point(related);
  await drag(true, async () => {
    await expect.poll(() => point(child)).not.toEqual(childStart);
  });
  await expect.poll(() => point(root)).not.toEqual(start);
  const movedRoot = await point(root);
  const movedChild = await point(child);
  expect(movedChild.x - childStart.x).toBeCloseTo(movedRoot.x - start.x, 2);
  expect(movedChild.y - childStart.y).toBeCloseTo(movedRoot.y - start.y, 2);
  expect(await point(related)).toEqual(relatedStart);

  await page.reload();
  await expect.poll(() => point(root)).toEqual(movedRoot);
  await expect.poll(() => point(child)).toEqual(movedChild);
  await drag(false);
  await expect.poll(() => point(root)).not.toEqual(movedRoot);
  expect(await point(child)).toEqual(movedChild);
  expect(await point(related)).toEqual(relatedStart);
});
