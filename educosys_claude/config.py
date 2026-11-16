import os
import yaml
from pathlib import Path


def load_config() -> dict:
   """Load settings from config.yaml (or EDUCOSYS_CONFIG for Docker/production)."""
   override = os.environ.get("EDUCOSYS_CONFIG", "").strip()
   path = Path(override) if override else Path(__file__).parent / "config.yaml"
   return yaml.safe_load(path.read_text(encoding="utf-8"))


config = load_config()
