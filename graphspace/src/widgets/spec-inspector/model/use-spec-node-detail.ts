import { useEffect, useState } from "react";
import { fetchSpecNodeDetail, type SpecNodeDetailFetchResult } from "./load-spec-node-detail";

export type UseSpecNodeDetailState = { kind: "loading" } | SpecNodeDetailFetchResult;

type Options = {
  nodeId: string;
  url?: string;
  fetcher?: typeof fetch;
};

type ScopedDetail = Options & { state: UseSpecNodeDetailState };

export function useSpecNodeDetail({ nodeId, url, fetcher }: Options): UseSpecNodeDetailState {
  const [detail, setDetail] = useState<ScopedDetail | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    const publish = (state: UseSpecNodeDetailState) => {
      if (!cancelled) setDetail({ nodeId, url, fetcher, state });
    };
    publish({ kind: "loading" });

    fetchSpecNodeDetail({
      nodeId,
      url,
      fetcher,
      signal: controller.signal,
    })
      .then(publish)
      .catch((error: unknown) => {
        if (error instanceof Error && error.name === "AbortError") return;
        publish({
          kind: "network-error",
          message: error instanceof Error ? error.message : "Network error",
          error,
        });
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [nodeId, url, fetcher]);

  return detail?.nodeId === nodeId && detail.url === url && detail.fetcher === fetcher
    ? detail.state
    : { kind: "loading" };
}
