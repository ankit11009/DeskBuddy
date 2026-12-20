import { Suspense } from "react";
import { Loading } from "@/components/ui/states";
import { IntegrationsWorkspace } from "@/features/integrations/workspace";

export default function IntegrationsPage() {
  return <Suspense fallback={<Loading label="Loading integrations" />}><IntegrationsWorkspace /></Suspense>;
}
