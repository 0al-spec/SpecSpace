import { describe, expect, it } from "vitest";
import { outlineGherkin, splitScenarioStep } from "../model/gherkin-outline";

describe("Gherkin display outline", () => {
  it("keeps authored headings, repeated steps, tags and example cells in order", () => {
    const outline = outlineGherkin(
      [
        "# language: ru",
        "Функционал: Лотки",
        "@labels @local",
        "Структура сценария: Подписать лоток",
        "Когда я задаю цвет <цвет>",
        "Когда я задаю цвет <цвет>",
        "Тогда метка доступна",
        "Примеры:",
        "| цвет | метка |",
        "| синий | <b>Вход</b> |",
        "Сценарий: Снять метку",
        "Тогда метки нет",
      ].join("\r\n"),
    );

    expect(outline?.language).toBe("ru");
    expect(outline?.sections.map(({ title }) => title)).toEqual([
      "Лотки",
      "Подписать лоток",
      "Снять метку",
    ]);
    expect(outline?.sections[1]).toMatchObject({
      keyword: "Структура сценария",
      tags: ["@labels @local"],
      body: [
        {
          kind: "steps",
          steps: [
            { keyword: "Когда", text: "я задаю цвет <цвет>" },
            { keyword: "Когда", text: "я задаю цвет <цвет>" },
            { keyword: "Тогда", text: "метка доступна" },
          ],
        },
        {
          kind: "table",
          caption: "Примеры:",
          rows: [
            ["цвет", "метка"],
            ["синий", "<b>Вход</b>"],
          ],
        },
      ],
    });
  });

  it.each([
    "# language: fr\nFonctionnalité: Boîte",
    "Feature: Tray\nRule: Empty tray",
    'Feature: Tray\nScenario: Capture\nThen I see\n"""\nScenario: A literal\n"""',
  ])("leaves unsupported input in the raw source view", (source) => {
    expect(outlineGherkin(source)).toBeNull();
  });

  it("preserves escaped table rows as literal text in the outline", () => {
    const outline = outlineGherkin("Scenario Outline: Tray\nExamples:\n| text |\n| one \\| two |");
    expect(outline?.sections[0]?.body).toEqual([
      { kind: "text", text: "Examples:\n| text |\n| one \\| two |" },
    ]);
  });

  it("keeps non-keyword native text intact", () => {
    expect(splitScenarioStep("A check without a keyword")).toEqual({
      keyword: "",
      text: "A check without a keyword",
    });
  });
});
