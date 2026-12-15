import { expressionFor, type DisplayState } from "@simai/companion-state";
import type { CSSProperties } from "react";
import type { Character } from "@/lib/api";
import "./sim.css";

/**
 * Sim, the companion character (concept D). Original SVG drawn for SimAI; it only
 * shows a state the caller derived from server events (no logic here).
 */
export function SimCharacter({
  state,
  character,
  still,
  size = 120,
  label,
}: {
  state: DisplayState;
  character: Character;
  /** Stop every animation (hidden page, idle, animation off). The pose stays. */
  still: boolean;
  size?: number;
  /** Accessible name; omit when a visible text label sits next to the character. */
  label?: string;
}) {
  const playful = character.playfulness === "playful";
  const e = expressionFor(state, playful);
  const style = { "--hair": character.hair_color, "--skin": character.skin } as CSSProperties;
  return (
    <svg
      className="sim"
      data-state={state}
      data-hair={character.hair_style}
      data-playful={playful}
      data-eyes={e.eyes}
      data-ring={e.indicator}
      data-tone={e.tone}
      data-motion={character.animation === "off" ? "still" : e.motion}
      data-mouth={e.mouth}
      data-brows={e.brows}
      data-cheeks={e.cheeks}
      data-fx={e.fx}
      data-still={still || character.animation === "off"}
      style={style}
      viewBox="0 0 120 128"
      width={size}
      height={Math.round((size * 128) / 120)}
      {...(label ? { role: "img", "aria-label": label } : { "aria-hidden": true })}
    >
      <circle className="ripple tone" cx="60" cy="64" r="46" />
      <circle className="ripple r2 tone" cx="60" cy="64" r="46" />
      <g className="bodyg">
        <g className="hair-back">
          <g className="h-braids">
            <ellipse className="bseg" cx="31" cy="60" rx="5" ry="8" />
            <ellipse className="bseg" cx="89" cy="60" rx="5" ry="8" />
            {[68, 75, 82, 89].map((y, i) => (
              <ellipse
                key={`l${y}`}
                className="bseg"
                cx={[29, 28.4, 28.8, 29.6][i]}
                cy={y}
                rx="5"
                ry="4.6"
              />
            ))}
            <path className="bseg" d="M27.1 95 l-1 5 h7 l-1 -5 z" />
            <circle className="tonefill" cx="29.6" cy="94" r="2.4" />
            {[68, 75, 82, 89].map((y, i) => (
              <ellipse
                key={`r${y}`}
                className="bseg"
                cx={[91, 91.6, 91.2, 90.4][i]}
                cy={y}
                rx="5"
                ry="4.6"
              />
            ))}
            <path className="bseg" d="M87.9 95 l-1 5 h7 l-1 -5 z" />
            <circle className="tonefill" cx="90.4" cy="94" r="2.4" />
          </g>
          <g className="h-buns">
            <circle cx="37" cy="39" r="10" />
            <circle cx="83" cy="39" r="10" />
          </g>
          <g className="h-tails">
            <ellipse cx="31" cy="79" rx="6" ry="12" />
            <ellipse cx="89" cy="79" rx="6" ry="12" />
          </g>
          <path
            className="h-bob"
            d="M26 70 C24 40 40 28 60 28 C80 28 96 40 94 70 L94 86 Q94 93 87 93 L33 93 Q26 93 26 86 Z"
          />
        </g>
        <circle className="skin" cx="60" cy="66" r="30" />
        <path
          className="bangs"
          d="M30 64 C29 41 43 31 60 31 C77 31 91 41 90 64 C87 55 82 50 75 49 C71 55 63 57 57 52 C51 57 43 56 40 51 C35 54 32 58 30 64 Z"
        />
        <g className="eyes">
          <ellipse className="eye" cx="49" cy="68" rx="4.6" ry="6" />
          <ellipse className="eye" cx="71" cy="68" rx="4.6" ry="6" />
          <circle className="eye glint" cx="50.7" cy="65.6" r="1.6" />
          <circle className="eye glint" cx="72.7" cy="65.6" r="1.6" />
          <path className="lid" d="M44 69 q5 4 10 0 M66 69 q5 4 10 0" />
          <path className="happy" d="M44 70 q5 -7 10 0 M66 70 q5 -7 10 0" />
          <path className="flat" d="M44 69 h10 M66 69 h10" />
        </g>
        <g className="bow tonefill">
          <path d="M71 34 l-9 -6 v12 z M71 34 l9 -6 v12 z" />
          <circle cx="71" cy="34" r="2.8" />
        </g>
        <g className="fun" transform="translate(0 5)">
          <path className="brow bl" d="M45 51 q4 -2.5 8 0" />
          <path className="brow br" d="M67 51 q4 -2.5 8 0" />
          <ellipse className="cheek" cx="40" cy="72" rx="5" ry="3" />
          <ellipse className="cheek" cx="80" cy="72" rx="5" ry="3" />
          <path className="m m-smile" d="M54 76 q6 5 12 0" />
          <path className="m m-grin" d="M51 74 h18 q-1 11 -9 11 q-8 0 -9 -11 z" />
          <ellipse className="m m-o" cx="60" cy="79" rx="3.5" ry="4.5" />
          <path className="m m-side" d="M57 79 q5 0 9 -4" />
          <g className="m m-tongue">
            <path className="tongue" d="M60 77 h6 v3 a3 3 0 0 1 -6 0 z" />
            <path d="M53 77 h14" />
          </g>
          <path className="m m-wavy" d="M52 79 q2 -3 4 0 t4 0 t4 0 t4 0" />
          <path className="m m-flat" d="M55 78 h10" />
          <ellipse className="m m-sleep" cx="60" cy="78" rx="2.5" ry="2" />
          <path className="sweat" d="M82 44 q-4 7 0 9 q4 -2 0 -9z" />
        </g>
      </g>
      <circle className="ring tone" cx="60" cy="64" r="46" />
      <g className="dotg">
        <circle className="dot tonefill" cx="60" cy="18" r="5.5" />
      </g>
      <g className="fx" transform="translate(14 -10)">
        <g className="fx-dots">
          <circle cx="84" cy="40" r="2" />
          <circle cx="91" cy="34" r="2.6" />
          <circle cx="99" cy="27" r="3.2" />
        </g>
        <g className="fx-z">
          <text x="84" y="42">
            z
          </text>
          <text className="big" x="92" y="32">
            Z
          </text>
        </g>
        <text className="fx-bang tonefill" x="88" y="42">
          !
        </text>
        <text className="fx-q tonefill" x="86" y="42">
          ?
        </text>
      </g>
    </svg>
  );
}
