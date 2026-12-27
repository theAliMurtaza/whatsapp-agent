import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "@/components/providers";

export const metadata: Metadata = {
  title: "CommercePilot AI — International WhatsApp Sales Dashboard",
  description:
    "AI WhatsApp sales assistant & merchant operations dashboard for UK, USA, Australia, Germany & European retailers.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
