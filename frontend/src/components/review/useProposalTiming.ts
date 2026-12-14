import { useEffect, useRef, type RefObject } from "react";

import type { ReviewItemOut } from "../../api/types.gen";
import { apiWrite } from "../../lib/fetch";

// One batch per direction. Serialize changes so a quick scroll back cannot
// leave the earlier pause as the server's final state.
function visibilityTracker() {
  let pending = Promise.resolve();
  const send = (ids: string[], visible: boolean) => {
    if (!ids.length) return;
    pending = pending
      .then(async () => {
        await apiWrite({
          kind: "create",
          method: "POST",
          path: "/review/shown",
          idempotencyKey: crypto.randomUUID(),
          body: { ids, visible },
        });
      })
      .catch(() => {
        // Measurement is best effort. It must never block a decision.
      });
  };
  const targets = new Map<Element, string>();
  const visible = new Set<string>();
  const observer = new IntersectionObserver((entries) => {
    const start: string[] = [];
    const pause: string[] = [];
    for (const entry of entries) {
      const id = targets.get(entry.target);
      if (!id || visible.has(id) === entry.isIntersecting) continue;
      if (entry.isIntersecting) {
        start.push(id);
        visible.add(id);
      } else {
        pause.push(id);
        visible.delete(id);
      }
    }
    if (!document.hidden) {
      send(start, true);
      send(pause, false);
    }
  });
  const toggle = () => {
    send([...visible], !document.hidden);
  };
  document.addEventListener("visibilitychange", toggle);
  return {
    // Keep tracking unchanged cards across live refreshes and decisions.
    update(items: ReviewItemOut[], cards: Map<string, HTMLElement>) {
      const removed: string[] = [];
      for (const [node, id] of targets) {
        if (cards.get(id) === node) continue;
        observer.unobserve(node);
        targets.delete(node);
        if (visible.delete(id)) removed.push(id);
      }
      if (!document.hidden) send(removed, false);
      for (const item of items) {
        if (item.kind !== "proposal") continue;
        const node = cards.get(item.id);
        if (!node || targets.has(node)) continue;
        targets.set(node, item.id);
        observer.observe(node);
      }
    },
    close() {
      observer.disconnect();
      targets.clear();
      document.removeEventListener("visibilitychange", toggle);
      send([...visible], false);
    },
  };
}

export function useProposalTiming(
  items: ReviewItemOut[],
  cards: RefObject<Map<string, HTMLElement>>,
) {
  const tracker = useRef<ReturnType<typeof visibilityTracker> | null>(null);
  const enabled = items.some((item) => item.kind === "proposal");
  useEffect(() => {
    if (!enabled || typeof IntersectionObserver === "undefined") return;
    tracker.current = visibilityTracker();
    return () => {
      tracker.current?.close();
      tracker.current = null;
    };
  }, [enabled]);
  useEffect(() => {
    tracker.current?.update(items, cards.current);
  }, [items, cards]);
}
