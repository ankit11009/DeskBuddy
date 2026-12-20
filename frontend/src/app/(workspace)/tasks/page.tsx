import { Suspense } from "react";
import { Loading } from "@/components/ui/states";
import { TasksWorkspace } from "@/features/tasks/workspace";

export default function TasksPage() {
  return <Suspense fallback={<Loading label="Loading tasks" />}><TasksWorkspace /></Suspense>;
}
