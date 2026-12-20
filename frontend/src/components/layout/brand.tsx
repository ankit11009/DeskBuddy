import Link from "next/link";
import { Layers3 } from "lucide-react";

export function Brand({ compact = false, home = false }: { compact?: boolean; home?: boolean }) {
  return <Link href={home ? "/" : "/dashboard"} className="brand" aria-label="DeskBuddy overview">
    <span className="brand-mark"><Layers3 size={18} strokeWidth={2.25} aria-hidden /></span>
    {!compact && <span>DeskBuddy</span>}
  </Link>;
}
