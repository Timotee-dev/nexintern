"""
Placement matching. Deterministic and explainable: no model produces a score.

Each factor returns a value from 0 to 1 and a plain-language reason. The score is the weighted
average (weights in settings.MATCH_WEIGHTS), scaled to 0-100. Hard blockers make an
opportunity ineligible and it gets no score at all.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from django.conf import settings
from django.utils import timezone

from apps.students.models import PlacementType

from .models import Opportunity

E = Opportunity.Evidence
_STOP = {"and", "the", "for", "with", "from", "that", "this", "our", "are", "you", "will", "have", "all", "any", "not",
         "placement", "application", "speculative", "students", "student", "intern", "internship", "siwes"}


def tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z+#.]{2,}", (text or "").lower()) if w not in _STOP}


@dataclass
class StudentSnapshot:
    course: str
    skill_ids: set
    skill_names: dict  # id -> name
    states: list
    residence: str
    remote_ok: bool
    placement_type: str
    duration_months: int | None
    start_date: object
    interests: set
    anywhere: bool = False  # asked to look all over Nigeria: other states are a lower score, not a blocker

    @classmethod
    def of(cls, profile, anywhere=False, states=None) -> "StudentSnapshot":
        preference = profile.preference
        skills = {row.skill_id: row.skill.name for row in profile.skills.filter(confirmed=True).select_related("skill")}
        interest_text = " ".join([profile.interests, profile.bio, " ".join(preference.preferred_industries)])
        return cls(
            course=profile.course_of_study.strip(), skill_ids=set(skills), skill_names=skills,
            states=[s.lower() for s in (states if states else preference.preferred_states)], residence=profile.state_of_residence.lower(),
            remote_ok=preference.remote_ok or preference.placement_type == PlacementType.JOB, placement_type=preference.placement_type,
            duration_months=preference.duration_months, start_date=preference.expected_start_date,
            interests=tokens(interest_text), anywhere=anywhere,
        )


@dataclass
class Match:
    opportunity: Opportunity
    eligible: bool = True
    score: float | None = None
    factors: list = field(default_factory=list)
    blockers: list = field(default_factory=list)
    missing_skills: list = field(default_factory=list)

    def explanation(self) -> dict:
        return {"score": self.score, "eligible": self.eligible, "factors": self.factors, "blockers": self.blockers,
                "missing_skills": self.missing_skills, "weights": settings.MATCH_WEIGHTS}


def _course(student, opportunity):
    eligible = [c for c in opportunity.eligible_courses if c]
    if not eligible:
        return 0.6, "Open to any course", None
    if not student.course:
        return 0.0, "Your course is not set", None
    mine, mine_tokens = student.course.lower(), tokens(student.course)
    for course in eligible:
        other, other_tokens = course.lower(), tokens(course)
        overlap = len(mine_tokens & other_tokens) / max(len(mine_tokens | other_tokens), 1)
        if mine in other or other in mine or overlap >= 0.5:
            return 1.0, f"Your course matches an eligible course ({course})", None
    return 0.0, "", f"Only open to: {', '.join(eligible[:5])}"


def _skills(student, opportunity):
    rows = list(opportunity.skills.all())
    if not rows:
        return 0.5, "No specific skills listed", []
    required = [r for r in rows if r.required]
    have = [r for r in rows if r.skill_id in student.skill_ids]
    total = 2 * len(required) + (len(rows) - len(required))
    got = sum(2 if r.required else 1 for r in have)
    missing = [r.skill.name for r in required if r.skill_id not in student.skill_ids]
    names = ", ".join(r.skill.name for r in have[:6])
    reason = f"You have {len(have)} of {len(rows)} listed skills" + (f" ({names})" if names else "")
    return got / total, reason, missing


def _location(student, opportunity):
    if opportunity.work_mode == Opportunity.WorkMode.REMOTE:
        return (1.0, "Remote placement") if student.remote_ok else (0.0, "Remote, and you asked for physical placements")
    states = [l.state for l in opportunity.locations.all()] or [l.state for l in opportunity.company.locations.all()]
    if not states:
        return 0.3, "Location not known"
    for state in states:
        if state.lower() in student.states:
            return 1.0, f"In {state}, one of your preferred states"
    for state in states:
        if state.lower() == student.residence:
            return 0.7, f"In {state}, where you live"
    if student.anywhere:
        return 0.4, f"In {', '.join(sorted(set(states)))}; you asked to look all over Nigeria"
    reason = f"In {', '.join(sorted(set(states)))}, outside your preferred states"
    return 0.0, reason, reason  # the student said where they can be; elsewhere is not a match


def _duration(student, opportunity):
    if student.placement_type == PlacementType.JOB:
        return 0.5, "Not relevant to a job"
    low, high, want = opportunity.duration_months_min, opportunity.duration_months_max, student.duration_months
    if want is None or (low is None and high is None):
        return 0.5, "Duration not stated"
    if (low is None or want >= low) and (high is None or want <= high):
        return 1.0, f"Fits your {want}-month placement"
    span = f"{low or '?'}-{high or '?'} months"
    return 0.0, f"Offers {span}; you need {want}"


def _start(student, opportunity):
    if student.placement_type == PlacementType.JOB:
        return 0.5, "Not relevant to a job"
    if not opportunity.start_date or not student.start_date:
        return 0.5, "Start date not stated"
    gap = abs((opportunity.start_date - student.start_date).days)
    if gap <= 45:
        return 1.0, "Starts around when you need"
    return (0.5, "Starts within three months of your date") if gap <= 90 else (0.0, "Start date is far from yours")


def _evidence(student, opportunity):
    level, wants_siwes = opportunity.evidence_level, student.placement_type == PlacementType.SIWES
    label = opportunity.get_evidence_level_display()
    if level == E.CONFIRMED_JOB:
        return (1.0 if student.placement_type == PlacementType.JOB else 0.3), label
    if level == E.CONFIRMED_SIWES:
        return (1.0 if wants_siwes else 0.7), label
    if level == E.CONFIRMED_INTERNSHIP:
        return (0.7 if wants_siwes else 1.0), label
    return {E.SPECULATIVE_INVITED: 0.6, E.UNCONFIRMED: 0.3}.get(level, 0.1), label


def _interests(student, opportunity):
    theirs = tokens(" ".join([opportunity.title, opportunity.description, opportunity.company.industry, opportunity.company.description]))
    if not student.interests or not theirs:
        return 0.5, "Not enough information to compare interests"
    shared = student.interests & theirs
    if not shared:
        return 0.0, "No overlap with your stated interests"
    return min(1.0, len(shared) / 3), f"Overlaps with your interests ({', '.join(sorted(shared)[:4])})"


FACTORS = {"course": _course, "skills": _skills, "location": _location, "evidence": _evidence,
           "duration": _duration, "start_date": _start, "interests": _interests}


def evaluate(student: StudentSnapshot, opportunity: Opportunity) -> Match:
    match = Match(opportunity)
    if opportunity.status != Opportunity.Status.OPEN:
        match.blockers.append("No longer open")
    if opportunity.deadline and opportunity.deadline < timezone.localdate():
        match.blockers.append("The deadline has passed")
    if opportunity.kind == Opportunity.Kind.JOB and student.placement_type != PlacementType.JOB:
        match.blockers.append("A job; you are looking for a placement")
    if student.placement_type == PlacementType.JOB and opportunity.kind != Opportunity.Kind.JOB:
        match.blockers.append("A placement; you are looking for a remote job")
    if opportunity.kind == Opportunity.Kind.GRADUATE_INTERNSHIP and student.placement_type != PlacementType.GRADUATE:
        match.blockers.append("For graduates only")

    weights = {name: w for name, w in settings.MATCH_WEIGHTS.items() if name in FACTORS and w > 0}
    earned = 0.0
    for name, factor in FACTORS.items():
        result = factor(student, opportunity)
        value, reason = result[0], result[1]
        if name in ("course", "location") and len(result) > 2 and result[2]:
            match.blockers.append(result[2])  # blockers apply whatever the weights are
            reason = result[2]
        if name == "skills":
            match.missing_skills = result[2]
        weight = weights.get(name)
        if weight:
            earned += weight * value
            match.factors.append({"factor": name, "weight": weight, "value": round(value, 2), "points": round(weight * value, 1), "reason": reason})

    match.eligible = not match.blockers
    if match.eligible and weights:
        match.score = round(100 * earned / sum(weights.values()), 1)
    return match


def rank(profile, opportunities=None, include_ineligible=False, anywhere=False, states=None) -> list[Match]:
    student = StudentSnapshot.of(profile, anywhere=anywhere, states=states)
    if opportunities is None:
        opportunities = (
            Opportunity.objects.filter(status=Opportunity.Status.OPEN, company__deleted_at__isnull=True)
            .select_related("company").prefetch_related("locations", "skills__skill", "company__locations")[:500]
        )
    matches = [evaluate(student, o) for o in opportunities]
    if not include_ineligible:
        matches = [m for m in matches if m.eligible]
    return sorted(matches, key=lambda m: (m.eligible, m.score or 0), reverse=True)
