import hashlib
import io
import re
import uuid

from django.conf import settings
from django.utils.text import slugify

from .models import Skill, StudentDocument, StudentSkill

# --- skills -------------------------------------------------------------------
_SYMBOLS = {"+": " plus ", "#": " sharp ", ".": " dot ", "/": " "}


def skill_slug(name: str) -> str:
    """'C++' -> 'c-plus-plus', 'C#' -> 'c-sharp', 'Node.js' -> 'node-dot-js' (so they never collide with 'C')."""
    text = name.strip().lower()
    for symbol, word in _SYMBOLS.items():
        text = text.replace(symbol, word)
    return slugify(text)


def get_or_create_skill(name: str) -> Skill:
    name = " ".join(name.split())
    skill, _ = Skill.objects.get_or_create(slug=skill_slug(name), defaults={"name": name})
    return skill


def skills_mentioned(text: str, vocabulary=None) -> list[Skill]:
    """
    Skills from the shared vocabulary that literally appear in the text. Plain matching, no
    model: it can only find names already in the vocabulary and never invents a skill.
    Names of three characters or fewer (SQL, AWS, Git) must match case exactly.
    """
    found = []
    for skill in vocabulary if vocabulary is not None else Skill.objects.all():
        if len(skill.name) < 2:
            continue  # "C", "R": too ambiguous to detect from free text
        flags = 0 if len(skill.name) <= 3 else re.IGNORECASE
        if re.search(rf"(?<![\w+#]){re.escape(skill.name)}(?![\w+#])", text, flags):
            found.append(skill)
    return found


# --- onboarding ---------------------------------------------------------------
def missing_for_placement(profile) -> list[str]:
    """What the placement agent still needs before it can work for this student. A CV is not needed: NEXINTERN builds one from the profile."""
    preference = getattr(profile, "preference", None)
    checks = {
        "university": profile.university_id,
        "course_of_study": profile.course_of_study,
        "academic_level": profile.academic_level,
        "state_of_residence": profile.state_of_residence,
        "preference.duration_months": preference and preference.duration_months,
        "preference.expected_start_date": preference and preference.expected_start_date,
        "preference.preferred_states": preference and preference.preferred_states,
        "skills": profile.skills.filter(confirmed=True).exists(),
    }
    if preference and preference.placement_type == "JOB":  # a remote job needs no placement dates, state or university
        checks = {k: v for k, v in checks.items() if k in ("course_of_study", "skills")}
    return [name for name, present in checks.items() if not present]


# --- uploads ------------------------------------------------------------------
class UploadRejected(Exception):
    pass


# extension -> (content type, leading bytes the file must start with)
ALLOWED_UPLOADS = {
    "pdf": ("application/pdf", b"%PDF-"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"PK\x03\x04"),
    "png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    "jpg": ("image/jpeg", b"\xff\xd8\xff"),
    "jpeg": ("image/jpeg", b"\xff\xd8\xff"),
}
CV_FORMATS = {"pdf", "docx"}


def validate_upload(upload, kind) -> dict:
    """Checks size, extension and that the bytes really are that type. Returns storage metadata."""
    extension = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
    if extension not in ALLOWED_UPLOADS:
        raise UploadRejected("Unsupported file type. Upload a PDF, DOCX, PNG or JPG.")
    if kind == StudentDocument.Kind.CV and extension not in CV_FORMATS:
        raise UploadRejected("A CV must be a PDF or DOCX file.")
    if upload.size == 0:
        raise UploadRejected("The file is empty.")
    if upload.size > settings.UPLOAD_MAX_BYTES:
        raise UploadRejected(f"The file is larger than {settings.UPLOAD_MAX_BYTES // (1024 * 1024)} MB.")
    content_type, signature = ALLOWED_UPLOADS[extension]
    digest = hashlib.sha256()
    head = b""
    for chunk in upload.chunks():
        head = head or chunk[:16]
        digest.update(chunk)
    upload.seek(0)
    if not head.startswith(signature):
        raise UploadRejected("The file's contents do not match its extension.")
    original = re.sub(r"[^\w.\- ]", "_", upload.name.replace("\\", "/").rsplit("/", 1)[-1])[:255]
    upload.name = f"{uuid.uuid4().hex}.{extension}"  # never store under a user-supplied name
    return {"original_name": original, "content_type": content_type, "size_bytes": upload.size, "sha256": digest.hexdigest()}


# --- text extraction ----------------------------------------------------------
class UnreadableDocument(Exception):
    pass


MAX_TEXT = 100_000


def extract_text(document: StudentDocument) -> str:
    extension = document.file.name.rsplit(".", 1)[-1].lower()
    with document.file.open("rb") as handle:
        data = handle.read()
    try:
        if extension == "pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise UnreadableDocument("The PDF is password-protected.")
            text = "\n".join((page.extract_text() or "") for page in reader.pages[:30])
        elif extension == "docx":
            import docx

            parsed = docx.Document(io.BytesIO(data))
            parts = [p.text for p in parsed.paragraphs]
            parts += [cell.text for table in parsed.tables for row in table.rows for cell in row.cells]
            text = "\n".join(parts)
        else:
            raise UnreadableDocument("Text can only be read from PDF and DOCX files.")
    except UnreadableDocument:
        raise
    except Exception as exc:
        raise UnreadableDocument(f"The file could not be parsed ({type(exc).__name__}).") from exc
    text = text.replace("\x00", "").strip()[:MAX_TEXT]
    if len(text) < 40:
        raise UnreadableDocument("No readable text found. If this is a scanned image, upload a text-based PDF or DOCX.")
    return text


def suggest_skills_from_text(profile, text: str) -> list[str]:
    """Adds vocabulary skills found in the text as UNCONFIRMED suggestions. Existing rows are untouched."""
    added = []
    for skill in skills_mentioned(text):
        _, created = StudentSkill.objects.get_or_create(
            student=profile, skill=skill,
            defaults={"source": StudentSkill.Source.CV_EXTRACTED, "confirmed": False},
        )
        if created:
            added.append(skill.name)
    return added
