"""Write packages/companion-protocol/src/v1.ts from the Pydantic protocol models.

Run with (in backend/): PYTHONPATH=src uv run python tools/gen_companion_protocol.py
tests/unit/test_companion.py fails when the committed file is stale.
"""

from pathlib import Path

from simai.stream.typescript import render

TARGET = Path(__file__).resolve().parents[2] / "packages/companion-protocol/src/v1.ts"


def main() -> None:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(render(), encoding="utf-8")
    print(f"wrote {TARGET}")


if __name__ == "__main__":
    main()
