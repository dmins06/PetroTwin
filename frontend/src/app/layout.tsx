import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  icons: {
    icon: [
      { url: "/favicon.svg", type: "image/svg+xml" },
      { url: "/favicon.ico", sizes: "16x16 32x32 48x48" },
    ],
    apple: "/apple-touch-icon.png",
  },
  manifest: "/site.webmanifest",
  title: "PetroTwin Terminal — Energy Market Intelligence & Fuel Price Forecasting",
  description:
    "Institutional energy-market terminal for PetroTwin V2: a SARIMAX-based Vietnamese fuel price forecasting system enhanced with market exogenous variables and a rule-based tax policy engine.",
};

import { getDefaultThemeState } from "@/lib/theme";

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const { mode, season } = getDefaultThemeState();
  return (
    <html
      lang="vi"
      className={mode === "dark" ? "dark" : undefined}
      data-theme={mode}
      data-season={season}
      suppressHydrationWarning
    >
      <body className="liquid-backdrop min-h-screen text-[var(--text-primary)] antialiased">
        {children}
      </body>
    </html>
  );
}
