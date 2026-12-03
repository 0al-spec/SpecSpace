/* eslint jsx-a11y/no-noninteractive-tabindex: ["error", { "roles": ["region"] }] -- The labelled overflow region needs keyboard scrolling. */
import type { SpecNodeScenarioProjection } from "@/shared/spec-graph-contract";
import styles from "./SpecInspector.module.css";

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

  return (
    <section className={styles.section} aria-label="Scenarios">
      <h3 className={styles.sectionTitle}>Scenarios</h3>
      {projection.state === "empty" && (
        <p className={styles.scenarioOrigin}>No scenarios declared</p>
      )}
      {"finding" in projection && (
        <p className={styles.scenarioOrigin}>
          Scenarios unavailable. {findingMessages[projection.finding.code]}
        </p>
      )}
      {"native" in projection && (
        <>
          <p className={styles.scenarioOrigin}>SpecGraph BDD</p>
          <ul className={styles.scenarioList}>
            {projection.native.map(({ id, scenario, steps }) => (
              <li className={styles.scenarioItem} key={id}>
                <h4 className={styles.scenarioTitle}>
                  {scenario && (
                    <>
                      <code>{id}</code>{" "}
                    </>
                  )}
                  {scenario ?? id}
                </h4>
                <ol className={styles.scenarioSteps}>
                  {steps.map((step, index) => (
                    <li key={index}>{step}</li>
                  ))}
                </ol>
              </li>
            ))}
          </ul>
        </>
      )}
      {"gherkin_preview" in projection && (
        <details className={styles.gherkin} open>
          <summary className={styles.gherkinToggle}>Linked Gherkin</summary>
          <div
            className={styles.gherkinScroll}
            role="region"
            aria-label="Gherkin preview"
            tabIndex={0}
          >
            <pre>{projection.gherkin_preview}</pre>
          </div>
        </details>
      )}
    </section>
  );
}
