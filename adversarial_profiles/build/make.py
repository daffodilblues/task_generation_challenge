"""Writes every profile and its answer key.   Run:  python -m adversarial_profiles.build.make"""

import importlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
PROFILES = ["clinic_network", "freight_hub", "campus_services", "harbour_shortfall"]


def write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    for name in PROFILES:
        world = importlib.import_module(f"adversarial_profiles.build.{name}").build()
        write(HERE / f"{name}.json", world.profile())
        write(HERE / "answer_keys" / f"{name}.json", world.answer_key())
        print(f"wrote {name}: {len(world.tickets)} issues, {len(world.cases)} good")


if __name__ == "__main__":
    main()
