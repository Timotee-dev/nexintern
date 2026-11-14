from rest_framework import mixins, serializers, status, viewsets
from rest_framework.pagination import PageNumberPagination
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.audit.models import record as audit

from .models import Department, University


class UniversitySerializer(serializers.ModelSerializer):
    class Meta:
        model = University
        fields = ["id", "name", "short_name", "kind", "state", "is_verified"]
        read_only_fields = ["id", "is_verified"]
        extra_kwargs = {"name": {"validators": []}}  # duplicates are resolved, not rejected


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = ["id", "name", "faculty"]
        read_only_fields = ["id"]


class InstitutionPages(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"  # the full list is small; admin forms ask for it in one go
    max_page_size = 500


class UniversityViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """
    Institution lookup for onboarding. A student whose school is missing can add it; it is
    stored unverified until a platform admin confirms it.
    """

    serializer_class = UniversitySerializer
    pagination_class = InstitutionPages

    def get_queryset(self):
        qs = University.objects.order_by("name")
        search = self.request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(name__icontains=search) | qs.filter(short_name__icontains=search)
        if self.request.query_params.get("kind"):
            qs = qs.filter(kind=self.request.query_params["kind"].upper())
        return qs

    def get_throttles(self):
        self.throttle_scope = "suggest" if self.request.method == "POST" else None
        return super().get_throttles()

    def create(self, request):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        name = " ".join(data.validated_data.pop("name").split())
        university = University.objects.filter(name__iexact=name).first()
        created = university is None
        if created:
            university = University.objects.create(name=name, is_verified=False, **data.validated_data)
            audit("university.suggested", actor=request.user, target=university, request=request)
        return Response(self.get_serializer(university).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @action(detail=True, methods=["get", "post"], pagination_class=None)
    def departments(self, request, pk=None):
        university = self.get_object()
        if request.method == "GET":
            return Response(DepartmentSerializer(university.departments.order_by("name"), many=True).data)
        data = DepartmentSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        name = " ".join(data.validated_data["name"].split())
        department = university.departments.filter(name__iexact=name).first()
        created = department is None
        if created:
            department = Department.objects.create(university=university, name=name, faculty=data.validated_data.get("faculty", ""))
        return Response(DepartmentSerializer(department).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
