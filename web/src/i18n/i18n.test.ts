import { describe, expect, it } from "vitest";
import { en } from "./en";
import { translate } from "./i18n";
import { tr } from "./tr";

describe("i18n", () => {
  it("has identical key sets for tr and en", () => {
    expect(Object.keys(en).sort()).toEqual(Object.keys(tr).sort());
  });

  it("has no empty translations", () => {
    for (const catalog of [tr, en]) {
      for (const value of Object.values(catalog)) expect(value.trim()).not.toBe("");
    }
  });

  it("interpolates variables", () => {
    expect(translate("en", "today.signedInAs", { email: "a@b.c" })).toBe("Signed in as a@b.c");
    expect(translate("tr", "today.signedInAs", { email: "a@b.c" })).toBe("Oturum: a@b.c");
  });
});
