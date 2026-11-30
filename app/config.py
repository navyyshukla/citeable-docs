import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _Strict(BaseModel):
    """Unknown or misspelled keys are an error, never silently ignored."""

    model_config = ConfigDict(extra="forbid")


class ProjectCfg(_Strict):
    name: str
    slug: str
    upstream_repo: str
    ref: str
    docs_path: str
    site_base_url: str
    license_note: str
    issues_url: str
    skip_files: list[str] = Field(default_factory=lambda: ["README.md"])
    max_piece_chars: int = 1500


class SearchCfg(_Strict):
    top_k: int = 5
    rrf_k: int = 60
    # Hybrid fusion weights for the three lists (exact-key sections, BM25, meaning).
    # All 1.0 reproduces the original equal-weight fusion exactly (Plan 7).
    key_weight: float = Field(1.0, ge=0, le=10)
    bm25_weight: float = Field(1.0, ge=0, le=10)
    meaning_weight: float = Field(1.0, ge=0, le=10)
    evidence_threshold: float = 0.0
    # "none": exact vector search (fast for thousands of pieces); "hnsw": approximate index for
    # large docs sets. Measured in spike S11: exact is 35 ms at 14k pieces, the index 0.3 ms.
    vector_index: Literal["none", "hnsw"] = "none"


class LimitsCfg(_Strict):
    max_question_chars: int = 500
    max_answer_tokens: int = 400
    # Request cap where hidden thinking counts toward it (gemma with thinking on, gpt-oss).
    max_completion_tokens: int = 3000
    # Request cap for gemma with thinking off: the longest answer in spike S10 was 351 tokens.
    max_completion_tokens_no_thinking: int = 1000
    global_daily_cap: int = 150
    per_visitor_daily_cap: int = 10
    # Reply budget for the one-word question classifier (it must stop on its own inside this).
    classifier_max_tokens: int = 64
    # Longest wait for the classifier, per provider; a slower one counts as a failure (= normal).
    classifier_timeout_seconds: float = 5.0
    # The short model reply to questions about the assistant itself (see site.cards.help.facts).
    help_max_tokens: int = Field(200, gt=0)
    help_timeout_seconds: float = Field(20.0, gt=0)
    # Cloudflare's free allowance is 10,000 neurons/day; leave room for evals and the fallback.
    global_daily_neurons: float = 8000
    retention_days: int = 30


class ModelsCfg(_Strict):
    embedding: str
    embedding_dim: int
    embedding_batch: int = 20
    answer_order: list[str]
    neurons_per_m_tokens: dict[str, tuple[float, float]] = Field(default_factory=dict)
    # Cloudflare models with a thinking switch: model -> enable_thinking (D17: gemma off).
    thinking: dict[str, bool] = Field(default_factory=dict)
    # Models that do not think: capped at limits.max_answer_tokens, the visible-answer budget.
    non_reasoning: list[str] = Field(default_factory=list)


class ApiCfg(_Strict):
    # Browser origins allowed to call the API (CORS). Not a secret: it is the public site.
    cors_origins: list[str]


class CardCfg(_Strict):
    """A fixed card shown for questions like "what is VisiData?" (text lives here, not in code)."""
    label: str = Field(min_length=1)
    description: str = Field(min_length=1)  # tells the classifier which questions belong here
    paragraphs: list[str] = Field(min_length=1, max_length=4)
    links: bool = False  # show the start-here links (website, intro video, Getting Started)
    examples: bool = False  # show the first starter questions as clickable examples
    # Facts a model may use to answer questions about the assistant itself (the help card).
    facts: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("paragraphs", "facts")
    @classmethod
    def _no_blank_text(cls, v):
        if any(not p.strip() for p in v):
            raise ValueError("card text must not be blank")
        return v


class CardsCfg(_Strict):
    about: CardCfg
    help: CardCfg

    @model_validator(mode="after")
    def _help_needs_facts(self):
        if not self.help.facts:
            raise ValueError("the help card needs a fact sheet (facts)")
        return self


class SiteCfg(_Strict):
    """The public chat page. Text lives here, not in code (project specifics are config)."""
    url: str  # where the page is served; the invite link is built from it
    api_base_url: str
    title: str
    brand: str = Field(min_length=1)  # short name shown in the top bar
    greeting: str = Field(min_length=1)  # big line on the welcome screen
    tagline: str = Field(min_length=1)  # one plain sentence for visitors who have never used it
    about_url: str  # "What is ...?" link
    intro_video_url: str | None = None  # optional; the link is left out when unset
    getting_started_url: str | None = None  # optional; shown to visitors whose question was refused
    starter_questions: list[str] = Field(min_length=1, max_length=6)
    cards: CardsCfg
    privacy_notice: str
    # eval question id -> a note shown on /evals for answers that are wrong because of the docs
    known_wrong: dict[str, str] = {}

    @field_validator("about_url", "intro_video_url", "getting_started_url")
    @classmethod
    def _safe_https_url(cls, v):
        # These go into href attributes: https only, and no character that could break out.
        if v is not None and not (v.startswith("https://") and not re.search(r"[\s\"'<>`\\]", v)):
            raise ValueError("must be an https:// URL without spaces or quote/angle characters")
        return v


class Config(_Strict):
    project: ProjectCfg
    search: SearchCfg = SearchCfg()
    limits: LimitsCfg = LimitsCfg()
    models: ModelsCfg
    api: ApiCfg
    site: SiteCfg


def gate_problems(s: SearchCfg) -> list[str]:
    """The evidence gate (`evidence_threshold`) is compared with fused scores, so it depends on
    the weights. D31 chose the gate so that a piece found only by meaning search passes and one
    found only by word match (BM25) is refused. Returns what breaks that, if anything; re-derive
    the gate when this is not empty (docs/ops/deploy.md)."""
    if s.evidence_threshold <= 0:
        return []
    top = 1 / (s.rrf_k + 1)  # best possible score from one list, per unit of weight
    out = []
    if s.meaning_weight * top < s.evidence_threshold:
        out.append(f"a meaning-only top hit scores {s.meaning_weight * top:.4f}, below the gate "
                   f"{s.evidence_threshold}: such questions would be refused without a model call")
    if s.bm25_weight * top >= s.evidence_threshold:
        out.append(f"a BM25-only top hit scores {s.bm25_weight * top:.4f}, at or above the gate "
                   f"{s.evidence_threshold}: word-match-only results would no longer be refused")
    return out


def load_config(path: Path | str) -> Config:
    with open(path, encoding="utf-8") as f:
        return Config.model_validate(yaml.safe_load(f))


def with_provider(cfg: Config, entry: str) -> Config:
    """A copy of the config whose answer chain is just `entry`, to measure one model on its own."""
    if entry not in cfg.models.answer_order:
        raise ValueError(f"{entry!r} is not in models.answer_order: {cfg.models.answer_order}")
    forced = cfg.model_copy(deep=True)
    forced.models.answer_order = [entry]
    return forced
