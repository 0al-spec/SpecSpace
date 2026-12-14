import { useEffect, useMemo, useState } from "react";
import { resolveWorkspaceLauncherItems } from "./workspace-catalog";
import type { SpecSpaceWorkspace } from "./workspace-route";

export function useWorkspaceLauncherItems(workspace: SpecSpaceWorkspace) {
  const [catalog, setCatalog] = useState<unknown>(null);

  useEffect(() => {
    const controller = new AbortController();
    void fetch("/api/v1/workspaces", { signal: controller.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((result: unknown) => {
        if (!controller.signal.aborted) setCatalog(result);
      })
      .catch(() => {
        // Built-in routes and the current workspace remain available offline.
      });
    return () => controller.abort();
  }, []);

  return useMemo(() => resolveWorkspaceLauncherItems(workspace, catalog), [workspace, catalog]);
}
