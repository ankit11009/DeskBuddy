import { Suspense } from "react";
import { Loading } from "@/components/ui/states";
import ChatWorkspace from "./workspace";

export default function ChatPage() {
  return <Suspense fallback={<Loading label="Loading AI Workspace" />}><ChatWorkspace /></Suspense>;
}
