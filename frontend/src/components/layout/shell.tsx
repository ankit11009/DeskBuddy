"use client";

import * as Menu from "@radix-ui/react-dropdown-menu";
import { useTheme } from "next-themes";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import {
  Blocks, Brain, ChevronDown, ChevronRight, Home, LibraryBig, ListTodo, LogOut, Menu as MenuIcon,
  MessagesSquare, Monitor, Moon, PanelLeftClose, PanelLeftOpen, Plus, Settings2, ShieldCheck, Sun,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Loading, Problem } from "@/components/ui/states";
import { ApiError, logout } from "@/lib/api";
import { useProfile } from "@/lib/queries";
import { Brand } from "./brand";

const navigation = [
  ["/dashboard", "Overview", Home],
  ["/chat", "AI Workspace", MessagesSquare],
  ["/knowledge", "Knowledge Base", LibraryBig],
  ["/tasks", "My Tasks", ListTodo],
  ["/memory", "Memory", Brain],
  ["/integrations", "Integrations", Blocks],
  ["/approvals", "Approvals", ShieldCheck],
  ["/settings", "Settings", Settings2],
] as const;

export function ThemeControl() {
  const { setTheme } = useTheme();
  return <Menu.Root>
    <Menu.Trigger asChild><Button type="button" size="icon" variant="ghost" aria-label="Change theme">
      <Sun size={18} className="dark:hidden" /><Moon size={18} className="hidden dark:block" />
    </Button></Menu.Trigger>
    <Menu.Portal><Menu.Content align="end" className="menu-panel" sideOffset={6}>
      <Menu.Item className="menu-item" onSelect={() => setTheme("light")}><Sun size={16} />Light</Menu.Item>
      <Menu.Item className="menu-item" onSelect={() => setTheme("dark")}><Moon size={16} />Dark</Menu.Item>
      <Menu.Item className="menu-item" onSelect={() => setTheme("system")}><Monitor size={16} />System</Menu.Item>
    </Menu.Content></Menu.Portal>
  </Menu.Root>;
}

export function useSignOut() {
  const router = useRouter();
  return async () => {
    try { await logout(); }
    catch { toast.error("The server could not confirm sign-out."); }
    finally { router.replace("/login"); }
  };
}

export function WorkspaceShell({ children }: { children: ReactNode }) {
  const profile = useProfile();
  const path = usePathname();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const signOut = useSignOut();
  const active = navigation.find(([href]) => path === href)?.[1] ?? "Workspace";
  const links = (compact: boolean, onNavigate?: () => void) => <nav aria-label="Workspace navigation" className="side-links">
    {navigation.map(([href, label, Icon]) => <Link key={href} href={href}
      aria-current={path === href ? "page" : undefined} aria-label={compact ? label : undefined}
      title={compact ? label : undefined} onClick={onNavigate}><Icon size={17} aria-hidden />{!compact && label}</Link>)}
  </nav>;
  const newConversation = (compact: boolean, onNavigate?: () => void) =>
    <Button asChild variant="outline" className={compact ? "new-chat compact-new" : "new-chat"}>
      <Link href="/chat?new=1" aria-label="New conversation" title="New conversation" onClick={onNavigate}>
        <Plus size={17} aria-hidden />{!compact && "New conversation"}
      </Link>
    </Button>;

  if (!profile.data) return <main className="mx-auto max-w-lg space-y-6 px-6 py-16">
    <Brand />{profile.isPending ? <Loading label="Restoring your session" /> : profile.error instanceof ApiError && profile.error.status === 401
      ? <div className="panel space-y-3 p-6"><h1 className="text-xl font-semibold">Sign in to DeskBuddy</h1>
        <p className="text-muted">Your workspace is available after you sign in.</p>
        <Button asChild><Link href="/login">Sign in</Link></Button></div>
      : <Problem retry={() => void profile.refetch()}>Your session could not be restored. Check your connection.</Problem>}
  </main>;

  const { id, email, full_name: label } = profile.data;
  const initials = label.trim().split(/\s+/).slice(0, 2).map((part) => Array.from(part)[0]).join("").toUpperCase();
  const profileMenu = (compact = false) => <Menu.Root>
    <Menu.Trigger asChild><button className="profile-trigger" aria-label="Account menu">
      <span className="avatar" aria-hidden>{initials}</span>
      {!compact && <><span className="profile-name">{label}<small>{email}</small></span><ChevronDown size={14} aria-hidden /></>}
    </button></Menu.Trigger>
    <Menu.Portal><Menu.Content className="menu-panel" align="start" sideOffset={7}>
      <Menu.Item asChild className="menu-item"><Link href="/settings"><Settings2 size={16} />Settings</Link></Menu.Item>
      <Menu.Item className="menu-item" onSelect={() => void signOut()}><LogOut size={16} />Sign out</Menu.Item>
    </Menu.Content></Menu.Portal>
  </Menu.Root>;

  return <div className={`workspace-shell${collapsed ? " shell-collapsed" : ""}`}>
    <a className="skip-link" href="#workspace-content">Skip to main content</a>
    <aside className="global-sidebar">
      <Brand compact={collapsed} />
      {newConversation(collapsed)}
      {links(collapsed)}
      <div className="sidebar-account">{profileMenu(collapsed)}</div>
    </aside>
    <div className="min-w-0">
      <header className="topbar">
        <div className="flex min-w-0 items-center gap-2">
          <div className="mobile-nav">
            <Dialog open={mobileOpen} onOpenChange={setMobileOpen} title="Workspace navigation" side="left"
              trigger={<Button variant="ghost" size="icon" aria-label="Open navigation"><MenuIcon size={19} /></Button>}>
              <div className="space-y-5"><Brand />{newConversation(false, () => setMobileOpen(false))}
                {links(false, () => setMobileOpen(false))}</div>
            </Dialog>
          </div>
          <Button type="button" variant="ghost" size="icon" className="desktop-toggle"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!collapsed}
            onClick={() => setCollapsed(!collapsed)}>{collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}</Button>
          <span className="breadcrumb-root">Workspace</span><ChevronRight size={13} className="breadcrumb-root" aria-hidden />
          <span className="truncate font-medium">{active}</span>
        </div>
        <div className="flex items-center gap-1"><ThemeControl /><div className="mobile-nav">{profileMenu(true)}</div></div>
      </header>
      <main id="workspace-content" className={path === "/chat" ? "workspace-body chat-body" : "workspace-body"} tabIndex={-1} key={id}>
        {children}
      </main>
    </div>
  </div>;
}
