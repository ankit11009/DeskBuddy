import { queryOptions, useQuery, type QueryClient } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import { authRequest, sessionEpoch, subscribeSession, type Profile } from "./api";

export const keys = {
  overview: ["overview"] as const, conversations: ["conversations"] as const, tasks: ["tasks"] as const,
  documents: ["documents"] as const, memory: ["memories"] as const, integrations: ["integrations"] as const,
  approvals: ["approvals"] as const,
};

export type Connection = { id: string; email: string; status: string; capabilities: string[]; scopes: string[] };
export type EmailVerification = {
  email: string; verified: boolean; delivery: "local_inbox" | "email" | "unavailable";
};
export type Connections = {
  enabled: boolean; writes_enabled: boolean; redirect_uri?: string;
  email_verification: EmailVerification; items: Connection[];
};
export const connections = queryOptions({
  queryKey: keys.integrations, queryFn: ({ signal }) => authRequest<Connections>("/integrations", { signal }),
});

export function useProfile() {
  const epoch = useSyncExternalStore(subscribeSession, sessionEpoch, () => 0);
  return useQuery({ queryKey: ["profile", epoch], queryFn: ({ signal }) => authRequest<Profile>("/users/me", { signal }), retry: false });
}

export function invalidate(client: QueryClient, ...domains: (keyof typeof keys)[]) {
  for (const domain of domains) void client.invalidateQueries({ queryKey: keys[domain] });
}
