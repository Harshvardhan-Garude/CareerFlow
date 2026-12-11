"""Explicit provider configuration; missing live credentials never select a simulator."""
from dataclasses import dataclass
from pathlib import Path
import os


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    workflow_mode: str
    memory_mode: str
    demo: bool
    referral_seconds: int
    followup_seconds: int

    @classmethod
    def from_env(cls):
        mode = os.getenv("CAREERFLOW_WORKFLOW_MODE", "local")
        memory = os.getenv("CAREERFLOW_MEMORY_MODE", "relate")
        if mode not in {"local", "diagrid"} or memory not in {"relate", "local"}:
            raise ValueError("Choose workflow diagrid/local and memory relate/local explicitly")
        demo = os.getenv("CAREERFLOW_DEMO", "false").lower() == "true"
        referral = int(os.getenv("CAREERFLOW_REFERRAL_SECONDS", "172800"))
        followup = int(os.getenv("CAREERFLOW_FOLLOWUP_SECONDS", "604800"))
        if min(referral, followup) < 1:
            raise ValueError("Timers must be positive")
        if not demo and (referral < 172800 or followup < 3600):
            raise ValueError("Accelerated timers require CAREERFLOW_DEMO=true")
        return cls(Path(os.getenv("CAREERFLOW_DATA_DIR", ".local/data")), mode, memory, demo, referral, followup)
