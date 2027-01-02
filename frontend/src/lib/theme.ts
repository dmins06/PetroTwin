export type ThemeMode = "light" | "dark";
export type SeasonalTheme = "default" | "tet-2027";

export interface ThemeState {
  mode: ThemeMode;
  season: SeasonalTheme;
}

export const THEME_STORAGE_KEYS = {
  mode: "petrotwin_theme",
  season: "petrotwin_season",
} as const;

export function parseThemeMode(value: string | null | undefined): ThemeMode | null {
  if (!value) return null;
  const normalized = value.trim().toLowerCase();
  if (normalized === "light" || normalized === "dark") {
    return normalized;
  }
  return null;
}

export function parseSeasonalTheme(value: string | null | undefined): SeasonalTheme | null {
  if (!value) return null;
  const normalized = value.trim().toLowerCase();
  if (normalized === "default" || normalized === "tet-2027") {
    return normalized;
  }
  return null;
}

export function getDefaultThemeState(env: Record<string, string | undefined> = process.env): ThemeState {
  const mode = parseThemeMode(env.NEXT_PUBLIC_THEME_MODE) ?? "dark";
  const season = parseSeasonalTheme(env.NEXT_PUBLIC_SEASONAL_THEME) ?? "tet-2027";
  return { mode, season };
}

export function resolveInitialThemeState(options?: {
  search?: string;
  storedMode?: string | null;
  storedSeason?: string | null;
  env?: Record<string, string | undefined>;
}): ThemeState {
  const defaults = getDefaultThemeState(options?.env);
  const params = new URLSearchParams(options?.search ?? "");

  const queryMode = parseThemeMode(params.get("mode") ?? params.get("theme"));
  const querySeason = parseSeasonalTheme(params.get("season"));

  const mode = queryMode ?? parseThemeMode(options?.storedMode) ?? defaults.mode;
  const season = querySeason ?? parseSeasonalTheme(options?.storedSeason) ?? defaults.season;

  return { mode, season };
}

export function isTetSeason(season: SeasonalTheme): boolean {
  return season === "tet-2027";
}

/**
 * Programmatic design tokens for charts, WebGL2 glass lenses, and interactive controls.
 * Mirrors CSS custom properties in globals.css so SVG visualizations and Canvas controls
 * stay visually unified across all 4 theme combinations.
 */
export const THEME_TOKENS = {
  default: {
    light: {
      bgPrimary: "#eef3f9",
      bgSecondary: "#e7eff8",
      surface: "rgba(255, 255, 255, 0.72)",
      elevated: "rgba(248, 250, 252, 0.78)",
      textPrimary: "#0f172a",
      textSecondary: "#475569",
      accent: "#0284c7",
      accentSecondary: "#10b981",
      chartActual: "#059669",
      chartForecast: "#0284c7",
      chartLatestMarker: "#0369a1",
      chartGrid: "rgba(15,23,42,0.08)",
      chartAxisText: "#475569",
      chartForecastZone: "rgba(2,132,199,0.06)",
      chartSeparator: "rgba(15,23,42,0.2)",
      glassTintColor: "#ffffff",
      glassBorderColor: "#0f172a",
      glassBorderAlpha: 0.08,
    },
    dark: {
      bgPrimary: "#060912",
      bgSecondary: "#0a1120",
      surface: "rgba(15, 20, 32, 0.68)",
      elevated: "rgba(22, 28, 44, 0.76)",
      textPrimary: "#f1f5f9",
      textSecondary: "#94a3b8",
      accent: "#0284c7",
      accentSecondary: "#10b981",
      chartActual: "#00C087",
      chartForecast: "#3B82F6",
      chartLatestMarker: "#60A5FA",
      chartGrid: "rgba(255,255,255,0.06)",
      chartAxisText: "#848E9C",
      chartForecastZone: "rgba(59,130,246,0.07)",
      chartSeparator: "rgba(255,255,255,0.22)",
      glassTintColor: "#282828",
      glassBorderColor: "#ffffff",
      glassBorderAlpha: 0.45,
    },
  },
  "tet-2027": {
    light: {
      bgPrimary: "#F7EFE8",
      bgSecondary: "#F2E8DE",
      surface: "#FFF8F1",
      elevated: "#FFFDF9",
      textPrimary: "#3A221F",
      textSecondary: "#6B4D46",
      accent: "#821F2D",
      accentSecondary: "#C9A45C",
      chartActual: "#0F766E",
      chartForecast: "#821F2D",
      chartLatestMarker: "#B45309",
      chartGrid: "rgba(74,13,24,0.09)",
      chartAxisText: "#6B4D46",
      chartForecastZone: "rgba(201,164,92,0.12)",
      chartSeparator: "rgba(74,13,24,0.22)",
      glassTintColor: "#FFF8F1",
      glassBorderColor: "#4A0D18",
      glassBorderAlpha: 0.14,
    },
    dark: {
      bgPrimary: "#2A0D12",
      bgSecondary: "#3A1218",
      surface: "#4A0D18",
      elevated: "#5A1821",
      textPrimary: "#F7EFE8",
      textSecondary: "#DCCFC7",
      accent: "#C9A45C",
      accentSecondary: "#F5C542",
      chartActual: "#34D399",
      chartForecast: "#F5C542",
      chartLatestMarker: "#FDE08D",
      chartGrid: "rgba(247,239,232,0.09)",
      chartAxisText: "#DCCFC7",
      chartForecastZone: "rgba(245,197,66,0.09)",
      chartSeparator: "rgba(201,164,92,0.34)",
      glassTintColor: "#4A0D18",
      glassBorderColor: "#C9A45C",
      glassBorderAlpha: 0.32,
    },
  },
} as const;
