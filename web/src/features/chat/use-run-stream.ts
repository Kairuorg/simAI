import { useCallback, useEffect, useRef, useState } from "react";
import { applyEvent, initialRun, subscribeRun, type RunView } from "./run-stream";

/**
 * Follow one run over SSE. `resume()` re-opens the stream after the last seen event
 * (used after an approval decision, when the server continues the run).
 */
export function useRunStream(runId: string | null): {
  view: RunView | null;
  resume: () => void;
  lost: boolean;
} {
  const [view, setView] = useState<RunView | null>(null);
  const [epoch, setEpoch] = useState(0);
  const [lostFor, setLostFor] = useState<string | null>(null);
  const lastSeq = useRef(0);
  const current = view && view.runId === runId ? view : null;

  useEffect(() => {
    lastSeq.current = current?.lastSeq ?? 0;
  });

  useEffect(() => {
    if (!runId) return;
    return subscribeRun(
      runId,
      lastSeq.current,
      (event) =>
        setView((prev) =>
          applyEvent(prev && prev.runId === runId ? prev : initialRun(runId), event),
        ),
      () => setLostFor(runId),
    );
  }, [runId, epoch]);

  const resume = useCallback(() => setEpoch((n) => n + 1), []);
  return { view: current, resume, lost: lostFor !== null && lostFor === runId };
}
