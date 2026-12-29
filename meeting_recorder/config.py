import tomllib
from dataclasses import dataclass
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    output_dir: Path
    model: str
    cpu_threads: int
    claude_command: str
    open_with: str


def load_config(path: Path) -> Config:
    with path.open("rb") as f:
        raw = tomllib.load(f)
    return Config(
        output_dir=Path(raw["output_dir"]),
        model=str(raw["model"]),
        cpu_threads=int(raw["cpu_threads"]),
        claude_command=str(raw["claude_command"]),
        open_with=str(raw.get("open_with", "")),
    )
