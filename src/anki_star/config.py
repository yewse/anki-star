from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class SourceConfig(BaseModel):
    full_document_input_limit: int = 780_000
    volume_input_limit: int = 560_000
    analysis_chunk_input_limit: int = 6_000
    output_reserve_tokens: int = 200_000
    supported_formats: list[str] = ["pdf", "md", "markdown", "txt", "html", "htm", "epub"]


class ModelConfig(BaseModel):
    base_url: str = "https://api.deepseek.com"
    api_key_env: str = "DEEPSEEK_API_KEY"
    flash_model: str = "deepseek-v4-flash"
    pro_model: str = "deepseek-v4-pro"
    scan_temperature: float = 0.1
    atomization_temperature: float = 0.1
    generation_temperature: float = 0.2
    verification_temperature: float = 0.0
    max_retries: int = 3
    max_concurrency: int = 3
    thinking_mode: str = "disabled"


class AtomizationConfig(BaseModel):
    apt_min_pass: int = 4
    min_atom_length: int = 8
    max_atom_length: int = 60
    max_atoms_per_chunk: int = 24
    max_refinement_rounds: int = 4


class CardGenerationConfig(BaseModel):
    max_front_length: int = 25
    max_back_core_length: int = 100
    pro_types: list[str] = [
        "因果关系",
        "条件适用",
        "误解纠正",
        "边界条件",
        "决策规则",
        "调试知识",
    ]
    pro_batch_size: int = 12
    flash_batch_size: int = 16


class QualityConfig(BaseModel):
    tier_a_threshold: float = 0.85
    tier_b_threshold: float = 0.70
    tier_c_threshold: float = 0.55
    groundedness_min: float = 0.90
    min_coverage_rate: float = 0.85
    min_weighted_coverage: float = 0.90


class OutputConfig(BaseModel):
    runs_dir: Path = Path("./runs")
    deck_name: str = "Knowledge Atoms"


class AppConfig(BaseModel):
    source: SourceConfig = Field(default_factory=SourceConfig)
    model: ModelConfig = Field(default_factory=ModelConfig)
    atomization: AtomizationConfig = Field(default_factory=AtomizationConfig)
    card_generation: CardGenerationConfig = Field(default_factory=CardGenerationConfig)
    quality: QualityConfig = Field(default_factory=QualityConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)

    @classmethod
    def from_yaml(cls, path: Path | None = None) -> "AppConfig":
        if path is None:
            return cls()
        with path.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        config = cls.model_validate(data)
        config.output.runs_dir = (path.parent / config.output.runs_dir).resolve()
        return config
