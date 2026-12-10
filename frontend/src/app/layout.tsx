import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "MARKET CHECK - CONTRÔLE DE MASSE",
  description:
    "Contrôle qualité et relecture IA de verbatims CATI AskiaField — Market Check",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="fr" className="dark">
      <body className="min-h-screen bg-[#0F1117] text-gray-100 antialiased selection:bg-indigo-500/40 selection:text-white">
        {children}
      </body>
    </html>
  );
}
