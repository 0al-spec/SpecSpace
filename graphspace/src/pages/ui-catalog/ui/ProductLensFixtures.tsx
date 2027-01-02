import { ProductLenses } from "@/widgets/spec-inspector";
import { measuredProjection, sampleProjection } from "@/entities/player-rollout";
import styles from "./UiCatalogPage.module.css";
import fixtures from "./ProductLensFixtures.module.css";

export default function ProductLensFixtures() {
  return (
    <>
      <div className={styles.sectionHeader}>
        <h2 className={styles.sectionTitle}>Product lenses</h2>
        <span className={styles.badge}>Synthetic pilot · read only</span>
      </div>
      <div className={fixtures.lensGallery}>
        <div>
          <h3 className={styles.cardTitle}>Resume across two builds</h3>
          <ProductLenses
            data={sampleProjection()}
            proposedEdit="Accept any later frame that matches the requested position."
          />
        </div>
        <div>
          <h3 className={styles.cardTitle}>SIB fixture · A measured, B incompatible</h3>
          <ProductLenses data={measuredProjection()} initialLens="Quality" initialActivation="A1" />
        </div>
      </div>
    </>
  );
}
