"""
Institution portal. A university administrator sees their own institution's students and
placement progress, and nothing of any other institution.

What is shown per student is deliberately narrow: identity, department, level and placement
state. Not their CV, messages, the list of companies they applied to, or anything unconfirmed.
The one file a university can open is an acceptance letter the student uploaded for them.
"""
import csv

from django.db.models import Q
from django.http import FileResponse, HttpResponse
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Role
from apps.applications.models import Application, Offer
from apps.applications.models import ApplicationStatus as S
from apps.audit.models import record as audit
from apps.common.api import Conflict
from apps.notifications.models import NotificationKind, notify
from apps.students.models import StudentDocument, StudentProfile

SENT = [S.SUBMITTED, S.UNDER_REVIEW, S.INTERVIEW_INVITED, S.ACCEPTED, S.REJECTED]


class IsUniversityAdmin(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.role == Role.UNIVERSITY_ADMIN)


def institution_of(request):
    profile = getattr(request.user, "university_admin_profile", None)
    if profile is None:
        raise PermissionDenied("Your account is not linked to an institution.")
    return profile.university


def students_of(university):
    return (StudentProfile.objects.filter(university=university, user__is_active=True)
            .select_related("user", "department").prefetch_related("applications__offer", "applications__opportunity__company", "documents"))


def placement_of(profile) -> dict:
    """One student's placement state, derived from their applications."""
    applications = list(profile.applications.all())
    accepted = next((a for a in applications if getattr(a, "offer", None) and a.offer.status == Offer.Status.ACCEPTED), None)
    offered = next((a for a in applications if getattr(a, "offer", None) and a.offer.status == Offer.Status.EXTENDED), None)
    letter = any(d.kind == StudentDocument.Kind.ACCEPTANCE_LETTER and d.deleted_at is None for d in profile.documents.all())
    if accepted:
        state, application = "PLACED", accepted
    elif offered:
        state, application = "OFFER_RECEIVED", offered
    elif any(a.status in SENT for a in applications):
        state, application = "APPLYING", None
    elif profile.onboarding_completed_at or applications:
        state, application = "SEARCHING", None
    else:
        state, application = "NOT_STARTED", None
    return {
        "state": state,
        "company": application.opportunity.company.name if application else None,
        "offer_id": str(application.offer.pk) if application else None,
        "start_date": application.offer.start_date if application else None,
        "verified_at": application.offer.verified_by_university_at if application else None,
        "applications_sent": sum(1 for a in applications if a.status in SENT),
        "acceptance_letter_uploaded": letter,
    }


def student_row(profile) -> dict:
    return {"id": str(profile.pk), "full_name": profile.user.full_name, "matric_number": profile.matric_number,
            "department": profile.department.name if profile.department_id else "", "course": profile.course_of_study,
            "level": profile.academic_level, "placement": placement_of(profile)}


def filtered(request, university):
    params, qs = request.query_params, students_of(university)
    if params.get("department"):
        qs = qs.filter(department_id=params["department"])
    if params.get("level"):
        qs = qs.filter(academic_level=params["level"])
    if params.get("search"):
        qs = qs.filter(Q(user__full_name__icontains=params["search"]) | Q(matric_number__icontains=params["search"]))
    rows = [student_row(p) for p in qs.order_by("user__full_name")[:2000]]
    if params.get("state"):
        rows = [r for r in rows if r["placement"]["state"] == params["state"].upper()]
    if params.get("placed", "").lower() in ("false", "0", "no"):
        rows = [r for r in rows if r["placement"]["state"] != "PLACED"]
    return rows


class PortalBase(APIView):
    permission_classes = [IsUniversityAdmin]


class OverviewView(PortalBase):
    def get(self, request):
        university = institution_of(request)
        rows = [student_row(p) for p in students_of(university)]
        states = ["PLACED", "OFFER_RECEIVED", "APPLYING", "SEARCHING", "NOT_STARTED"]
        count = lambda items: {s: sum(1 for r in items if r["placement"]["state"] == s) for s in states}  # noqa: E731
        departments = {}
        for row in rows:
            departments.setdefault(row["department"] or "Not set", []).append(row)
        return Response({
            "institution": {"id": str(university.pk), "name": university.name},
            "students": len(rows), "by_state": count(rows),
            "placed_unverified": sum(1 for r in rows if r["placement"]["state"] == "PLACED" and not r["placement"]["verified_at"]),
            "by_department": [{"department": name, "students": len(items), **count(items)} for name, items in sorted(departments.items())],
            "departments": [{"id": str(d.pk), "name": d.name} for d in university.departments.order_by("name")],
        })


class StudentsView(PortalBase):
    """Filters: ?search=, ?department=<id>, ?level=, ?state=PLACED|OFFER_RECEIVED|APPLYING|SEARCHING|NOT_STARTED, ?placed=false."""

    def get(self, request):
        rows = filtered(request, institution_of(request))
        return Response({"count": len(rows), "results": rows})


class ExportView(PortalBase):
    def get(self, request):
        university = institution_of(request)
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="placements-{timezone.localdate()}.csv"'
        writer = csv.writer(response)
        writer.writerow(["Full name", "Matric number", "Department", "Course", "Level", "Placement state", "Company", "Start date",
                         "Verified by institution", "Applications sent", "Acceptance letter uploaded"])
        for row in filtered(request, university):
            p = row["placement"]
            cells = [row["full_name"], row["matric_number"], row["department"], row["course"], row["level"], p["state"], p["company"] or "",
                     p["start_date"] or "", "yes" if p["verified_at"] else "no", p["applications_sent"], "yes" if p["acceptance_letter_uploaded"] else "no"]
            writer.writerow([f"'{c}" if isinstance(c, str) and c[:1] in "=+-@" else c for c in cells])  # no spreadsheet formulas
        audit("university.export", actor=request.user, target=university, request=request)
        return response


def _offer(request, offer_id) -> Offer:
    offer = Offer.objects.select_related("application__student__user", "application__opportunity__company").filter(
        pk=offer_id, application__student__university=institution_of(request), status=Offer.Status.ACCEPTED).first()
    if offer is None:
        raise NotFound()
    return offer


class VerifyPlacementView(PortalBase):
    def post(self, request, offer_id):
        offer = _offer(request, offer_id)
        student = offer.application.student
        if not student.documents.filter(kind=StudentDocument.Kind.ACCEPTANCE_LETTER, deleted_at__isnull=True).exists():
            raise Conflict("The student has not uploaded an acceptance letter yet.")
        if not offer.verified_by_university_at:
            offer.verified_by_university_at = timezone.now()
            offer.save(update_fields=["verified_by_university_at", "updated_at"])
            notify(student.user, NotificationKind.ACTION_NEEDED, "Your institution verified your placement",
                   f"{offer.application.opportunity.company.name}", data={"application_id": str(offer.application_id)})
            audit("university.placement.verify", actor=request.user, target=offer, request=request)
        return Response({"verified_at": offer.verified_by_university_at})


class AcceptanceLetterView(PortalBase):
    def get(self, request, student_id):
        document = StudentDocument.objects.filter(
            student_id=student_id, student__university=institution_of(request),
            kind=StudentDocument.Kind.ACCEPTANCE_LETTER, deleted_at__isnull=True).order_by("-created_at").first()
        if document is None:
            raise NotFound()
        audit("university.acceptance_letter.view", actor=request.user, target=document, request=request)
        response = FileResponse(document.file.open("rb"), content_type=document.content_type, as_attachment=True, filename=document.original_name)
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response
