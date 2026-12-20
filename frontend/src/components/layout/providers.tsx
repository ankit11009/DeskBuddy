"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThemeProvider } from "next-themes";
import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { Toaster, toast } from "sonner";
import { ApiError, subscribeSession } from "@/lib/api";

const Drafts = createContext<Map<string, string> | null>(null);

export function useDrafts() {
  const store = useContext(Drafts);
  if (!store) throw new Error("Missing AppProviders");
  return store;
}

export function AppProviders({ children }: { children: ReactNode }) {
  const chat = usePathname() === "/chat";
  const [drafts] = useState(() => new Map<string, string>());
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: {
    staleTime: 20_000, retry: (attempt, error) => attempt < 1 && !(error instanceof ApiError && error.status < 500),
  } } }));
  useEffect(() => subscribeSession(() => {
    client.clear();
    drafts.clear();
    toast.dismiss();
  }), [client, drafts]);

  return <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
    <QueryClientProvider client={client}><Drafts.Provider value={drafts}>{children}</Drafts.Provider>
      <Toaster position={chat ? "top-right" : "bottom-right"} closeButton
        mobileOffset={chat ? { top: 123, right: 12, left: 12 } : undefined}
        toastOptions={{ style: { background: "var(--surface)", color: "var(--text)", borderColor: "var(--border)" } }} />
    </QueryClientProvider>
  </ThemeProvider>;
}
