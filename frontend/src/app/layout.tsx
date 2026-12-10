import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Market Check — Relecture des questions ouvertes",
  description: "Contrôle qualité et relecture assistée par IA des verbatims CATI AskiaField",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="fr">
      <body className="min-h-screen bg-surface-50 text-ink-900 antialiased">{children}</body>
    </html>
  );
}
