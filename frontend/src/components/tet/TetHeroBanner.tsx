"use client";

import React from "react";
import { UI_TEXT, type Locale } from "@/lib/i18n";

interface TetHeroBannerProps {
  locale: Locale;
  activeProductLabel: string;
  forecastPriceLabel: string | null;
  modelVersion: string;
}

export function TetHeroBanner({
  locale,
  activeProductLabel,
  forecastPriceLabel,
  modelVersion,
}: TetHeroBannerProps) {
  const t = UI_TEXT[locale];

  return (
    <section
      aria-label={t.tetHero.title}
      className="tet-reveal relative overflow-hidden rounded-3xl border border-[#4A0D18]/12 bg-gradient-to-br from-[#FFFDF9]/95 via-[#FFF8F1]/92 to-[#F2E8DE]/90 px-5 py-5 shadow-[0_12px_34px_rgba(74,13,24,0.07)] dark:border-[#C9A45C]/25 dark:from-[#4A0D18]/92 dark:via-[#3A1218]/90 dark:to-[#2A0D12]/95 dark:shadow-[0_14px_38px_rgba(16,3,6,0.45)] sm:px-7 sm:py-6"
    >
      {/* Subtle gold editorial top hairline */}
      <div
        aria-hidden="true"
        className="tet-gold-hairline pointer-events-none absolute inset-x-0 top-0 h-[2px]"
      />

      {/* Primary floral accent: Cành mai vàng (top-left edge, gently swaying) */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src="/assets/tet-2027/mai-branch.svg"
        alt=""
        aria-hidden="true"
        loading="lazy"
        decoding="async"
        className="tet-sway pointer-events-none absolute -left-8 -top-5 z-0 w-36 select-none opacity-85 sm:-left-6 sm:-top-4 sm:w-44 lg:w-52"
      />

      {/* Complementary floral accent: Cành đào (top-right edge, lighter balance) */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src="/assets/tet-2027/dao-branch.svg"
        alt=""
        aria-hidden="true"
        loading="lazy"
        decoding="async"
        className="tet-sway-right pointer-events-none absolute -right-6 -top-4 z-0 hidden w-44 select-none opacity-80 sm:block lg:w-52"
      />

      {/* Foreground editorial content — strictly protected from decorative overlap */}
      <div className="relative z-10 flex flex-col gap-4 pl-2 pt-10 sm:pl-40 sm:pt-1 lg:flex-row lg:items-center lg:justify-between lg:pl-48 lg:pr-48">
        <div className="max-w-2xl space-y-1.5">
          <div className="inline-flex items-center gap-2 rounded-full border border-[#C9A45C]/45 bg-[#FFFDF9]/85 px-3 py-0.5 text-[11px] font-semibold tracking-wide text-[#821F2D] dark:border-[#C9A45C]/35 dark:bg-[#5A1821]/75 dark:text-[#F5C542]">
            <span className="h-1.5 w-1.5 rounded-full bg-[#C9A45C] dark:bg-[#F5C542]" />
            <span>{t.tetHero.eyebrow}</span>
          </div>

          <h2 className="text-xl font-semibold tracking-tight text-[#3A221F] dark:text-[#F7EFE8] sm:text-2xl">
            {t.tetHero.title}
          </h2>

          <p className="text-xs leading-relaxed text-[#6B4D46] dark:text-[#DCCFC7] sm:text-sm">
            {t.tetHero.subtitle}
          </p>

          <div className="flex flex-wrap items-center gap-2 pt-1 text-[11px]">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[#4A0D18]/12 bg-[#F7EFE8]/90 px-2.5 py-0.5 font-mono font-medium text-[#4A0D18] dark:border-[#F7EFE8]/15 dark:bg-[#2A0D12]/65 dark:text-[#F7EFE8]">
              {activeProductLabel}
            </span>
            {forecastPriceLabel && (
              <span className="inline-flex items-center gap-1 rounded-full border border-[#C9A45C]/40 bg-[#C9A45C]/12 px-2.5 py-0.5 font-mono font-semibold tabular-nums text-[#821F2D] dark:border-[#F5C542]/30 dark:bg-[#F5C542]/12 dark:text-[#F5C542]">
                {forecastPriceLabel}
              </span>
            )}
            <span className="hidden font-mono text-[#6B4D46] dark:text-[#DCCFC7] md:inline">
              {t.tetHero.engineBadge} · {modelVersion}
            </span>
          </div>
        </div>
      </div>

      {/* Cultural Tet scene vignette (Bánh tét + Bao lì xì) — strictly peripheral on lg+ */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute bottom-1.5 right-3 z-0 hidden select-none items-end gap-0.5 lg:flex"
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src="/assets/tet-2027/banh-tet.svg"
          alt=""
          loading="lazy"
          decoding="async"
          className="h-[74px] w-auto opacity-95 drop-shadow-sm"
        />
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src="/assets/tet-2027/bao-li-xi.svg"
          alt=""
          loading="lazy"
          decoding="async"
          className="-ml-4 h-[84px] w-auto opacity-95 drop-shadow-sm"
        />
      </div>
    </section>
  );
}
