import { describe, expect, it } from "vitest";
import {
  getDefaultThemeState,
  isTetSeason,
  parseSeasonalTheme,
  parseThemeMode,
  resolveInitialThemeState,
  THEME_TOKENS,
} from "./theme";

describe("theme architecture", () => {
  it("parses valid theme modes and seasonal themes", () => {
    expect(parseThemeMode("light")).toBe("light");
    expect(parseThemeMode("DARK")).toBe("dark");
    expect(parseThemeMode("invalid")).toBeNull();

    expect(parseSeasonalTheme("default")).toBe("default");
    expect(parseSeasonalTheme("tet-2027")).toBe("tet-2027");
    expect(parseSeasonalTheme("lunar")).toBeNull();
  });

  it("reads defaults from NEXT_PUBLIC env vars with safe fallbacks", () => {
    expect(getDefaultThemeState({})).toEqual({ mode: "dark", season: "tet-2027" });
    expect(
      getDefaultThemeState({
        NEXT_PUBLIC_THEME_MODE: "light",
        NEXT_PUBLIC_SEASONAL_THEME: "default",
      })
    ).toEqual({ mode: "light", season: "default" });
  });

  it("prioritizes URL query overrides over stored values and env defaults", () => {
    expect(
      resolveInitialThemeState({
        search: "?season=default&mode=light",
        storedMode: "dark",
        storedSeason: "tet-2027",
      })
    ).toEqual({ mode: "light", season: "default" });

    expect(
      resolveInitialThemeState({
        search: "",
        storedMode: "light",
        storedSeason: "tet-2027",
      })
    ).toEqual({ mode: "light", season: "tet-2027" });
  });

  it("exposes all four theme token palettes with Tet dark burgundy and Tet light ivory", () => {
    expect(isTetSeason("tet-2027")).toBe(true);
    expect(isTetSeason("default")).toBe(false);

    expect(THEME_TOKENS["tet-2027"].dark.bgPrimary).toBe("#2A0D12");
    expect(THEME_TOKENS["tet-2027"].dark.surface).toBe("#4A0D18");
    expect(THEME_TOKENS["tet-2027"].light.bgPrimary).toBe("#F7EFE8");
    expect(THEME_TOKENS["tet-2027"].light.surface).toBe("#FFF8F1");
    expect(THEME_TOKENS.default.light.bgPrimary).toBe("#eef3f9");
    expect(THEME_TOKENS.default.dark.bgPrimary).toBe("#060912");
  });
});
