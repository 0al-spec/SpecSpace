import type { SpecNodeScenarioProjection } from "@/shared/spec-graph-contract";
import {
  outlineGherkin,
  splitScenarioStep,
  type BodyBlock,
  type Step,
} from "../model/gherkin-outline";
import inspectorStyles from "./SpecInspector.module.css";
import styles from "./SpecScenarios.module.css";

/* eslint jsx-a11y/no-noninteractive-tabindex: ["error", { "roles": ["region"] }] -- Keep labelled overflow regions keyboard-scrollable. */

const findingMessages = {
  size_limit: "The scenario preview exceeds the size limit.",
  source_unavailable: "The published scenario source could not be read.",
  source_mismatch: "The scenario source does not match this spec revision.",
  invalid_source: "The published scenario source is invalid.",
  invalid_selection: "The linked Gherkin block could not be selected.",
  invalid_projection: "This scenario preview has an unsupported format.",
} as const;

export function SpecScenarios({
  projection,
}: Readonly<{
  projection?: SpecNodeScenarioProjection;
}>) {
  if (!projection || projection.state === "absent") return null;
  const origin = "gherkin_preview" in projection ? "Linked Gherkin" : "SpecGraph BDD";

  return (
    <section className={inspectorStyles.section} aria-label="Scenarios">
      <div className={styles.header}>
        <h3 className={inspectorStyles.sectionTitle}>Scenarios</h3>
        {"source" in projection && <span className={styles.origin}>{origin}</span>}
      </div>
      {projection.state === "empty" && <p className={styles.note}>No scenarios declared</p>}
      {"finding" in projection && (
        <p className={styles.note}>
          Scenarios unavailable. {findingMessages[projection.finding.code]}
        </p>
      )}
      {"native" in projection && (
        <ul className={styles.cards}>
          {projection.native.map(({ id, scenario, steps }) => (
            <li className={styles.card} key={id}>
              <div className={styles.cardHeader}>
                {scenario && <span className={styles.tags}>{id}</span>}
                <h4 className={styles.title}>{scenario ?? id}</h4>
              </div>
              <div className={styles.body}>
                <ScenarioSteps steps={steps.map(splitScenarioStep)} />
              </div>
            </li>
          ))}
        </ul>
      )}
      {"gherkin_preview" in projection && <LinkedPreview source={projection.gherkin_preview} />}
    </section>
  );
}

type OutlineSection = NonNullable<ReturnType<typeof outlineGherkin>>["sections"][number];

function LinkedPreview({ source }: Readonly<{ source: string }>) {
  const outline = outlineGherkin(source);
  const firstScenario = outline?.sections.findIndex(({ intro }) => !intro);
  return (
    <>
      {outline && (
        <div className={styles.cards} lang={outline.language}>
          {outline.sections.map((section, index) => (
            <OutlineCard key={index} section={section} initiallyOpen={index === firstScenario} />
          ))}
        </div>
      )}
      <details className={styles.source} open={!outline}>
        <summary className={styles.sourceToggle}>Gherkin source</summary>
        <div className={styles.sourceScroll} role="region" aria-label="Gherkin source" tabIndex={0}>
          <pre>{source}</pre>
        </div>
      </details>
    </>
  );
}

function OutlineCard({
  section,
  initiallyOpen,
}: Readonly<{ section: OutlineSection; initiallyOpen: boolean }>) {
  const caption = [section.keyword, ...section.tags].filter(Boolean).join(" · ");
  if (section.intro) {
    return (
      <div className={styles.intro}>
        {caption && <p className={styles.tags}>{caption}</p>}
        {section.title && <h4 className={styles.title}>{section.title}</h4>}
        <ScenarioBody blocks={section.body} />
      </div>
    );
  }

  return (
    <details className={styles.card} open={initiallyOpen}>
      <summary className={styles.cardToggle}>
        <span>
          {caption && <span className={styles.tags}>{caption}</span>}
          <span className={styles.title}>{section.title || section.keyword}</span>
        </span>
      </summary>
      <div className={styles.body}>
        <ScenarioBody blocks={section.body} />
      </div>
    </details>
  );
}

function ScenarioSteps({ steps }: Readonly<{ steps: Step[] }>) {
  return (
    <ol className={styles.steps}>
      {steps.map(({ keyword, text }, index) => (
        <li className={styles.step} key={index}>
          {keyword && <strong className={styles.keyword}>{keyword}</strong>}
          {keyword && !/^\s/.test(text) && " "}
          {text}
        </li>
      ))}
    </ol>
  );
}

function ScenarioBody({ blocks }: Readonly<{ blocks: BodyBlock[] }>) {
  return blocks.map((block, index) => {
    switch (block.kind) {
      case "steps":
        return <ScenarioSteps key={index} steps={block.steps} />;
      case "table":
        return <ScenarioTable key={index} rows={block.rows} caption={block.caption} />;
      case "text":
        return (
          <p className={styles.note} key={index}>
            {block.text}
          </p>
        );
    }
  });
}

function ScenarioTable({ rows, caption }: Readonly<{ rows: string[][]; caption?: string }>) {
  const [first, ...rest] = rows;
  const heading = caption?.replace(/:$/, "");
  const body = caption ? rest : rows;
  return (
    <div
      className={styles.tableScroll}
      role="region"
      aria-label={heading ?? "Scenario table"}
      tabIndex={0}
    >
      <table className={styles.table}>
        {heading && <caption>{heading}</caption>}
        {heading && (
          <thead>
            <tr>
              {first.map((cell, index) => (
                <th scope="col" key={index}>
                  {cell}
                </th>
              ))}
            </tr>
          </thead>
        )}
        <tbody>
          {body.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
