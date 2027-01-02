"use client";

import React from "react";
import { UI_TEXT, type Locale } from "@/lib/i18n";
import { isTetSeason, type SeasonalTheme } from "@/lib/theme";

interface WorkspaceFooterProps {
  locale: Locale;
  season: SeasonalTheme;
  packageName: string;
  modelVersion: string;
}

export function WorkspaceFooter({
  locale,
  season,
  packageName,
  modelVersion,
}: WorkspaceFooterProps) {
  const t = UI_TEXT[locale];
  const tet = isTetSeason(season);

  return (
    <footer
      className={`glass-panel relative mt-6 overflow-hidden rounded-2xl px-5 py-4 text-xs ${
        tet
          ? "border-[#4A0D18]/12 text-[#6B4D46] dark:border-[#C9A45C]/22 dark:text-[#DCCFC7]"
          : "text-slate-500 dark:text-[#848E9C]"
      }`}
    >
      {tet && (
        <>
          <div
            aria-hidden="true"
            className="tet-gold-hairline pointer-events-none absolute inset-x-0 top-0 h-[1.5px]"
          />
          {/* Left footer floral accent: Cành mai vàng */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/assets/tet-2027/mai-branch.svg"
            alt=""
            aria-hidden="true"
            loading="lazy"
            decoding="async"
            className="tet-sway pointer-events-none absolute -bottom-5 -left-6 z-0 hidden w-36 select-none opacity-65 md:block"
          />
          {/* Right footer accent: Cành đào + Bao lì xì */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-3 -right-3 z-0 hidden select-none items-end md:flex"
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/assets/tet-2027/bao-li-xi.svg"
              alt=""
              loading="lazy"
              decoding="async"
              className="mr-1 h-14 w-auto opacity-85"
            />
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/assets/tet-2027/dao-branch.svg"
              alt=""
              loading="lazy"
              decoding="async"
              className="tet-sway-right -ml-5 w-36 opacity-70"
            />
          </div>
        </>
      )}

      <div
        className={`relative z-10 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between ${
          tet ? "md:pl-36 md:pr-44" : ""
        }`}
      >
        <div className="space-y-0.5">
          <div
            className={`font-semibold ${
              tet
                ? "text-[#3A221F] dark:text-[#F7EFE8]"
                : "text-slate-700 dark:text-[#EAECEF]"
            }`}
          >
            {tet
              ? locale === "en"
                ? "PetroTwin — Tet Edition 2027"
                : "PetroTwin — Phiên bản Tết 2027"
              : "PetroTwin Terminal V2"}
          </div>
          <p className="text-[11px] leading-relaxed">
            {tet
              ? t.tetHero.footerNote
              : locale === "en"
                ? "SARIMAX-based Vietnamese fuel market forecasting & verified tax policy intelligence."
                : "Hệ thống dự báo giá xăng dầu Việt Nam nền tảng SARIMAX và chính sách thuế thực tế."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
          <span
            className={`rounded-full px-2.5 py-0.5 ${
              tet
                ? "border border-[#C9A45C]/35 bg-[#C9A45C]/12 text-[#821F2D] dark:text-[#F5C542]"
                : "border border-slate-200/80 bg-white/50 text-slate-600 dark:border-white/10 dark:bg-white/[0.05] dark:text-[#B7BDC6]"
            }`}
          >
            {packageName}
          </span>
          <span className="opacity-80">{modelVersion}</span>
        </div>
      </div>
    </footer>
  );
}
