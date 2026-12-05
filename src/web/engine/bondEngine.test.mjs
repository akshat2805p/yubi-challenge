import assert from "node:assert/strict";
import test from "node:test";
import {
  priceBondFromYtmJS,
  runClientInvariantsJS,
  solveYtmJS,
  yearFraction,
  parseISODate,
} from "./bondEngine.js";

test("day count leap year and par bond theorem", () => {
  const dcf = yearFraction(parseISODate("2024-01-15"), parseISODate("2024-07-15"), "ACT/ACT_ISDA");
  assert.equal(dcf, 182 / 366);

  const par = priceBondFromYtmJS(
    {
      bond_id: "PAR",
      issue_date: "2025-06-15",
      maturity_date: "2030-06-15",
      coupon_rate: 0.08,
      notional: 1000,
      frequency: 2,
      day_count: "ACT/ACT_ICMA",
    },
    0.08,
    "2026-06-15"
  );
  assert.ok(Math.abs(par.clean_price - 1000) < 1e-9);
  assert.ok(Math.abs(par.accrued_interest) < 1e-12);
});

test("inverse YTM solver round-trip and invariants", () => {
  const spec = {
    bond_id: "INV-JS",
    issue_date: "2024-06-15",
    maturity_date: "2032-06-15",
    coupon_rate: 0.0725,
    notional: 1000,
    frequency: 2,
    day_count: "ACT/ACT_ICMA",
  };
  const priced = priceBondFromYtmJS(spec, 0.084, "2026-06-17");
  const solved = solveYtmJS(spec, priced.clean_price, "2026-06-17", true);
  assert.ok(Math.abs(solved - 0.084) < 1e-9);

  const inv = runClientInvariantsJS(spec, 0.084, "2026-06-17");
  assert.equal(inv.all_passed, true);
});
