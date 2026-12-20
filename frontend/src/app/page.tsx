"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import { Brand } from "@/components/layout/brand";
import { ThemeControl } from "@/components/layout/shell";
import { Button } from "@/components/ui/button";
import { getBackendHealth } from "@/lib/api";

export default function Home() {
  const health = useQuery({ queryKey: ["health"], queryFn: ({ signal }) => getBackendHealth(signal) });
  return <main className="auth-layout">
    <header className="flex items-center justify-between"><Brand home /><ThemeControl /></header>
    <section className="landing-panel panel">
      <h1>Turn your knowledge into action.</h1>
      <p>Your personal assistant for asking questions about your documents, managing tasks, and reviewing the actions you want to take.</p>
      <div className="mt-6 flex flex-wrap gap-3"><Button asChild><Link href="/login">Open workspace <ArrowRight size={16} /></Link></Button>
        <Button asChild variant="outline"><Link href="/register">Create an account</Link></Button></div>
      <p className="mt-7 text-sm text-muted" role="status">
        {health.isPending ? "Checking service availability…" : health.data?.status === "ok"
          ? "Service available" : "Service unavailable"}
      </p>
    </section>
  </main>;
}
