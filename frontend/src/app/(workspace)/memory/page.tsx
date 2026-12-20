import { Suspense } from "react";
import { Loading } from "@/components/ui/states";
import { MemoryWorkspace } from "@/features/memory/workspace";

export default function MemoryPage() {
  return <Suspense fallback={<Loading label="Loading memories" />}><MemoryWorkspace /></Suspense>;
}
