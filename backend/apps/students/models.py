from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class PlacementType(models.TextChoices):
    SIWES = "SIWES", "SIWES / industrial training"
    INTERNSHIP = "INTERNSHIP", "General internship"
    GRADUATE = "GRADUATE", "Graduate internship"
    JOB = "JOB", "Remote job"


class StudentProfile(BaseModel):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="student_profile")
    university = models.ForeignKey("universities.University", null=True, blank=True, on_delete=models.SET_NULL, related_name="students")
    department = models.ForeignKey("universities.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="students")
    course_of_study = models.CharField(max_length=200, blank=True)
    academic_level = models.CharField(max_length=32, blank=True)  # "300", "ND2", "HND1", "Graduate"
    matric_number = models.CharField(max_length=64, blank=True)
    state_of_residence = models.CharField(max_length=64, blank=True)
    bio = models.TextField(blank=True)
    interests = models.TextField(blank=True)
    onboarding_completed_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "student_profiles"

    def __str__(self):
        return f"StudentProfile<{self.user.email}>"


class Skill(BaseModel):
    """Shared skill vocabulary (students and opportunities both point here)."""

    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=110, unique=True)

    class Meta(BaseModel.Meta):
        db_table = "skills"
        ordering = ["name"]

    def __str__(self):
        return self.name


class StudentSkill(BaseModel):
    class Source(models.TextChoices):
        SELF_REPORTED = "SELF_REPORTED"
        CV_EXTRACTED = "CV_EXTRACTED"  # stays unconfirmed until the student reviews it

    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="skills")
    skill = models.ForeignKey(Skill, on_delete=models.CASCADE, related_name="student_skills")
    level = models.CharField(max_length=16, blank=True)  # beginner / intermediate / advanced
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.SELF_REPORTED)
    confirmed = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        db_table = "student_skills"
        constraints = [models.UniqueConstraint(fields=["student", "skill"], name="uniq_student_skill")]


class StudentExperience(BaseModel):
    """Projects, certifications and work experience. Only ever student-provided or student-confirmed."""

    class Kind(models.TextChoices):
        PROJECT = "PROJECT"
        CERTIFICATION = "CERTIFICATION"
        EXPERIENCE = "EXPERIENCE"
        COURSEWORK = "COURSEWORK", "Course or topic studied"

    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="experiences")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    title = models.CharField(max_length=200)
    organization = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    url = models.URLField(blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    confirmed = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        db_table = "student_experiences"


class StudentDocument(BaseModel):
    class Kind(models.TextChoices):
        CV = "CV"
        STUDENT_ID = "STUDENT_ID"
        SIWES_LETTER = "SIWES_LETTER", "SIWES introduction letter"
        TRANSCRIPT = "TRANSCRIPT"
        ACCEPTANCE_LETTER = "ACCEPTANCE_LETTER"
        OTHER = "OTHER"

    class Extraction(models.TextChoices):
        NOT_REQUESTED = "NOT_REQUESTED"
        PENDING = "PENDING"
        DONE = "DONE"
        FAILED = "FAILED"

    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="documents")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    file = models.FileField(upload_to="student-documents/%Y/%m/")
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    size_bytes = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64, db_index=True)
    extraction_status = models.CharField(max_length=16, choices=Extraction.choices, default=Extraction.NOT_REQUESTED)
    extracted_text = models.TextField(blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "student_documents"
        indexes = [models.Index(fields=["student", "kind"])]


class StudentPreference(BaseModel):
    student = models.OneToOneField(StudentProfile, on_delete=models.CASCADE, related_name="preference")
    placement_type = models.CharField(max_length=12, choices=PlacementType.choices, default=PlacementType.SIWES)
    duration_months = models.PositiveSmallIntegerField(null=True, blank=True)
    expected_start_date = models.DateField(null=True, blank=True)
    # Short ordered lists of plain strings; never joined against, so a JSON list is the honest shape.
    preferred_states = models.JSONField(default=list, blank=True)
    preferred_industries = models.JSONField(default=list, blank=True)
    remote_ok = models.BooleanField(default=False)
    # Whether applications carry a CV. Off means none is attached, whether uploaded or built; the student decides.
    attach_cv = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        db_table = "student_preferences"


class LogbookEntry(BaseModel):
    """One day (or week) of the student's own account of their industrial training. Never generated."""

    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="logbook_entries")
    week = models.PositiveSmallIntegerField()
    date = models.DateField()
    activities = models.TextField()
    skills_learned = models.CharField(max_length=500, blank=True)
    challenges = models.TextField(blank=True)

    class Meta(BaseModel.Meta):
        db_table = "logbook_entries"
        ordering = ["week", "date", "created_at"]
        indexes = [models.Index(fields=["student", "week"])]
