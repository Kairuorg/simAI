import { describe, expect, it } from "vitest";
import { usageReportUrl } from "@/lib/api";
import { barHeights, kindKey, money } from "./cost-chart";

describe("cost chart helpers", () => {
  it("scales bars to the most expensive day", () => {
    expect(barHeights([{ cost: "0" }, { cost: "0.5" }, { cost: "1.000000" }])).toEqual([
      0, 50, 100,
    ]);
  });

  it("draws no bars when nothing was spent or values are bad", () => {
    expect(barHeights([{ cost: "0" }, { cost: "0" }])).toEqual([0, 0]);
    expect(barHeights([{ cost: "abc" }, { cost: "-1" }, { cost: "2" }])).toEqual([0, 0, 100]);
    expect(barHeights([])).toEqual([]);
  });

  it("labels known run kinds and leaves others as they are", () => {
    expect(kindKey("proactive")).toBe("activity.kind.proactive");
    expect(kindKey("memory")).toBe("activity.kind.memory");
    expect(kindKey("<img>")).toBeNull();
  });

  it("formats small costs with more precision", () => {
    expect(money("0.003")).toBe("$0.0030");
    expect(money("1.5")).toBe("$1.50");
    expect(money("0")).toBe("$0.00");
  });

  it("builds report URLs", () => {
    expect(usageReportUrl("kind")).toBe("/api/activity/usage/report?group=kind&format=json");
    expect(usageReportUrl("day", "csv")).toBe("/api/activity/usage/report?group=day&format=csv");
  });
});
