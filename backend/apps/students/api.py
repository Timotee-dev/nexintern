from django.db import transaction
from django.http import FileResponse
from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.generics import RetrieveUpdateAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agents import engine
from apps.audit.models import record as audit
from apps.common.api import Conflict
from apps.common.permissions import IsStudent

from . import services
from .models import StudentDocument, StudentExperience, StudentPreference, StudentProfile, StudentSkill
from .workflows import CV_EXTRACTION


def profile_of(request) -> StudentProfile:
    profile, _ = StudentProfile.objects.get_or_create(user=request.user)
    StudentPreference.objects.get_or_create(student=profile)
    return profile


# --- profile ------------------------------------------------------------------
class PreferenceSerializer(serializers.ModelSerializer):
    preferred_states = serializers.ListField(child=serializers.CharField(max_length=64), max_length=10, required=False)
    preferred_industries = serializers.ListField(child=serializers.CharField(max_length=100), max_length=10, required=False)
    duration_months = serializers.IntegerField(min_value=1, max_value=24, required=False, allow_null=True)

    class Meta:
        model = StudentPreference
        fields = ["placement_type", "duration_months", "expected_start_date", "preferred_states", "preferred_industries", "remote_ok", "attach_cv"]


class ProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    university_name = serializers.CharField(source="university.name", read_only=True, default=None)
    department_name = serializers.CharField(source="department.name", read_only=True, default=None)
    preference = PreferenceSerializer(required=False)
    missing = serializers.SerializerMethodField()

    class Meta:
        model = StudentProfile
        fields = [
            "id", "full_name", "email", "university", "university_name", "department", "department_name",
            "course_of_study", "academic_level", "matric_number", "state_of_residence", "bio", "interests",
            "preference", "missing", "onboarding_completed_at",
        ]
        read_only_fields = ["id", "onboarding_completed_at"]

    def get_missing(self, profile):
        return services.missing_for_placement(profile)

    def validate(self, attrs):
        university = attrs.get("university", getattr(self.instance, "university", None))
        department = attrs.get("department", getattr(self.instance, "department", None))
        if "university" in attrs and "department" not in attrs and department and department.university_id != getattr(university, "pk", None):
            attrs["department"] = None  # changed school: the old department no longer applies
        elif department and (university is None or department.university_id != university.pk):
            raise serializers.ValidationError({"department": "This department does not belong to the selected institution."})
        return attrs

    @transaction.atomic
    def update(self, profile, data):
        preference = data.pop("preference", None)
        profile = super().update(profile, data)
        if preference is not None:
            for field, value in preference.items():
                setattr(profile.preference, field, value)
            profile.preference.save()
        return profile


class StudentMeView(RetrieveUpdateAPIView):
    permission_classes = [IsStudent]
    serializer_class = ProfileSerializer

    def get_object(self):
        return profile_of(self.request)


class CompleteOnboardingView(APIView):
    permission_classes = [IsStudent]

    def post(self, request):
        profile = profile_of(request)
        missing = services.missing_for_placement(profile)
        if missing:
            raise serializers.ValidationError({"missing": missing})
        if not profile.onboarding_completed_at:
            profile.onboarding_completed_at = timezone.now()
            profile.save(update_fields=["onboarding_completed_at", "updated_at"])
        return Response(ProfileSerializer(profile).data)


# --- skills -------------------------------------------------------------------
class StudentSkillSerializer(serializers.ModelSerializer):
    name = serializers.CharField(max_length=100)
    level = serializers.ChoiceField(choices=["", "beginner", "intermediate", "advanced"], required=False, default="")

    class Meta:
        model = StudentSkill
        fields = ["id", "name", "level", "source", "confirmed"]
        read_only_fields = ["id", "source", "confirmed"]

    def to_representation(self, row):
        return {"id": str(row.pk), "name": row.skill.name, "level": row.level, "source": row.source, "confirmed": row.confirmed}


