import { useState } from "react";
import { Panel } from "@/shared/ui/panel";
import styles from "./OperatorAccessNotice.module.css";

export function OperatorAccessNotice({ href }: Readonly<{ href: string }>) {
  const [dismissed, setDismissed] = useState(false);
  if (dismissed) return null;

  return (
    <Panel tone="muted" padding="sm" className={styles.panel}>
      <button
        type="button"
        className={styles.close}
        aria-label="Dismiss operator access notice"
        onClick={() => setDismissed(true)}
      >
        ×
      </button>
      <div className={styles.operatorAccessNotice}>
        <span>
          <strong>Operator access required</strong>
          <small>Authenticate to open private workspace state and managed actions.</small>
        </span>
        <a className={styles.operatorAccessButton} href={href}>
          Authenticate operator
        </a>
      </div>
    </Panel>
  );
}
