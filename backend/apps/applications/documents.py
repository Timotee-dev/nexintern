"""
Application documents. Everything written here comes from `build_facts()`: the student's own
confirmed profile. Templates can only print those facts. When an AI provider is configured it
may rephrase them, and its text is rejected if it names a skill the student has not confirmed.
"""
from __future__ import annotations

import hashlib
import io
import json
from xml.sax.saxutils import escape

from django.db.models import Max
from django.utils import timezone

from apps.ai_engine import llm
from apps.opportunities.models import Opportunity
from apps.students.models import PlacementType, StudentDocument, StudentExperience
from apps.students.services import skills_mentioned

from .models import ApplicationDocument

K = ApplicationDocument.Kind


def build_facts(profile) -> dict:
    user, preference = profile.user, profile.preference
    experiences = list(profile.experiences.filter(confirmed=True).order_by("-start_date", "-created_at"))
    pick = lambda kind: [  # noqa: E731
        {"title": e.title, "organization": e.organization, "description": e.description.strip()} for e in experiences if e.kind == kind
    ]
    return {
        "full_name": user.full_name, "email": user.email, "phone": user.phone,
        "institution": profile.university.name if profile.university_id else "",
        "department": profile.department.name if profile.department_id else "",
        "course": profile.course_of_study, "level": profile.academic_level,
        "skills": sorted(r.skill.name for r in profile.skills.filter(confirmed=True).select_related("skill")),
        "skill_levels": {r.skill.name: r.level for r in profile.skills.filter(confirmed=True).select_related("skill")},
        "coursework": [e["title"] for e in pick(StudentExperience.Kind.COURSEWORK)],
        "projects": pick(StudentExperience.Kind.PROJECT),
        "certifications": pick(StudentExperience.Kind.CERTIFICATION),
        "experience": pick(StudentExperience.Kind.EXPERIENCE),
        "placement_type": preference.placement_type,
        "duration_months": preference.duration_months,
        "start_date": preference.expected_start_date.isoformat() if preference.expected_start_date else "",
    }


