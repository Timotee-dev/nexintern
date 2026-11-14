"""
SIWES workspace: checklist, logbook, report outline and defence practice.

Nothing here writes about work the student did not record. The logbook stores the student's
own entries; the report outline and practice questions are built only from those entries.
No model is used, so nothing can be invented.
"""
import re

from rest_framework import serializers, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.applications.models import Offer
from apps.common.permissions import IsStudent

from .api import profile_of
from .models import LogbookEntry, StudentDocument


class LogbookEntrySerializer(serializers.ModelSerializer):
    week = serializers.IntegerField(min_value=1, max_value=60)

    class Meta:
        model = LogbookEntry
        fields = ["id", "week", "date", "activities", "skills_learned", "challenges", "created_at"]
        read_only_fields = ["id", "created_at"]


class LogbookViewSet(viewsets.ModelViewSet):
    permission_classes = [IsStudent]
    serializer_class = LogbookEntrySerializer
    pagination_class = None

    def get_queryset(self):
        return LogbookEntry.objects.filter(student__user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(student=profile_of(self.request))


def _skills(entries) -> list[str]:
    seen, ordered = set(), []
    for entry in entries:
        for skill in re.split(r"[,;\n]", entry.skills_learned):
            skill = " ".join(skill.split())
            if skill and skill.lower() not in seen:
                seen.add(skill.lower())
                ordered.append(skill)
    return ordered


def _placement(profile):
    offer = Offer.objects.filter(application__student=profile, status=Offer.Status.ACCEPTED).select_related("application__opportunity__company").first()
    return offer


class WorkspaceView(APIView):
    """Checklist plus the logbook organised by week."""

    permission_classes = [IsStudent]

    def get(self, request):
        profile = profile_of(request)
        has = lambda kind: profile.documents.filter(kind=kind, deleted_at__isnull=True).exists()  # noqa: E731
        offer = _placement(profile)
        entries = list(profile.logbook_entries.all())
        weeks = {}
        for entry in entries:
            weeks.setdefault(entry.week, []).append(LogbookEntrySerializer(entry).data)
        checklist = [
            {"item": "SIWES introduction letter from your institution", "done": has(StudentDocument.Kind.SIWES_LETTER),
             "how": "Collect it from your SIWES unit or department and upload it under Documents."},
            {"item": "Placement secured", "done": offer is not None,
             "how": "Accept an offer in Applications." if offer is None else f"{offer.application.opportunity.company.name}"},
            {"item": "Acceptance letter from the company", "done": has(StudentDocument.Kind.ACCEPTANCE_LETTER),
             "how": "Ask the company for a signed acceptance letter and upload it under Documents."},
            {"item": "Institution verified your placement", "done": bool(offer and offer.verified_by_university_at),
             "how": "Your institution does this after you upload the acceptance letter."},
            {"item": "Logbook started", "done": bool(entries), "how": "Add your first entry below."},
        ]
        return Response({
            "checklist": checklist,
            "logbook": {"entries": len(entries), "weeks_recorded": len(weeks),
                        "weeks": [{"week": week, "entries": items} for week, items in sorted(weeks.items())]},
            "guidance": [
                "Write your logbook daily while the work is fresh; record what you actually did, not what was planned.",
                "Have your industry-based supervisor sign each week. NEXINTERN cannot sign for anyone.",
                "Keep sketches, screenshots and results; they become figures in your technical report.",
                "Note every new tool, method or term. Your defence questions are drawn from these notes.",
            ],
        })


REPORT_CHAPTERS = [
    ("Preliminary pages", "Title page, certification, dedication, acknowledgement, abstract, table of contents."),
    ("Chapter 1: Introduction", "Background and objectives of SIWES; brief history of the scheme. Write this from your institution's SIWES handbook."),
    ("Chapter 2: The organisation", "History, structure, departments and services of the company where you trained. Ask the company for its profile."),
    ("Chapter 3: Work carried out", "What you did, section by section. Your logbook entries are grouped below as the raw material."),
    ("Chapter 4: Skills and experience gained", "What you can now do that you could not before, and challenges you met."),
    ("Chapter 5: Conclusion and recommendations", "What the training achieved for you; recommendations to the company, your institution and ITF."),
]


class ReportOutlineView(APIView):
    """A standard technical-report structure with the student's own logbook material placed where it belongs."""

    permission_classes = [IsStudent]

    def get(self, request):
        profile = profile_of(request)
        entries = list(profile.logbook_entries.all())
        offer = _placement(profile)
        work = [{"week": e.week, "date": e.date, "activities": e.activities} for e in entries]
        challenges = [{"week": e.week, "challenge": e.challenges} for e in entries if e.challenges.strip()]
        material = {
            "Chapter 2: The organisation": {"company": offer.application.opportunity.company.name if offer else None},
            "Chapter 3: Work carried out": {"from_your_logbook": work},
            "Chapter 4: Skills and experience gained": {"skills_you_recorded": _skills(entries), "challenges_you_recorded": challenges},
        }
        return Response({
            "note": "Sections marked 'your_material' contain only what you entered in your logbook. Empty means you have not recorded it yet.",
            "chapters": [{"title": title, "what_goes_here": guide, "your_material": material.get(title, {})} for title, guide in REPORT_CHAPTERS],
            "presentation_outline": ["Who you are and where you trained", "What the organisation does", "Your role and the work you did (2-3 slides, with pictures)",
                                     "Skills gained", "Challenges and how you handled them", "Conclusion and recommendations"],
        })


GENERAL_QUESTIONS = [
    "What is SIWES and what are its objectives?",
    "Describe the organisation where you did your industrial training.",
    "Which department or unit were you attached to, and what does it do?",
    "What was the most important thing you learned?",
    "What challenges did you face and how did you deal with them?",
    "How does what you did relate to your course of study?",
    "What would you recommend to improve the SIWES programme?",
]


class DefenceQuestionsView(APIView):
    """Practice questions: the usual general ones, plus ones about exactly what the student recorded."""

    permission_classes = [IsStudent]

    def get(self, request):
        entries = list(profile_of(request).logbook_entries.all())
        specific = [{"question": f"You recorded learning '{skill}'. Explain what it is and how you used it.", "based_on": "skills in your logbook"}
                    for skill in _skills(entries)[:15]]
        for entry in entries[:10]:
            first = entry.activities.strip().split(". ")[0][:160]
            if first:
                specific.append({"question": f"In week {entry.week} you wrote: \"{first}\". Walk the panel through how you did this.",
                                 "based_on": f"logbook entry of {entry.date}"})
        return Response({"general": GENERAL_QUESTIONS, "from_your_logbook": specific,
                         "note": None if specific else "Add logbook entries to get questions about your own work."})
