import json
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "fees.json"


def load_fee_config(path: Path = DEFAULT_PATH) -> dict[str, Any]:
    with open(path, encoding="utf-8") as file:
        return json.load(file)