class SkillViewSet(mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """
    The student's skills. Skills found in an uploaded CV arrive with confirmed=false and are
    ignored by matching and document generation until the student confirms them.
    """

    permission_classes = [IsStudent]
    serializer_class = StudentSkillSerializer
    pagination_class = None

    def get_queryset(self):
        return StudentSkill.objects.filter(student__user=self.request.user).select_related("skill").order_by("skill__name")

    def create(self, request):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        row, _ = StudentSkill.objects.update_or_create(
            student=profile_of(request), skill=services.get_or_create_skill(data.validated_data["name"]),
            defaults={"level": data.validated_data["level"], "confirmed": True},
        )
        return Response(self.get_serializer(row).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        row = self.get_object()
        row.confirmed = True
        row.save(update_fields=["confirmed", "updated_at"])
        return Response(self.get_serializer(row).data)


# --- experience ---------------------------------------------------------------
class ExperienceSerializer(serializers.ModelSerializer):
    class Meta:
        model = StudentExperience
        fields = ["id", "kind", "title", "organization", "description", "url", "start_date", "end_date", "confirmed"]
        read_only_fields = ["id", "confirmed"]

    def validate(self, attrs):
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "End date is before start date."})
        return attrs


class ExperienceViewSet(viewsets.ModelViewSet):
    permission_classes = [IsStudent]
    serializer_class = ExperienceSerializer
    pagination_class = None

    def get_queryset(self):
        return StudentExperience.objects.filter(student__user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(student=profile_of(self.request))


# --- documents ----------------------------------------------------------------
class DocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = StudentDocument
        fields = ["id", "kind", "original_name", "content_type", "size_bytes", "extraction_status", "created_at"]


class DocumentUploadSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=StudentDocument.Kind.choices)
    file = serializers.FileField()


class DocumentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """Private documents. Files are never public: the only way to the bytes is the owner's download."""

    permission_classes = [IsStudent]
    serializer_class = DocumentSerializer
    parser_classes = [MultiPartParser, FormParser]

    def get_queryset(self):
        return StudentDocument.objects.filter(student__user=self.request.user, deleted_at__isnull=True)

    def get_throttles(self):
        self.throttle_scope = "upload" if self.action == "create" else None
        return super().get_throttles()

    def create(self, request):
        data = DocumentUploadSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        kind, upload = data.validated_data["kind"], data.validated_data["file"]
        try:
            meta = services.validate_upload(upload, kind)
        except services.UploadRejected as exc:
            raise serializers.ValidationError({"file": str(exc)}) from None

        profile = profile_of(request)
        existing = self.get_queryset().filter(kind=kind, sha256=meta["sha256"]).first()
        if existing:  # same file again: nothing new to store or process
            return Response({**DocumentSerializer(existing).data, "extraction_task": None}, status=status.HTTP_200_OK)

        is_cv = kind == StudentDocument.Kind.CV
        document = StudentDocument.objects.create(
            student=profile, kind=kind, file=upload,
            extraction_status=StudentDocument.Extraction.PENDING if is_cv else StudentDocument.Extraction.NOT_REQUESTED, **meta,
        )
        task = engine.create_task(request.user, CV_EXTRACTION, {"document_id": str(document.pk)}) if is_cv else None
        audit("document.upload", actor=request.user, target=document, request=request, kind=kind, sha256=meta["sha256"])
        return Response(
            {**DocumentSerializer(document).data, "extraction_task": str(task.pk) if task else None},
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        document = self.get_object()
        audit("document.download", actor=request.user, target=document, request=request)
        response = FileResponse(document.file.open("rb"), content_type=document.content_type, as_attachment=True, filename=document.original_name)
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response

    @action(detail=True, methods=["get"], url_path="text")
    def extracted_text(self, request, pk=None):
        document = self.get_object()
        if document.extraction_status != StudentDocument.Extraction.DONE:
            raise Conflict(f"Text is not available (extraction status: {document.extraction_status}).")
        return Response({"text": document.extracted_text})

    def perform_destroy(self, document):
        document.file.delete(save=False)  # the bytes really go; the row stays as a tombstone
        document.deleted_at, document.extracted_text = timezone.now(), ""
        document.save(update_fields=["deleted_at", "extracted_text", "file", "updated_at"])
        audit("document.delete", actor=self.request.user, target=document, request=self.request)
