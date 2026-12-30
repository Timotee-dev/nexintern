"""
Application documents. Everything written here comes from `build_facts()`: the student's own
confirmed profile. Templates can only print those facts. When an AI provider is configured it
may rephrase them, and its text is rejected if it names a skill the student has not confirmed.
"""
from __future__ import annotations

import hashlib
import io
import re
import json
from xml.sax.saxutils import escape

from django.db.models import Max
from pydantic import BaseModel
from django.utils import timezone

from apps.ai_engine import llm
from apps.opportunities.models import Opportunity
from apps.students.models import PlacementType, StudentDocument, StudentExperience
from apps.students.services import skills_mentioned

from .models import ApplicationDocument

K = ApplicationDocument.Kind


def _span(start, end) -> str:
    if not start and not end:
        return ""
    fmt = lambda d: d.strftime("%b %Y")  # noqa: E731
    return f"{fmt(start)} - {fmt(end) if end else 'Present'}" if start else fmt(end)


def build_facts(profile) -> dict:
    user, preference = profile.user, profile.preference
    experiences = list(profile.experiences.filter(confirmed=True).order_by("-start_date", "-created_at"))
    pick = lambda kind: [  # noqa: E731
        {"title": e.title, "organization": e.organization, "description": e.description.strip(), "url": e.url, "dates": _span(e.start_date, e.end_date)}
        for e in experiences if e.kind == kind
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


def _is_job(facts) -> bool:
    return facts["placement_type"] == PlacementType.JOB


def for_opportunity(facts: dict, opportunity) -> dict:
    """A student can look for placements and jobs at once: what each message says follows the opportunity, not the saved preference."""
    is_job = opportunity.kind == "JOB"
    if is_job == _is_job(facts):
        return facts
    return {**facts, "placement_type": PlacementType.JOB if is_job else PlacementType.SIWES}


def _placement(facts):
    if _is_job(facts):
        return "remote software role" if "computer" in facts["course"].lower() or "software" in facts["course"].lower() else "remote role"
    months = f"{facts['duration_months']}-month " if facts["duration_months"] else ""
    kind = "SIWES (industrial training) placement" if facts["placement_type"] == PlacementType.SIWES else "internship"
    return f"{months}{kind}"


def _start(facts):
    if _is_job(facts) or not facts["start_date"]:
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
    if _is_job(facts):
        paragraphs = [f"{_intro(facts)} I am writing to apply for the {opportunity.title} role at {company}. I am looking for remote work and can work with a distributed team."]
    else:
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
    facts = for_opportunity(facts, opportunity)
    if _is_job(facts):
        return f"Application for {opportunity.title}: {facts['full_name']}"
    kind = "SIWES placement" if facts["placement_type"] == PlacementType.SIWES else "Internship"
    tail = ", ".join(p for p in [facts["course"], facts["institution"]] if p)
    return f"{kind} application: {facts['full_name']}" + (f" ({tail})" if tail else "")


def template_email(facts, opportunity, attachment_kinds=()) -> str:
    facts = for_opportunity(facts, opportunity)
    parts = ["Dear Hiring Team,", *_body_paragraphs(facts, opportunity)]
    closing = " ".join(p for p in [attachments_sentence(attachment_kinds), "Thank you for your time."] if p)
    return "\n\n".join([*parts, closing, "Yours faithfully,\n" + _signature(facts)])


def template_cover_letter(facts, opportunity) -> str:
    facts = for_opportunity(facts, opportunity)
    header = "\n".join(p for p in [facts["full_name"], facts["department"], facts["institution"], facts["phone"], facts["email"]] if p)
    addressee = "\n".join(["The Human Resources Manager,", opportunity.company.name + ","] + ([opportunity.company.headquarters + "."] if opportunity.company.headquarters else []))
    title = f"APPLICATION FOR {opportunity.title.upper()}" if _is_job(facts) else f"APPLICATION FOR {_placement(facts).upper()}"
    paragraphs = _body_paragraphs(facts, opportunity)
    paragraphs.append("I am eager to learn, to contribute to your team's work and to apply what I have studied in a professional setting. "
                      "I would welcome the opportunity to discuss my application.")
    return "\n\n".join([header, timezone.localdate().strftime("%d %B %Y"), addressee, "Dear Sir/Madam,", title, *paragraphs, "Yours faithfully,\n" + facts["full_name"]])


def template_phone_message(facts, opportunity) -> str:
    facts = for_opportunity(facts, opportunity)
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


_JOB_RULES = (
    " This is an application for an advertised remote JOB, not a placement: do not mention SIWES, industrial training or internships. "
    "Address the role by its title, connect one or two of the student's real projects or confirmed skills to what the posting asks for, "
    "and say plainly that the student is at university and looking for remote work. Never claim experience the FACTS do not show."
)


def unsupported_skills(text: str, facts: dict) -> list[str]:
    """Skills from the platform vocabulary that the text names but the student has not confirmed."""
    confirmed = {s.lower() for s in facts["skills"]}
    return [s.name for s in skills_mentioned(text) if s.name.lower() not in confirmed]


def write_email(facts, opportunity, attachment_kinds=(), *, user=None, task=None):
    """Returns (text, ai_generation or None). Falls back to the template whenever AI is off, over budget or unsafe."""
    facts = for_opportunity(facts, opportunity)
    template = template_email(facts, opportunity, attachment_kinds)
    if not llm.configured():
        return template, None
    prompt = "\n".join([
        "FACTS: " + json.dumps(facts, ensure_ascii=False),
        f"COMPANY: {opportunity.company.name}",
        "COMPANY CONTEXT (the only facts you may state about the company): " + json.dumps(company_context(opportunity), ensure_ascii=False),
        f"APPLYING FOR: {_placement(facts)}{_start(facts)}" + (f" - the advertised job '{opportunity.title}'. JOB POSTING: {(opportunity.description + ' ' + opportunity.requirements)[:900]}" if _is_job(facts) else ""),
        "ADVERTISED OPENING: " + ("yes" if opportunity.evidence_level.startswith("CONFIRMED") else "no - say you would be grateful to be considered if a place is available"),
        "ATTACHMENTS TO MENTION: " + (attachments_sentence(attachment_kinds) or "none"),
    ])
    try:
        result = llm.complete("application_email", _WRITER + (_JOB_RULES if _is_job(facts) else ""), prompt, tier="large", user=user, task=task,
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


def _bullets(text: str) -> list[str]:
    """One bullet per line, or per sentence when it was written as a paragraph."""
    lines = [ln.strip(" -*\u2022\t") for ln in text.splitlines() if ln.strip()]
    if len(lines) == 1 and len(lines[0]) > 110:
        lines = [p.strip().rstrip(".") + "." for p in re.split(r"(?<=[.!?])\s+", lines[0]) if p.strip()]
    return lines


_SKILL_GROUPS = (
    ("Languages", ("python", "java", "javascript", "typescript", "c++", "c#", "c", "php", "sql", "go", "kotlin", "dart", "html", "css", "bash")),
    ("Frameworks", ("django", "django rest framework", "drf", "flask", "fastapi", "react", "next.js", "node.js", "express", "spring", "laravel", "flutter", "celery", "bootstrap", "tailwind")),
    ("Data and AI", ("machine learning", "data analysis", "pandas", "numpy", "tensorflow", "pytorch", "excel", "power bi", "tableau", "postgresql", "mysql", "sqlite", "mongodb")),
    ("Chemistry and lab", ("organic chemistry", "medicinal chemistry", "pharmaceutical chemistry", "analytical chemistry", "biochemistry", "pharmacology", "spectroscopy", "chromatography", "titration", "drug design", "good laboratory practice", "laboratory safety", "laboratory techniques", "microbiology", "quality control", "chemdraw", "research")),
    ("Security", ("network security", "cryptography", "ethical hacking", "penetration testing", "information security", "digital forensics", "incident response", "risk assessment", "security operations", "wireshark", "kali linux", "cloud security")),
    ("Tools", ("git", "github", "docker", "linux", "postman", "figma", "aws", "render", "vs code")),
)


def _group_skills(names) -> list[tuple[str, list[str]]]:
    groups, used = [], set()
    for title, keys in _SKILL_GROUPS:
        found = [n for n in names if n.lower() in keys and n not in used]
        if found:
            groups.append((title, found))
            used.update(found)
    rest = [n for n in names if n not in used]
    if rest:
        groups.append(("Other skills" if groups else "Skills", rest))
    return groups


def _plain_summary(facts: dict) -> str:
    who = " ".join(p for p in [_level(facts["level"]), facts["course"], "student"] if p)
    first = f"{who[:1].upper() + who[1:]}" + (f" at {facts['institution']}" if facts["institution"] else "") + "."
    practised = [n for n in facts["skills"] if facts["skill_levels"].get(n) in PRACTISED]
    studied = [n for n in facts["skills"] if n not in practised]
    parts = [first]
    if practised:
        parts.append(f"Hands-on with {_join(practised[:5])}" + (f", with {len(facts['projects'])} project{'s' if len(facts['projects']) != 1 else ''} built." if facts["projects"] else "."))
    if studied:
        parts.append(f"Has studied {_join(studied[:5])} and is ready to turn theory into practice.")
    parts.append(f"Looking for a {_placement(facts)}{_start(facts)} where I can contribute and grow.")
    return " ".join(parts)


class _CvProject(BaseModel):
    title: str
    bullets: list[str]


class _CvSections(BaseModel):
    summary: str
    projects: list[_CvProject] = []
    experience: list[_CvProject] = []


_CV_WRITER = (
    "You write the content of a one-page CV for a Nigerian university student seeking a placement. Make it sharp, confident and specific, "
    "the way a strong career coach would. Use ONLY the facts given: never invent employers, numbers, results, tools, dates or skills. "
    "Skills marked beginner were studied, not used in practice, so never say the student 'built' or 'used' them. "
    "Return JSON: {\"summary\": 3 short sentences in the first person implied (no 'I'), covering who they are, what they can do and what they want; "
    "\"projects\": [{\"title\": exact title given, \"bullets\": 2-4 bullets}], \"experience\": [same shape]}. "
    "Each bullet starts with a strong past-tense action verb (Built, Designed, Implemented, Deployed, Integrated...), states what and how, "
    "and stays under 22 words. Rewrite the student's own description, do not add claims beyond it. If a description is thin, write fewer bullets rather than pad."
)


def cv_content(facts: dict, *, user=None) -> dict:
    """Summary and bullets for the CV. AI rewrites them when it can; every claim is checked against the facts, else the plain version is used."""
    plain = {
        "summary": _plain_summary(facts),
        "projects": {i["title"]: _bullets(i["description"]) for i in facts["projects"]},
        "experience": {i["title"]: _bullets(i["description"]) for i in facts["experience"]},
    }
    if not llm.configured():
        return plain
    wanted = {"projects": [i["title"] for i in facts["projects"]], "experience": [i["title"] for i in facts["experience"]]}
    prompt = "FACTS: " + json.dumps({k: v for k, v in facts.items() if k not in ("email", "phone")}, ensure_ascii=False)
    try:
        result = llm.complete("cv_content", _CV_WRITER, prompt, tier="large", schema=_CvSections, user=user, max_tokens=1400)
    except (llm.LLMUnavailable, llm.LLMBudgetExceeded, llm.PermanentError, llm.RetryableError):
        return plain
    except Exception:  # noqa: BLE001  the CV must still be built if the model misbehaves
        return plain
    data = result.data or {}
    text = " ".join([data.get("summary", "")] + [b for k in ("projects", "experience") for e in data.get(k, []) for b in e.get("bullets", [])])
    if len(data.get("summary", "")) < 60 or unsupported_skills(text, facts):
        return plain
    out = dict(plain, summary=data["summary"].strip())
    for key in ("projects", "experience"):
        for entry in data.get(key, []):
            bullets = [b.strip() for b in entry.get("bullets", []) if 8 < len(b.strip()) < 220]
            if entry.get("title") in wanted[key] and bullets:
                out[key][entry["title"]] = bullets[:4]
    return out


def cv_pdf(facts: dict, content: dict | None = None) -> bytes:
    """
    A two-column A4 CV: dark name banner, tinted sidebar (contact, skills with level dots, studied topics, coursework) and a main
    column (profile, education, projects, experience, certifications). Built only from confirmed facts.
    """
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import BaseDocTemplate, Flowable, Frame, KeepTogether, ListFlowable, ListItem, PageTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.platypus.frames import Frame as _F  # noqa: F401

    content = content or cv_content(facts)
    navy, teal, mint = colors.HexColor("#0e1b2c"), colors.HexColor("#11a683"), colors.HexColor("#d9f3ec")
    ink, grey, tint, rule = colors.HexColor("#1b2535"), colors.HexColor("#5d6b7e"), colors.HexColor("#eef2f6"), colors.HexColor("#d3dbe5")
    W, H = A4
    band, side_w, margin, gap = 42 * mm, 66 * mm, 12 * mm, 9 * mm

    def style(name, **kw):
        base = dict(fontName="Helvetica", fontSize=9.6, leading=13.4, textColor=ink)
        base.update(kw)
        return ParagraphStyle(name, **base)

    S = {
        "h": style("h", fontName="Helvetica-Bold", fontSize=11.5, leading=14, textColor=navy, spaceBefore=12, spaceAfter=1),
        "body": style("body"),
        "title": style("title", fontName="Helvetica-Bold", fontSize=10.6, leading=14),
        "sub": style("sub", fontSize=9, leading=12.5, textColor=grey),
        "date": style("date", fontSize=8.8, leading=14, textColor=teal, fontName="Helvetica-Bold", alignment=TA_RIGHT),
        "bullet": style("bullet", fontSize=9.5, leading=13),
        "sh": style("sh", fontName="Helvetica-Bold", fontSize=9.6, leading=12, textColor=navy, spaceBefore=11, spaceAfter=4),
        "sk": style("sk", fontSize=9.2, leading=12),
        "skgroup": style("skgroup", fontName="Helvetica-Bold", fontSize=7.8, leading=10, textColor=grey, spaceBefore=5, spaceAfter=1),
        "contact": style("contact", fontSize=8.8, leading=12, textColor=ink),
        "label": style("label", fontName="Helvetica-Bold", fontSize=7.6, leading=9.5, textColor=teal),
    }
    esc = escape
    P = lambda text, key: Paragraph(esc(text), S[key])  # noqa: E731

    class Dots(Flowable):
        def __init__(self, n, total=5, width=24 * mm):
            super().__init__()
            self.n, self.total, self.width, self.height = n, total, width, 4 * mm

        def draw(self):
            for i in range(self.total):
                self.canv.setFillColor(teal if i < self.n else rule)
                self.canv.circle(i * 4.4 * mm + 1.6 * mm, 1.6 * mm, 1.3 * mm, stroke=0, fill=1)

    def heading(text):
        class Bar(Flowable):
            def wrap(self, aw, ah):
                self.aw = aw
                return aw, 3.2 * mm

            def draw(self):
                self.canv.setStrokeColor(teal)
                self.canv.setLineWidth(2)
                self.canv.line(0, 1.2 * mm, 12 * mm, 1.2 * mm)
                self.canv.setStrokeColor(rule)
                self.canv.setLineWidth(0.6)
                self.canv.line(12 * mm, 1.2 * mm, self.aw, 1.2 * mm)
        return [P(text.upper(), "h"), Bar(), Spacer(1, 3)]

    main_w = W - side_w - margin - gap - 2 * 6  # frame padding
    # ---------- sidebar ----------
    side = []
    contact = [("EMAIL", facts["email"]), ("PHONE", facts["phone"]), ("SCHOOL", facts["institution"])]
    for label, value in contact:
        if value:
            side += [P(label, "label"), P(value, "contact"), Spacer(1, 4)]
    practised = [n for n in facts["skills"] if facts["skill_levels"].get(n) in PRACTISED]
    studied = [n for n in facts["skills"] if n not in practised]
    level_dots = {"beginner": 2, "intermediate": 3, "advanced": 5}
    if practised:
        side.append(P("SKILLS", "sh"))
        for title, names in _group_skills(practised):
            side.append(P(title.upper(), "skgroup"))
            for n in names:
                row = Table([[P(n, "sk"), Dots(level_dots.get(facts["skill_levels"].get(n), 3))]], colWidths=[side_w - margin - 6 - 28 * mm, 26 * mm])
                row.hAlign = "LEFT"
                row.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
                side.append(row)
    if studied:
        side.append(P("STUDIED" if practised else "KNOWLEDGE AREAS", "sh"))
        for title, names in _group_skills(studied):
            if len(_group_skills(studied)) > 1:
                side.append(P(title.upper(), "skgroup"))
            side += [P(n, "sk") for n in names]
    if facts.get("coursework"):
        side.append(P("COURSEWORK", "sh"))
        side += [P(c, "sk") for c in facts["coursework"][:14]]

    # ---------- main column ----------
    def entry(title, org="", dates="", url="", bullets=()):
        head = Table([[P(title, "title"), P(dates, "date")]], colWidths=[main_w * 0.7, main_w * 0.3] if dates else [main_w, 0])
        head.hAlign = "LEFT"
        head.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        block = [head]
        meta = "  |  ".join(x for x in [org, url] if x)
        if meta:
            block.append(P(meta, "sub"))
        if bullets:
            block += [Spacer(1, 2), ListFlowable([ListItem(P(t, "bullet"), leftIndent=11) for t in bullets], bulletType="bullet", start="\u2022", leftIndent=11, bulletFontSize=8, bulletColor=teal)]
        block.append(Spacer(1, 7))
        return KeepTogether(block)

    main = heading("Profile") + [P(content["summary"], "body")]
    education = " - ".join(p for p in [facts["course"], facts["department"] if facts["department"] != facts["course"] else ""] if p)
    if facts["institution"] or education:
        main += heading("Education")
        main.append(entry(facts["institution"] or education, org=(education if facts["institution"] else "") + (f"  ({_level(facts['level'])})" if facts["level"] else "")))
    for title, key in (("Projects", "projects"), ("Experience", "experience")):
        if facts[key]:
            main += heading(title)
            main += [entry(i["title"], i["organization"], i.get("dates", ""), i.get("url", ""), content[key].get(i["title"], [])) for i in facts[key]]
    if facts["certifications"]:
        main += heading("Certifications")
        main += [entry(i["title"], i["organization"], i.get("dates", ""), i.get("url", ""), _bullets(i["description"])) for i in facts["certifications"]]

    # ---------- page ----------
    initials = "".join(w[0] for w in facts["full_name"].split()[:2]).upper()

    def decorate(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(tint)
        canvas.rect(0, 0, side_w, H - (band if doc.page == 1 else 0), stroke=0, fill=1)
        if doc.page == 1:
            canvas.setFillColor(navy)
            canvas.rect(0, H - band, W, band, stroke=0, fill=1)
            canvas.setFillColor(teal)
            canvas.rect(0, H - band, W, 1.6 * mm, stroke=0, fill=1)
            canvas.setFillColor(colors.white)
            size = 27 if len(facts["full_name"]) < 24 else 22
            canvas.setFont("Helvetica-Bold", size)
            canvas.drawString(margin, H - 19 * mm, facts["full_name"])
            canvas.setFillColor(mint)
            canvas.setFont("Helvetica", 10.5)
            tag = " | ".join(p for p in [facts["course"], f"{_level(facts['level'])} student" if facts["level"] else "student"] if p)
            canvas.drawString(margin, H - 27.5 * mm, tag)
            canvas.setFillColor(teal)
            canvas.setFont("Helvetica-Bold", 9.5)
            canvas.drawString(margin, H - 34.5 * mm, f"SEEKING: {_placement(facts).upper()}")
            Frame(margin - 6, 10 * mm, side_w - margin - 6 + 6, H - band - 16 * mm, leftPadding=6, rightPadding=0, topPadding=0, bottomPadding=0).addFromList(side, canvas)
        canvas.restoreState()

    buffer = io.BytesIO()
    doc = BaseDocTemplate(buffer, pagesize=A4, title=f"{facts['full_name']} - CV", author=facts["full_name"])
    first = Frame(side_w + gap, 10 * mm, W - side_w - gap - margin, H - band - 16 * mm, id="m1")
    later = Frame(side_w + gap, 12 * mm, W - side_w - gap - margin, H - 24 * mm, id="m2")
    doc.addPageTemplates([PageTemplate(id="first", frames=[first], onPage=decorate, autoNextPageTemplate="later"), PageTemplate(id="later", frames=[later], onPage=decorate)])
    doc.build(main)
    return buffer.getvalue()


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
    data = cv_pdf(facts, cv_content(facts, user=profile.user))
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
