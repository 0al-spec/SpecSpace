import { expect, test } from "@playwright/test";

for (const width of [390, 1440]) {
  test(`playback lenses follow only the selected activation at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 880 });
    await page.goto("/dev/ui-catalog#product-lenses");
    const panels = page.locator("#product-lenses").getByRole("region", { name: "Product lenses" });
    const playback = panels.first();
    const activation = playback.getByRole("combobox", { name: "Activation" });
    await expect(activation).toHaveValue("B1");
    await expect(playback.getByRole("button")).toHaveCount(7);
    await expect(playback).toContainText("Mismatch · L8 First frame");

    await playback.getByRole("button", { name: "Intent" }).press("Enter");
    await expect(playback).toContainText("Adopted rule");
    await expect(playback).toContainText("Proposal only");
    await expect(playback).toContainText("Accept any later frame");
    await expect(playback).toContainText("Criterion violated");
    await playback.getByRole("button", { name: "Verification" }).press("Enter");
    await expect(playback).toContainText("Test passed");
    await playback.getByRole("button", { name: "Runtime" }).press("Space");
    await expect(playback).toContainText("Play input 42 s");
    await expect(playback).toContainText("Criterion violated");
    await playback.getByText("Sources and policy").press("Enter");
    await expect(playback.getByText("/activations/3")).toBeVisible();
    await expect(playback.getByText("op-4", { exact: true })).toBeVisible();

    await activation.selectOption("A2");
    await expect(playback.getByText("Build A", { exact: false }).first()).toContainText("op-5");
    await expect(playback).not.toContainText("op-4");
    await expect(playback).toContainText("Criterion met");
    await expect(playback.getByRole("button", { name: "Runtime" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await activation.selectOption("releaseOnly");
    await expect(playback).toContainText("First gap · L4 Launch");
    await expect(playback).not.toContainText("op-5");
    await activation.selectOption("B-off");
    await expect(playback).toContainText("Unavailable · L5 Exposure");
    await expect(playback).toContainText("Outcome not evaluated");

    const quality = panels.last();
    await expect(quality).toContainText("0 measured");
    await quality.getByRole("combobox").selectOption("B1");
    await expect(quality).toContainText("incompatible");
    await expect(quality).not.toContainText("0 measured");
    await expect(quality).toContainText("Criterion violated");
    expect(await quality.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  });
}
