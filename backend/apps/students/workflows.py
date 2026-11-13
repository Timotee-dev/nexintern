from apps.agents.engine import PermanentError, Step, Workflow, register

from . import services
from .models import StudentDocument

CV_EXTRACTION = "documents.extract_cv"


def _document(ctx) -> StudentDocument:
    document = StudentDocument.objects.filter(
        pk=ctx.input.get("document_id"), student__user=ctx.task.user, deleted_at__isnull=True
    ).first()
    if document is None:
        raise PermanentError("The document no longer exists.")
    return document


def _extract_text(ctx):
    document = _document(ctx)
    try:
        text = services.extract_text(document)
    except services.UnreadableDocument as exc:
        document.extraction_status = StudentDocument.Extraction.FAILED
        document.save(update_fields=["extraction_status", "updated_at"])
        raise PermanentError(str(exc)) from exc
    document.extracted_text = text
    document.extraction_status = StudentDocument.Extraction.DONE
    document.save(update_fields=["extracted_text", "extraction_status", "updated_at"])
    return {"characters": len(text)}


def _suggest_skills(ctx):
    document = _document(ctx)
    suggested = services.suggest_skills_from_text(document.student, document.extracted_text)
    return {"characters": ctx.outputs["extract_text"]["characters"], "suggested_skills": suggested, "needs_review": bool(suggested)}


# Started by the platform when a CV is uploaded; never directly by a client.
register(Workflow(
    name=CV_EXTRACTION,
    description="Read the text of an uploaded CV and suggest skills for the student to confirm.",
    steps=(Step("extract_text", _extract_text), Step("suggest_skills", _suggest_skills)),
))
