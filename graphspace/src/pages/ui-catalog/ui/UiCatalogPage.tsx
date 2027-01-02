import { lazy, Suspense } from "react";
import { SpecGraphCanvas, SAMPLE_SPEC_GRAPH } from "@/widgets/spec-graph-canvas";
import { SpecScenarios } from "@/widgets/spec-inspector";
import type { SpecNodeScenarioProjection } from "@/shared/spec-graph-contract";
import {
  OntologyExplorerFixture,
  OntologyMembershipFixture,
  OntologyFoundationInspectorFixture,
} from "@/widgets/ontology-explorer";
import { OperatorAccessNotice } from "@/widgets/operator-access-notice";
import { Panel } from "@/shared/ui/panel";
import { PanelBtn } from "@/shared/ui/panel-btn";
import styles from "./UiCatalogPage.module.css";
import {
  CanonicalDecisionsPanel,
  type ProductWorkspaceDecisions,
} from "@/widgets/canonical-decisions";

const decisionFixture: ProductWorkspaceDecisions = {
  status: "available",
  available: true,
  workspace_id: "team-decision-log",
  decisions: [
    {
      id: "DEC-001",
      key: "decision.workspace-read-model",
      title: "Publish canonical Decisions as a read-only workspace view",
      status: "reviewed",
      created_at: "2026-09-24T00:00:00Z",
      updated_at: "2026-09-24T00:00:00Z",
      revision: 1,
      statement: "Keep canonical Decision identity and provenance visible in Product Workspace.",
      rationale: "The legacy SpecSpace graph requires a different node contract.",
      provenance: { authority: "product-owner", authored_by: "workspace-team" },
      source_ref: "specs/nodes/DEC-001.yaml",
      source_sha256: "a".repeat(64),
    },
  ],
};

const utilityPanelComponentItems = [
  "Report status row",
  "Rail width preview",
  "Fullscreen overlay preview",
] as const;

const scenarioFixtures: SpecNodeScenarioProjection[] = [
  {
    schema_version: "spec_node_scenarios/v1",
    state: "present",
    source: {
      kind: "specgraph_native",
      ref: "specification.bdd_scenarios",
      sha256: "0".repeat(64),
    },
    native: [
      {
        id: "TRAY-01",
        scenario: "Open the tray",
        steps: ["Given an empty tray", "When I open the tray", "Then the tray is visible"],
      },
    ],
  },
  {
    schema_version: "spec_node_scenarios/v1",
    state: "present",
    source: { kind: "linked_gherkin", ref: "tray_examples", sha256: "1".repeat(64) },
    gherkin_preview:
      "# language: ru\nФункционал: Маркировка лотков\n" +
      "  @TRAY-02\n  Структура сценария: Подписать лоток\n" +
      "    Когда я задаю цвет <цвет>\n" +
      "    Тогда на лотке видна метка <цвет>\n\n" +
      "    Примеры:\n" +
      "      | цвет         | подпись |\n" +
      "      | <b>синий</b> | назначение_синего_лотка_для_очень_длинной_синтетической_метки |\n",
  },
];

const ProductLensFixtures = import.meta.env.SPECSPACE_PILOT_DEV
  ? lazy(() => import("./ProductLensFixtures"))
  : null;

const catalogSections = [
  {
    id: "spec-graph-layout",
    title: "SpecGraph layout",
    status: "active",
    href: "#spec-graph-layout",
    items: ["Layout presets"],
  },
  ...(import.meta.env.SPECSPACE_PILOT_DEV
    ? [
        {
          id: "product-lenses",
          title: "Product lenses",
          status: "active",
          href: "#product-lenses",
          items: ["Playback", "Quality"],
        },
      ]
    : []),
  {
    id: "ontology-explorer",
    title: "Ontology Explorer",
    status: "active",
    href: "#ontology-explorer",
    items: ["Compiler projection"],
  },
  {
    id: "spec-scenarios",
    title: "Spec scenarios",
    status: "active",
    href: "#spec-scenarios",
    items: ["SpecGraph BDD", "Linked Gherkin"],
  },
  {
    id: "utility-panel-components",
    title: "Utility panel components",
    status: "active",
    href: "/dev/idea-to-spec-fixtures",
    items: utilityPanelComponentItems,
  },
  {
    id: "shared-primitives",
    title: "Shared primitives",
    status: "seed",
    href: "#shared-primitives",
    items: ["Panel", "PanelBtn", "Overlay anchor"],
  },
] as const;

