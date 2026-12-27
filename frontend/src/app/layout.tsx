import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PetroTwin Terminal — Energy Market Intelligence & Fuel Price Forecasting",
  description:
    "Institutional energy-market terminal for PetroTwin V2: a SARIMAX-based Vietnamese fuel price forecasting system enhanced with market exogenous variables and a rule-based tax policy engine.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="vi" className="dark" data-theme="dark" suppressHydrationWarning>
      <body className="liquid-backdrop min-h-screen text-[var(--text-primary)] antialiased">
        {children}
      </body>
    </html>
  );
}
