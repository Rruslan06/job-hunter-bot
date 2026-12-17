from dataclasses import dataclass


@dataclass
class Vacancy:
    external_id: str      # Например: "habr_12345" или "hh_987654"
    source: str           # "habr" | "hh"
    title: str
    company: str
    salary: str
    url: str
    description: str


@dataclass
class AnalysisResult:
    score: int            # Оценка совпадения 1..10
    is_relevant: bool     # Стоит ли откликаться
    reason: str           # Кратко: что совпало / чего не хватает
    cover_letter: str     # Готовое сопроводительное письмо