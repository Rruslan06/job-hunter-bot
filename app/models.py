from dataclasses import dataclass


@dataclass
class Vacancy:
    external_id: str
    source: str
    title: str
    company: str
    salary: str
    url: str
    description: str


@dataclass
class AnalysisResult:
    score: int
    is_relevant: bool
    reason: str
    cover_letter: str


@dataclass
class StoredVacancy:
    external_id: str
    source: str
    title: str
    company: str
    salary: str
    url: str
    description: str
    score: int
    reason: str
    cover_letter: str
    status: str  # "new" | "applied" | "skipped" | "rejected"