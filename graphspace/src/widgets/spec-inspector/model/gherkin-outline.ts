export type Step = { keyword: string; text: string };

export type BodyBlock =
  | { kind: "steps"; steps: Step[] }
  | { kind: "text"; text: string }
  | { kind: "table"; rows: string[][]; caption?: string };

type SourceSection = {
  keyword: string;
  title: string;
  tags: string[];
  lines: string[];
};

const dialects = {
  en: {
    section: /^(Feature|Background|Scenario Outline|Scenario Template|Scenario|Example):/,
    step: /^(Given|When|Then|And|But|\*)(?=\s)/,
    examples: /^(Examples|Scenarios):/,
    feature: /^Feature$/,
  },
  ru: {
    section:
      /^(Функционал|Функциональность|Функция|Свойство|Предыстория|Контекст|Структура сценария|Сценарий|Пример):/,
    step: /^(Дано|Допустим|Пусть|Когда|Если|То|Тогда|И|К тому же|Также|Но|А|\*)(?=\s)/,
    examples: /^Примеры:/,
    feature: /^(Функционал|Функциональность|Функция|Свойство)$/,
  },
};

type Dialect = (typeof dialects)["en"];

function detectDialect(lines: string[]) {
  const language = lines.find((line) => /^#\s*language:/.test(line));
  const code = language?.slice(language.indexOf(":") + 1).trim() ?? "en";
  if (code === "en") return { code, grammar: dialects.en, language };
  if (code === "ru") return { code, grammar: dialects.ru, language };
  return null;
}

function tableBlock(lines: string[], caption?: string): BodyBlock {
  const simple = lines.every(
    (line) => line.length > 1 && line.endsWith("|") && !line.includes("\\"),
  );
  if (lines.length && simple) {
    const rows = lines.map((line) =>
      line
        .slice(1, -1)
        .split("|")
        .map((cell) => cell.trim()),
    );
    if (rows.every((row) => row.length === rows.at(0)?.length)) {
      return { kind: "table", rows, caption };
    }
  }
  return { kind: "text", text: (caption ? [caption, ...lines] : lines).join("\n") };
}

function asStep(line: string, keyword: string): Step {
  return { keyword, text: line.slice(keyword.length).trimStart() };
}

export function splitScenarioStep(line: string): Step {
  const match = dialects.en.step.exec(line) ?? dialects.ru.step.exec(line);
  const keyword = match?.[1] ?? "";
  return { keyword, text: line.slice(keyword.length) };
}

function appendLine(blocks: BodyBlock[], line: string, grammar: Dialect) {
  const match = grammar.step.exec(line);
  if (!match) {
    blocks.push({ kind: "text", text: line });
    return;
  }
  const step = asStep(line, match[1]);
  const last = blocks.at(-1);
  if (last?.kind === "steps") last.steps.push(step);
  else blocks.push({ kind: "steps", steps: [step] });
}

function readBody(lines: string[], grammar: Dialect): BodyBlock[] {
  const blocks: BodyBlock[] = [];
  let rows: string[] = [];
  let caption: string | undefined;
  for (const line of [...lines, ""]) {
    if (line.startsWith("|")) {
      rows.push(line);
      continue;
    }
    if (rows.length || caption) {
      blocks.push(tableBlock(rows, caption));
      rows = [];
      caption = undefined;
    }
    if (grammar.examples.test(line)) caption = line;
    else if (line) appendLine(blocks, line, grammar);
  }
  return blocks;
}

export function outlineGherkin(source: string) {
  const lines = source
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const dialect = detectDialect(lines);
  if (!dialect || lines.some((line) => /^(?:"""|\x60{3}|Rule:|Правило:)/.test(line))) return null;

  const preamble: SourceSection = { keyword: "", title: "", tags: [], lines: [] };
  const sections: SourceSection[] = [preamble];
  let current = preamble;
  for (const line of lines) {
    if (line === dialect.language) continue;
    const heading = dialect.grammar.section.exec(line);
    if (!heading) {
      current.lines.push(line);
      continue;
    }
    const tags: string[] = [];
    while (current.lines.at(-1)?.startsWith("@")) {
      const tagLine = current.lines.pop();
      if (tagLine) tags.unshift(tagLine);
    }
    current = {
      keyword: heading[1],
      title: line.slice(heading[0].length).trimStart(),
      tags,
      lines: [],
    };
    sections.push(current);
  }

  if (sections.length < 2) return null;
  return {
    language: dialect.code,
    sections: sections
      .filter(({ keyword, lines }) => keyword || lines.length)
      .map(({ lines, ...section }) => ({
        ...section,
        intro: !section.keyword || dialect.grammar.feature.test(section.keyword),
        body: readBody(lines, dialect.grammar),
      })),
  };
}
