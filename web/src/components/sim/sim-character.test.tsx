import { EXPRESSIONS, LABELS, STATES } from "@simai/companion-state";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import { DEFAULT_CHARACTER } from "@/lib/api";
import { SimCharacter } from "./sim-character";

// React's act() needs this flag outside a test framework integration.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
afterEach(() => {
  host?.remove();
  host = null;
});

function render(node: React.ReactNode): SVGSVGElement {
  host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  act(() => root.render(node));
  const svg = host.querySelector("svg");
  if (!svg) throw new Error("no svg");
  return svg;
}

describe("SimCharacter", () => {
  it.each(STATES)("renders %s with its expression and an accessible label", (state) => {
    const svg = render(
      <SimCharacter
        state={state}
        character={DEFAULT_CHARACTER}
        still={false}
        label={LABELS[state].tr}
      />,
    );
    expect(svg.getAttribute("role")).toBe("img");
    expect(svg.getAttribute("aria-label")).toBe(LABELS[state].tr);
    expect(svg.dataset.tone).toBe(EXPRESSIONS[state].tone);
    expect(svg.dataset.ring).toBe(EXPRESSIONS[state].indicator);
    expect(svg.dataset.still).toBe("false");
  });

  it("is decorative when a text label sits next to it", () => {
    const svg = render(<SimCharacter state="idle" character={DEFAULT_CHARACTER} still />);
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    expect(svg.dataset.still).toBe("true");
  });

  it("keeps the state but stops moving when animation is off", () => {
    const svg = render(
      <SimCharacter
        state="success"
        character={{ ...DEFAULT_CHARACTER, animation: "off", playfulness: "calm" }}
        still={false}
      />,
    );
    expect(svg.dataset.state).toBe("success");
    expect(svg.dataset.tone).toBe("ok");
    expect(svg.dataset.still).toBe("true");
    expect(svg.dataset.motion).toBe("still");
    expect(svg.dataset.playful).toBe("false");
  });

  it("uses the chosen look (fixed options only)", () => {
    const svg = render(
      <SimCharacter
        state="idle"
        character={{ ...DEFAULT_CHARACTER, hair_style: "braids", hair_color: "#2b1d14" }}
        still
      />,
    );
    expect(svg.dataset.hair).toBe("braids");
    expect(svg.style.getPropertyValue("--hair")).toBe("#2b1d14");
    expect(svg.style.getPropertyValue("--skin")).toBe("#e8b98f");
  });
});
