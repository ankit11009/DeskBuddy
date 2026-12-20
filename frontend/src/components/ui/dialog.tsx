"use client";

import * as Primitive from "@radix-ui/react-dialog";
import { useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "./button";

export const DialogClose = Primitive.Close;

export function Dialog({ open, onOpenChange, title, description, children, side, trigger, dismissOnOutside = true }: {
  open: boolean; onOpenChange: (open: boolean) => void; title: string; description?: string;
  children: ReactNode; side?: "left" | "right"; trigger?: ReactNode; dismissOnOutside?: boolean;
}) {
  const previousFocus = useRef<HTMLElement | null>(null);
  return <Primitive.Root open={open} onOpenChange={onOpenChange}>
    {trigger && <Primitive.Trigger asChild>{trigger}</Primitive.Trigger>}
    <Primitive.Portal>
      <Primitive.Overlay className="dialog-overlay" />
      <Primitive.Content className={cn("dialog-content", side && "drawer-content", side && `drawer-${side}`)}
        onInteractOutside={dismissOnOutside ? undefined : (event) => event.preventDefault()}
        onOpenAutoFocus={() => {
          if (!trigger && document.activeElement instanceof HTMLElement) previousFocus.current = document.activeElement;
        }}
        onCloseAutoFocus={(event) => {
          if (trigger) return;
          const previous = previousFocus.current;
          if (previous && previous !== document.body && previous.isConnected) {
            event.preventDefault();
            previous.focus();
          }
        }}
        {...(!description && { "aria-describedby": undefined })}>
        <div className="mb-4 flex items-start justify-between gap-4">
          <div><Primitive.Title className="text-base font-semibold">{title}</Primitive.Title>
            {description && <Primitive.Description className="mt-1 text-sm text-muted">{description}</Primitive.Description>}</div>
          <Primitive.Close asChild><Button variant="ghost" size="icon" aria-label="Close dialog"><X size={17} /></Button></Primitive.Close>
        </div>
        {children}
      </Primitive.Content>
    </Primitive.Portal>
  </Primitive.Root>;
}
