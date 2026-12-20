"use client";

import { Button } from "./button";
import { Dialog } from "./dialog";
import { Problem } from "./states";

export function Confirm({ open, onClose, title, description, label, onConfirm, busy, error }: {
  open: boolean; onClose: () => void; title: string; description: string; label: string;
  onConfirm: () => void; busy: boolean; error?: string;
}) {
  return <Dialog open={open} onOpenChange={(value) => { if (!value && !busy) onClose(); }}
    title={title} description={description}>
    {error && <div className="mb-3"><Problem>{error}</Problem></div>}
    <div className="flex flex-wrap justify-end gap-2">
      <Button type="button" variant="outline" onClick={onClose} disabled={busy} autoFocus>Cancel</Button>
      <Button type="button" variant="destructive" onClick={onConfirm} disabled={busy}>{busy ? "Working…" : label}</Button>
    </div>
  </Dialog>;
}