def _join(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _level(level):
    return f"{level}-level" if level.isdigit() else level


def _placement(facts):
    months = f"{facts['duration_months']}-month " if facts["duration_months"] else ""
    kind = "SIWES (industrial training) placement" if facts["placement_type"] == PlacementType.SIWES else "internship"
    return f"{months}{kind}"


def _start(facts):
    if not facts["start_date"]:
        return ""
    return " starting in " + timezone.datetime.fromisoformat(facts["start_date"]).strftime("%B %Y")


def _intro(facts):
    who = " ".join(p for p in [_level(facts["level"]), facts["course"], "student"] if p)
    article = "an" if who[:1].lower() in "aeiou" or who[:1] == "8" else "a"
    where = f" at {facts['institution']}" if facts["institution"] else ""
    return f"My name is {facts['full_name']}, {article} {who}{where}."


PRACTISED = ("intermediate", "advanced")


def skills_sentence(facts) -> str:
    """Says only what the student claimed. Skills marked beginner (or with no practice behind them) are described as studied, not used."""
    names = facts["skills"][:8]
    if not names:
        return ""
    levels = facts.get("skill_levels", {})
    practised = [n for n in names if levels.get(n) in PRACTISED]
    studied = [n for n in names if n not in practised]
    parts = []
    if practised:
        parts.append(f"My skills include {_join(practised)}.")
    if studied:
        parts.append(f"I have studied {_join(studied)} and I am keen to apply that knowledge in a practical setting." if not practised
                     else f"I have also studied {_join(studied)} and want to apply that knowledge in practice.")
    return " ".join(parts)


def company_context(opportunity) -> dict:
    """What we actually know about the organisation, so each email can say something true and specific about it."""
    company = opportunity.company
    does = (company.description or company.industry or "").strip()[:300]
    page = ""
    for source in company.sources.exclude(excerpt="").exclude(source_type="OTHER_PUBLIC").order_by("created_at")[:2]:
        page = " ".join(source.excerpt.split())[:600]
        break
    place = ", ".join(p for p in [getattr(opportunity.locations.first(), "city", ""), getattr(opportunity.locations.first(), "state", "")] if p)
    return {"name": company.name, "what_it_does": does, "from_its_website": page, "place": place}


def _body_paragraphs(facts, opportunity) -> list[str]:
    company = opportunity.company.name
    paragraphs = [f"{_intro(facts)} I am writing to apply for a {_placement(facts)} at {company}{_start(facts)}."]
    does = company_context(opportunity)["what_it_does"]
    if does and len(does) <= 120 and "\n" not in does:
        paragraphs[0] += f" I am drawn to {company} because of its work in {does[:1].lower() + does[1:].rstrip('.')}."
    detail = []
    if facts["skills"]:
        detail.append(skills_sentence(facts))
    if facts.get("coursework"):
        detail.append(f"My coursework includes {_join(facts['coursework'][:5])}.")
    if facts["projects"]:
        project = facts["projects"][0]
        first = project["description"].split(". ")[0].rstrip(".")
        detail.append(f"A recent project of mine is {project['title']}" + (f": {first}." if first else "."))
    if facts["certifications"]:
        detail.append(f"I hold {_join(c['title'] for c in facts['certifications'][:3])}.")
    if detail:
        paragraphs.append(" ".join(detail))
    if opportunity.evidence_level in (Opportunity.Evidence.UNCONFIRMED, Opportunity.Evidence.UNVERIFIED, Opportunity.Evidence.SPECULATIVE_INVITED):
        paragraphs.append("I understand you may not have an advertised opening at the moment. I would be grateful to be considered if a place is available.")
    return paragraphs


def _signature(facts):
    return "\n".join(p for p in [facts["full_name"], facts["phone"], facts["email"]] if p)


def attachments_sentence(attachment_kinds) -> str:
    names = {StudentDocument.Kind.CV: "my CV", StudentDocument.Kind.SIWES_LETTER: "my institution's SIWES introduction letter"}
    listed = [names[k] for k in attachment_kinds if k in names]
    if not listed:
        return ""
    return f"I have attached {_join(listed)} and a cover letter."


def subject_for(facts, opportunity) -> str:
    kind = "SIWES placement" if facts["placement_type"] == PlacementType.SIWES else "Internship"
    tail = ", ".join(p for p in [facts["course"], facts["institution"]] if p)
    return f"{kind} application: {facts['full_name']}" + (f" ({tail})" if tail else "")


def template_email(facts, opportunity, attachment_kinds=()) -> str:
    parts = ["Dear Hiring Team,", *_body_paragraphs(facts, opportunity)]
    closing = " ".join(p for p in [attachments_sentence(attachment_kinds), "Thank you for your time."] if p)
    return "\n\n".join([*parts, closing, "Yours faithfully,\n" + _signature(facts)])


def template_cover_letter(facts, opportunity) -> str:
    header = "\n".join(p for p in [facts["full_name"], facts["department"], facts["institution"], facts["phone"], facts["email"]] if p)
    addressee = "\n".join(["The Human Resources Manager,", opportunity.company.name + ","] + ([opportunity.company.headquarters + "."] if opportunity.company.headquarters else []))
    title = f"APPLICATION FOR {_placement(facts).upper()}"
    paragraphs = _body_paragraphs(facts, opportunity)
    paragraphs.append("I am eager to learn, to contribute to your team's work and to apply what I have studied in a professional setting. "
                      "I would welcome the opportunity to discuss my application.")
    return "\n\n".join([header, timezone.localdate().strftime("%d %B %Y"), addressee, "Dear Sir/Madam,", title, *paragraphs, "Yours faithfully,\n" + facts["full_name"]])


def template_phone_message(facts, opportunity) -> str:
    """A short WhatsApp / SMS message (and talking points for a call) for an organisation that only has a phone number."""
    skills = skills_sentence({**facts, "skills": facts["skills"][:4]}) if facts["skills"] else ""
    about = f"I am a {_level(facts['level'])} {facts['department'] or facts['course'] or ''} student at {facts['institution']}".replace("  ", " ").strip()
    lines = [f"Good day, I hope you are well. My name is {facts['full_name']}.", about + f", looking for {_placement(facts)}{_start(facts)}."]
    if skills:
        lines.append(skills)
    lines.append(f"Does {opportunity.company.name} take students for industrial training? I can send my CV right away.")
    lines.append(f"{facts['full_name']}" + (f", {facts['phone']}" if facts["phone"] else ""))
    return "\n\n".join(lines)


_WRITER = (
    "You write short, sincere application messages for Nigerian students seeking industrial training or internships. "
    "Use ONLY the facts in the FACTS JSON. Never add or imply skills, experience, grades, awards, certificates or projects "
    "that are not listed there. A skill whose level in skill_levels is 'beginner' or empty has only been studied: say the student has studied it, never that they use it or have experience of it. Plain text, no markdown, British English, 150 to 200 words, in short paragraphs. "
    "Make the message specific to this company: say in one sentence why this company interests the student, using ONLY the COMPANY CONTEXT, "
    "and connect it to one project, course or skill from FACTS that genuinely fits. If the context says little, keep that sentence general rather than guessing. "
    "Never mention pay, fees or what the company charges. Never start with 'I hope this email finds you well'. "
    "Start with 'Dear Hiring Team,' and end with 'Yours faithfully,' followed by the student's name, phone and email."
)


def unsupported_skills(text: str, facts: dict) -> list[str]:
    """Skills from the platform vocabulary that the text names but the student has not confirmed."""
    confirmed = {s.lower() for s in facts["skills"]}
    return [s.name for s in skills_mentioned(text) if s.name.lower() not in confirmed]


def write_email(facts, opportunity, attachment_kinds=(), *, user=None, task=None):
    """Returns (text, ai_generation or None). Falls back to the template whenever AI is off, over budget or unsafe."""
    template = template_email(facts, opportunity, attachment_kinds)
    if not llm.configured():
        return template, None
    prompt = "\n".join([
        "FACTS: " + json.dumps(facts, ensure_ascii=False),
        f"COMPANY: {opportunity.company.name}",
        "COMPANY CONTEXT (the only facts you may state about the company): " + json.dumps(company_context(opportunity), ensure_ascii=False),
        f"APPLYING FOR: {_placement(facts)}{_start(facts)}",
        "ADVERTISED OPENING: " + ("yes" if opportunity.evidence_level.startswith("CONFIRMED") else "no - say you would be grateful to be considered if a place is available"),
        "ATTACHMENTS TO MENTION: " + (attachments_sentence(attachment_kinds) or "none"),
    ])
    try:
        result = llm.complete("application_email", _WRITER, prompt, tier="large", user=user, task=task,
                              input_summary={"opportunity_id": str(opportunity.pk)})
    except (llm.LLMUnavailable, llm.LLMBudgetExceeded):
        return template, None
    text = result.text.strip()
    if len(text) < 120 or facts["full_name"] not in text or unsupported_skills(text, facts):
        return template, None  # the draft left the facts; use the template instead
    return text, result.generation


def add_document(application, kind, content="", *, file_bytes=None, source_document=None, ai_generation=None) -> ApplicationDocument:
    latest = application.documents.filter(kind=kind).aggregate(v=Max("version"))["v"] or 0
    digest = hashlib.sha256(file_bytes if file_bytes is not None else content.encode()).hexdigest()
    return ApplicationDocument.objects.create(
        application=application, kind=kind, version=latest + 1, content=content, sha256=digest,
        source_document=source_document, ai_generation=ai_generation,
    )


def latest(application, kind):
    return application.documents.filter(kind=kind).order_by("-version").first()


def split_subject(content: str) -> tuple[str, str]:
    first, _, rest = content.partition("\n")
    if first.lower().startswith("subject:"):
        return first[8:].strip(), rest.lstrip("\n")
    return "", content


# --- PDF ----------------------------------------------------------------------
def text_pdf(text: str, title: str = "") -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    buffer, styles = io.BytesIO(), getSampleStyleSheet()
    body = styles["BodyText"]
    body.fontSize, body.leading = 11, 16
    story = []
    for block in text.split("\n\n"):
        story += [Paragraph(escape(block).replace("\n", "<br/>"), body), Spacer(1, 0.35 * cm)]
    SimpleDocTemplate(buffer, pagesize=A4, title=title, leftMargin=2.5 * cm, rightMargin=2.5 * cm, topMargin=2.5 * cm, bottomMargin=2.5 * cm).build(story)
    return buffer.getvalue()


def cv_pdf(facts: dict) -> bytes:
    """A plain one-column CV built only from confirmed profile facts. Empty sections are left out."""
    def section(title, lines):
        return f"{title.upper()}\n" + "\n".join(lines) if lines else ""

    def entries(items):
        return [" - ".join(p for p in [i["title"], i["organization"]] if p) + (f": {i['description']}" if i["description"] else "") for i in items]

    education = " ".join(p for p in [facts["course"], f"({_level(facts['level'])})" if facts["level"] else ""] if p)
    who = " ".join(p for p in [_level(facts["level"]), facts["course"], "student"] if p)
    summary = f"{who[:1].upper() + who[1:]}" + (f" at {facts['institution']}" if facts["institution"] else "") + f", seeking a {_placement(facts)}{_start(facts)}."
    skill_lines = [", ".join(n for n in facts["skills"] if facts["skill_levels"].get(n) in PRACTISED)] if any(facts["skill_levels"].get(n) in PRACTISED for n in facts["skills"]) else []
    studied = [n for n in facts["skills"] if facts["skill_levels"].get(n) not in PRACTISED]
    blocks = [
        facts["full_name"] + "\n" + " | ".join(p for p in [facts["email"], facts["phone"]] if p),
        section("Profile", [summary]) if who != "student" or facts["institution"] else "",
        section("Education", [", ".join(p for p in [education, facts["department"], facts["institution"]] if p)] if education or facts["institution"] else []),
        section("Skills", skill_lines),
        section("Knowledge areas (studied)" if skill_lines else "Knowledge areas", [", ".join(studied)] if studied else []),
        section("Relevant coursework", [", ".join(facts["coursework"])] if facts["coursework"] else []),
        section("Projects", entries(facts["projects"])),
        section("Experience", entries(facts["experience"])),
        section("Certifications", entries(facts["certifications"])),
    ]
    return text_pdf("\n\n".join(b for b in blocks if b), title=f"{facts['full_name']} - CV")


GENERATED_CV_NAME = "CV (built by NEXINTERN).pdf"


def ensure_cv(profile):
    """
    A student who has no CV of their own still applies with one: build it from the confirmed profile, and keep it in step with
    the profile. A CV the student uploaded is never replaced. Returns the CV document, or None if there is nothing to put in one.
    """
    import hashlib
    from django.core.files.base import ContentFile
    from django.utils import timezone as tz
    cvs = profile.documents.filter(kind=StudentDocument.Kind.CV, deleted_at__isnull=True).order_by("-created_at")
    own = [d for d in cvs if d.original_name != GENERATED_CV_NAME]
    if own:
        return own[0]
    facts = build_facts(profile)
    if not (facts["institution"] or facts["course"] or facts["skills"]):
        return None
    data = cv_pdf(facts)
    digest = hashlib.sha256(data).hexdigest()
    current = cvs.first()
    if current and current.sha256 == digest:
        return current
    document = StudentDocument(student=profile, kind=StudentDocument.Kind.CV, original_name=GENERATED_CV_NAME, content_type="application/pdf",
                               size_bytes=len(data), sha256=digest, extraction_status=StudentDocument.Extraction.NOT_REQUESTED)
    document.file.save("cv.pdf", ContentFile(data), save=False)
    document.save()
    cvs.exclude(pk=document.pk).update(deleted_at=tz.now())  # older generated versions
    return document