export function UiCatalogPage() {
  return (
    <main className={styles.page}>
      <header className={styles.masthead}>
        <div>
          <span className={styles.kicker}>SpecSpace UI catalog</span>
          <h1 className={styles.title}>Design system workbench</h1>
          <p className={styles.subtitle}>
            Dev-only catalog for isolating UI primitives and domain composites before they are
            promoted into production surfaces.
          </p>
        </div>
        <dl className={styles.summary} aria-label="Catalog summary">
          <div className={styles.summaryItem}>
            <dt>Scope</dt>
            <dd>dev route</dd>
          </div>
          <div className={styles.summaryItem}>
            <dt>Fixtures</dt>
            <dd>read-only</dd>
          </div>
          <div className={styles.summaryItem}>
            <dt>Layers</dt>
            <dd>pages / shared</dd>
          </div>
        </dl>
      </header>

      <div className={styles.layout}>
        <nav className={styles.nav} aria-label="UI catalog sections">
          <span className={styles.navLabel}>Catalog sections</span>
          <div className={styles.navList}>
            {catalogSections.map((section) => (
              <a className={styles.navLink} href={`#${section.id}`} key={section.id}>
                {section.title}
              </a>
            ))}
          </div>
        </nav>

        <div className={styles.content}>
          <section className={styles.section} id="spec-graph-layout">
            <div className={styles.sectionHeader}>
              <h2 className={styles.sectionTitle}>SpecGraph layout</h2>
            </div>
            <div className={styles.graphFixture}>
              <SpecGraphCanvas
                className={styles.graphFixtureCanvas}
                state={{ kind: "idle", source: "sample", data: SAMPLE_SPEC_GRAPH }}
              />
            </div>
          </section>
          {ProductLensFixtures && (
            <section className={styles.section} id="product-lenses">
              <Suspense fallback={null}>
                <ProductLensFixtures />
              </Suspense>
            </section>
          )}
          <section className={styles.section} id="ontology-explorer">
            <div className={styles.sectionHeader}>
              <h2 className={styles.sectionTitle}>Ontology Explorer</h2>
              <span className={styles.badge}>real compiler projection · read only</span>
            </div>
            <OntologyExplorerFixture />
          </section>
          <section className={styles.section} id="spec-scenarios">
            <div className={styles.sectionHeader}>
              <h2 className={styles.sectionTitle}>Spec scenarios</h2>
            </div>
            <Panel tone="default" padding="sm" className={styles.scenarioFixture}>
              {scenarioFixtures.map((projection) => (
                <SpecScenarios
                  key={"source" in projection ? projection.source.ref : projection.state}
                  projection={projection}
                />
              ))}
            </Panel>
          </section>
          <section className={styles.section} id="ontology-membership">
            <div className={styles.sectionHeader}>
              <h2 className={styles.sectionTitle}>Ontology actions and fields</h2>
            </div>
            <OntologyMembershipFixture />
          </section>
          <section className={styles.section} id="ontology-foundation-inspector">
            <div className={styles.sectionHeader}>
              <h2 className={styles.sectionTitle}>Ontology foundation inspector</h2>
            </div>
            <OntologyFoundationInspectorFixture />
          </section>
          <section className={styles.section} id="utility-panel-components">
            <div className={styles.sectionHeader}>
              <div>
                <span className={styles.sectionKicker}>Domain composites</span>
                <h2 className={styles.sectionTitle}>Utility panel components</h2>
              </div>
              <a className={styles.sectionAction} href="/dev/idea-to-spec-fixtures">
                Open fixture gallery
              </a>
              <a className={styles.sectionAction} href="/dev/idea-to-spec-fixtures?view=authoring">
                Specification authoring
              </a>
            </div>
            <div className={styles.cardGrid}>
              {utilityPanelComponentItems.map((item) => (
                <a
                  className={styles.catalogCard}
                  href={`/dev/idea-to-spec-fixtures#${fixtureAnchor(item)}`}
                  key={item}
                >
                  <span className={styles.cardTitle}>{item}</span>
                  <span className={styles.cardMeta}>Team Decision fixture</span>
                </a>
              ))}
            </div>
          </section>

          <section className={styles.section} id="shared-primitives">
            <div className={styles.sectionHeader}>
              <div>
                <span className={styles.sectionKicker}>Shared UI</span>
                <h2 className={styles.sectionTitle}>Shared primitives</h2>
              </div>
              <span className={styles.badge}>seed</span>
            </div>
            <div className={styles.primitiveGrid}>
              <Panel tone="strong" padding="sm" className={styles.primitivePanel}>
                <span className={styles.cardTitle}>Panel</span>
                <span className={styles.cardMeta}>strong / sm</span>
              </Panel>
              <Panel tone="default" padding="sm" className={styles.primitivePanel}>
                <span className={styles.cardTitle}>Panel</span>
                <span className={styles.cardMeta}>default / sm</span>
              </Panel>
              <div className={styles.buttonSet} role="group" aria-label="Panel button examples">
                <PanelBtn title="Default panel button" aria-label="Default panel button">
                  +
                </PanelBtn>
                <PanelBtn active title="Active panel button" aria-label="Active panel button">
                  *
                </PanelBtn>
                <PanelBtn
                  badge={3}
                  title="Panel button with badge"
                  aria-label="Panel button with badge"
                >
                  i
                </PanelBtn>
              </div>
            </div>
          </section>

          <section className={styles.section} id="operator-access-notice">
            <h2 className={styles.sectionTitle}>Operator access notice</h2>
            <OperatorAccessNotice href="/api/v1/operator-session?return_to=%2Fworkspace" />
          </section>

          <section className={styles.section} id="canonical-decisions">
            <div className={styles.sectionHeader}>
              <div>
                <span className={styles.sectionKicker}>Product Workspace surface</span>
                <h2 className={styles.sectionTitle}>Canonical decisions</h2>
              </div>
              <span className={styles.badge}>fixture</span>
            </div>
            <CanonicalDecisionsPanel
              url="/fixture"
              artifactContentUrl="/fixture"
              fixture={decisionFixture}
            />
          </section>
        </div>
      </div>
    </main>
  );
}

function fixtureAnchor(label: string): string {
  switch (label) {
    case "Report status row":
      return "report-status-row";
    case "Rail width preview":
      return "team-decision-rail";
    case "Fullscreen overlay preview":
      return "team-decision-overlay";
    default:
      return "utility-panel-components";
  }
}
