"""Pydantic schemas for every AI reply. OpenAI strict mode needs every field
required, so optional values are nullable instead of defaulted."""

from typing import Literal

from pydantic import BaseModel, Field


# Syllabus (fallback when the table parser finds nothing) --------------------

class AssessmentPart(BaseModel):
    component: str
    marks: int


class SyllabusDay(BaseModel):
    n: int = Field(description="Day number exactly as printed")
    topic: str = Field(description="Topic text exactly as printed")


class SyllabusSubject(BaseModel):
    code: str
    title: str
    duration_hours: int | None
    ceus: float | None
    description: str
    learning_outcome: str
    assessment: list[AssessmentPart]
    days: list[SyllabusDay]


class SyllabusResult(BaseModel):
    course_name: str
    subjects: list[SyllabusSubject]


# Cases ----------------------------------------------------------------------

class Criterion(BaseModel):
    label: str = Field(description="Short criterion name, e.g. 'Decision', 'Reasoning', 'Method'")
    marks: int
    kind: Literal["decision", "reasoning", "completeness", "method", "result", "interpretation", "other"]


class ExpectedValue(BaseModel):
    label: str = Field(description="What the number is, e.g. 'Bonus'")
    value: float
    tolerance: float = Field(description="Allowed difference, e.g. 0.5 for rupees")
    unit: str = Field(description="Rs, %, points, units, or empty")


class QuestionDraft(BaseModel):
    text: str
    type: Literal["open", "calculation"]
    marks: int
    criteria: list[Criterion]
    suggested_answer: str
    expected: list[ExpectedValue] = Field(description="Numbers the code checks. Empty for open questions.")


class CaseDraft(BaseModel):
    company: str = Field(description="Real company name")
    industry: str
    title: str = Field(description="Short case title, a question or tension, max 8 words")
    hook: str = Field(description="One line for students choosing a case, max 20 words")
    background: str = Field(description="1 to 2 sentences of real, checkable facts about the company")
    source: str = Field(description="Where the facts come from: document name and year")
    situation: str = Field(description="Invented classroom scenario starting 'Imagine...'")
    task: str = Field(description="One line telling students how to answer")
    marking_note: str = Field(description="How the AI marks this case, 1 to 3 sentences")
    questions: list[QuestionDraft]


class CaseBatch(BaseModel):
    cases: list[CaseDraft]


# Rules ------------------------------------------------------------------------

class RuleSuggestion(BaseModel):
    has_rule: bool = Field(description="False when the change is specific to this one case")
    text: str = Field(description="One general instruction for future cases or marking, imperative mood")
    kind: Literal["writing", "marking"]
    scope: Literal["all", "subject", "day_type"]
    reason: str


class CaseEditResult(BaseModel):
    case: CaseDraft
    reply: str = Field(description="Short reply to the admin, 1 to 2 sentences")
    change_summary: str = Field(description="What changed, as a short list in one line")
    rule: RuleSuggestion


# Marking ----------------------------------------------------------------------

class CriterionMark(BaseModel):
    # Field order matters: the model writes the gaps before it decides the mark.
    label: str
    max_marks: int
    evidence: str = Field(description="Exact quote from the student's answer, or empty if none")
    gaps: str = Field(default="", description=(
        "One sentence: what a perfect answer would add or fix for this criterion. Write 'none' only if "
        "nothing at all could be improved"))
    status: Literal["met", "partly", "not_met"]
    marks: float
    reason: str = Field(description="One short sentence")
    confidence: float = Field(description="0 to 1, how sure you are of this mark")


class QuestionMarking(BaseModel):
    criteria: list[CriterionMark]
    feedback: str = Field(description="1 to 2 sentences for the student about this question")


class FeedbackDraft(BaseModel):
    feedback: str = Field(description="3 to 5 sentences to the student: strengths, one thing to improve")
