import type { Metadata } from "next";
import { GeistSans } from "geist/font/sans";
import { GeistMono } from "geist/font/mono";
import { AppProviders } from "@/components/layout/providers";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "DeskBuddy", template: "%s · DeskBuddy" },
  description: "Your personal knowledge and productivity assistant",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en" suppressHydrationWarning><body className={`${GeistSans.variable} ${GeistMono.variable}`}>
    <AppProviders>{children}</AppProviders>
  </body></html>;
}
