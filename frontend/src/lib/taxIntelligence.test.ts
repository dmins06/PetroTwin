import { describe, expect, it } from "vitest";
import {
  formatTaxPrimaryValue,
  formatTaxStatusLabel,
  getVietnamTodayIso,
} from "../components/TaxIntelligenceSection";
import type { TaxComponentSnapshot } from "./types";

const baseComp: TaxComponentSnapshot = {
  tax_type: "VAT",
  fuel_type: "gasoline_ron95_iii",
  target_date: "2026-03-27",
  as_of_date: "2026-03-27",
  import_tax_regime: "N/A",
  found: true,
  policy_id: "p1",
  tax_rate: 8,
  tax_amount: null,
  tax_unit: "%",
  tax_status: "taxable_positive",
  document_number: "204/2025/QH15",
  source_url: "https://vanban.chinhphu.vn/",
  verification_status: "verified",
  effective_from: "2025-07-01",
  effective_to: "2026-12-31",
};

describe("TaxIntelligenceSection formatting semantics (0% != Unverified)", () => {
  it("distinguishes unverified weighted-average import duty from 0%", () => {
    const unverified: TaxComponentSnapshot = {
      ...baseComp,
      tax_type: "IMPORT_DUTY",
      tax_rate: null,
      tax_status: "unverified",
      verification_status: "unverified",
    };
    expect(formatTaxPrimaryValue(unverified, "vi")).toBe("Chưa xác minh");
    expect(formatTaxPrimaryValue(unverified, "en")).toBe("Unverified");
    expect(formatTaxStatusLabel("unverified", "unverified", "vi").label).toBe("Chưa xác minh");
  });

  it("distinguishes not_taxable and no_declaration_payment_required from positive rates", () => {
    const notTaxable: TaxComponentSnapshot = {
      ...baseComp,
      tax_type: "SCT",
      tax_rate: null,
      tax_status: "not_taxable",
    };
    expect(formatTaxPrimaryValue(notTaxable, "en")).toBe("Not taxable");

    const noDecl: TaxComponentSnapshot = {
      ...baseComp,
      tax_type: "VAT",
      tax_rate: null,
      tax_status: "no_declaration_payment_required",
    };
    expect(formatTaxPrimaryValue(noDecl, "vi")).toBe("0% (Không kê khai)");
    expect(formatTaxStatusLabel("no_declaration_payment_required", "verified", "en").label).toBe(
      "No VAT Declaration/Payment"
    );
  });

  it("formats EPT in VND/L and VAT in %", () => {
    expect(formatTaxPrimaryValue(baseComp, "en")).toBe("8%");
    const ept: TaxComponentSnapshot = {
      ...baseComp,
      tax_type: "EPT",
      tax_rate: null,
      tax_amount: 2000,
      tax_unit: "VND/liter",
    };
    expect(formatTaxPrimaryValue(ept, "vi")).toBe("2,000 VND/lít");
  });

  it("uses Asia/Ho_Chi_Minh timezone for todayIso between 00:00 and 06:59 ICT", () => {
    // 2026-12-28 18:30:00 UTC == 2026-12-29 01:30:00 ICT (+07:00)
    const earlyMorningIct = new Date("2026-12-28T18:30:00Z");
    expect(getVietnamTodayIso(earlyMorningIct)).toBe("2026-12-29");
  });
});
