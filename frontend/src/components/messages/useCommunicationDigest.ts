import { useQuery } from "@tanstack/react-query";

import { planningGetCommunicationDigestOptions } from "../../api/@tanstack/react-query.gen";

export const replyStatusLabels = { unavailable: "Unavailable" };

/** Live events handle edits. The workspace date can change with no event at all. */
export function useCommunicationDigest(enabled = true) {
  return useQuery({
    ...planningGetCommunicationDigestOptions(),
    enabled,
    refetchOnMount: ({ state }) =>
      state.data && Date.parse(state.data.refresh_at) <= Date.now()
        ? "always"
        : true,
    refetchOnWindowFocus: ({ state }) =>
      state.data && Date.parse(state.data.refresh_at) <= Date.now()
        ? "always"
        : false,
    refetchInterval: ({ state }) => {
      if (!state.data) return false;
      const delay = Date.parse(state.data.refresh_at) - Date.now();
      // An ahead-of-server clock must not cause a loop of immediate retries.
      return delay > 0 ? delay + 100 : 60_000;
    },
  });
}
