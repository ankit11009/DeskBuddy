import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { Button } from "./button";

export function SearchField({ value, onChange, label, maxLength }: {
  value: string; onChange: (value: string) => void; label: string; maxLength: number;
}) {
  return <label className="search-field">
    <Search size={16} aria-hidden />
    <span className="sr-only">{label}</span>
    <input className="field" type="search" value={value} placeholder={label} maxLength={maxLength}
      onChange={(event) => onChange(event.target.value)} />
  </label>;
}

export function Pagination({ label, page, more, onChange }: {
  label: string; page: number; more: boolean; onChange: (value: number) => void;
}) {
  if (!page && !more) return null;
  return <nav className="pagination" aria-label={label}>
    <Button variant="outline" size="sm" disabled={page === 0} onClick={() => onChange(page - 1)}>
      <ChevronLeft size={14} /> Previous
    </Button>
    <span>Page {page + 1}</span>
    <Button variant="outline" size="sm" disabled={!more} onClick={() => onChange(page + 1)}>
      Next <ChevronRight size={14} />
    </Button>
  </nav>;
}
