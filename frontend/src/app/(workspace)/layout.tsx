import type { ReactNode } from "react";
import { WorkspaceShell } from "@/components/layout/shell";

export default function WorkspaceLayout({ children }: { children: ReactNode }) {
  return <WorkspaceShell>{children}</WorkspaceShell>;
}
