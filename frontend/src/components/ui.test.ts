import { describe, expect, it } from "vitest";
import { plainPassage } from "./Evidence";
import { plainReasons, price } from "./ui";

describe("risk reasons in plain words", () => {
  it("replaces the internal tier names", () => {
    expect(plainReasons(["Total $1,200.00 exceeds Tier 0 limit $500"]))
      .toBe("The total of $1,200.00 is over the $500 automatic approval limit.");
    expect(plainReasons(["Request handles PII data", "Total $9,765.00 exceeds Tier 1 limit $5,000"]))
      .toBe("The purchase involves personal data. The total of $9,765.00 is over the $5,000 manager limit.");
    expect(plainReasons(["Vendor status is 'UNKNOWN' (not preferred/approved)"]))
      .toBe("The supplier is not in the registry.");
    expect(plainReasons(["Grounding verification failed — Tier 0 blocked"])).not.toContain("Tier");
  });

  it("shows a reason it does not know unchanged, rather than hiding it", () => {
    expect(plainReasons(["Something new"])).toBe("Something new.");
    expect(plainReasons([])).toBe("");
  });
});

it("removes Markdown marks from a policy passage and keeps its words", () => {
  expect(plainPassage("## 2. Tiers\n\n- Total ≤ **$500 USD**\n---\n| Item | Cap |\n|---|---|\n| Monitors | $1,500 |"))
    .toBe("2. Tiers\n• Total ≤ $500 USD\nItem · Cap\nMonitors · $1,500");
});

it("never guesses a currency", () => {
  expect(price(450, "EUR")).toBe("€450.00");
  expect(price(450, null)).toBe("450");
});
