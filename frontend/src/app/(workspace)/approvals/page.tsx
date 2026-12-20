import { PageHeader } from "@/components/ui/states";
import { ApprovalCards } from "./cards";

export default function ApprovalsPage() {
  return <div>
    <PageHeader title="Approvals" description="Review proposed Google actions and check the outcome of decisions you’ve already made." />
    <ApprovalCards />
  </div>;
}
