import { useCallback, useEffect, useState } from "react";
import { api } from "../api/api";

const PAGE = 100;

/** Paged conversation (REP-06): newest page first, "load earlier" pages back in time. */
export function useComments<T extends { id: string; created_at: string }>(ticketKey: string) {
  const [items, setItems] = useState<T[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const base = `/api/v1/tickets/${encodeURIComponent(ticketKey)}/comments?limit=${PAGE}`;

  useEffect(() => {
    let live = true;
    setLoading(true);
    api<T[]>(base).then((page) => {
      if (!live) return;
      setItems(page);
      setHasMore(page.length === PAGE);
    }).finally(() => live && setLoading(false));
    return () => { live = false; };
  }, [base, tick]);

  const loadEarlier = useCallback(async () => {
    if (!items.length) return;
    const page = await api<T[]>(`${base}&before=${encodeURIComponent(items[0].created_at)}`);
    setItems((cur) => [...page, ...cur]);
    setHasMore(page.length === PAGE);
  }, [base, items]);

  return { data: items, loading, hasMore, loadEarlier, reload: () => setTick((t) => t + 1) };
}
