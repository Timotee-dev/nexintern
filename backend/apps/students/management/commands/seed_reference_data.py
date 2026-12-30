import re
from pathlib import Path

from django.core.management.base import BaseCommand

from apps.students.services import get_or_create_skill
from apps.universities.models import University

U, P = University.Kind.UNIVERSITY, University.Kind.POLYTECHNIC

DATA = Path(__file__).resolve().parents[3] / "universities" / "data" / "nigerian_universities.txt"
STATES = ["Abia", "Adamawa", "Akwa Ibom", "Anambra", "Bauchi", "Bayelsa", "Benue", "Borno", "Cross River", "Delta", "Ebonyi", "Edo", "Ekiti", "Enugu",
          "Gombe", "Imo", "Jigawa", "Kaduna", "Kano", "Katsina", "Kebbi", "Kogi", "Kwara", "Lagos", "Nasarawa", "Niger", "Ogun", "Ondo", "Osun", "Oyo",
          "Plateau", "Rivers", "Sokoto", "Taraba", "Yobe", "Zamfara"]

# Polytechnics: a starter list only. Students can add a missing institution themselves.
POLYTECHNICS = [
    ("Yaba College of Technology", "YABATECH", "Lagos"), ("The Polytechnic, Ibadan", "", "Oyo"), ("Federal Polytechnic, Ado-Ekiti", "", "Ekiti"),
    ("Federal Polytechnic, Ilaro", "", "Ogun"), ("Federal Polytechnic, Nekede", "", "Imo"), ("Rufus Giwa Polytechnic", "RUGIPO", "Ondo"),
    ("Auchi Polytechnic", "", "Edo"), ("Kaduna Polytechnic", "KADPOLY", "Kaduna"),
]


def state_in(name: str) -> str:
    """The state a university's own name states: 'X State' if present, else the last state (or Abuja/FCT) it names."""
    explicit = re.search(r"\b(" + "|".join(STATES) + r")\s+State\b", name)
    if explicit:
        return explicit.group(1)
    if re.search(r"\b(Abuja|FCT)\b", name):
        return "FCT"
    found = [(m.start(), st) for st in STATES for m in re.finditer(rf"\b{st}\b", name)]
    return max(found)[1] if found else ""


def universities():
    for line in DATA.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, state, short = ([part.strip() for part in line.split("|")] + ["", ""])[:3]
        yield name, short, state or state_in(name)


SKILLS = [
    "Python", "Django", "Flask", "FastAPI", "JavaScript", "TypeScript", "React", "Vue", "Angular", "Node.js",
    "Express", "Next.js", "HTML", "CSS", "Tailwind CSS", "Bootstrap", "PHP", "Laravel", "Java", "Spring Boot",
    "Kotlin", "Swift", "Flutter", "Dart", "React Native", "C++", "C#", ".NET", "Golang", "Rust", "Ruby",
    "SQL", "PostgreSQL", "MySQL", "MongoDB", "Redis", "SQLite", "Git", "GitHub", "Docker", "Kubernetes", "Linux",
    "AWS", "Azure", "Google Cloud", "CI/CD", "REST APIs", "GraphQL", "Machine Learning", "Deep Learning",
    "Data Analysis", "Data Science", "TensorFlow", "PyTorch", "Pandas", "NumPy", "Power BI", "Tableau",
    "Microsoft Excel", "Statistics", "SPSS", "MATLAB", "AutoCAD", "SolidWorks", "Revit", "Arduino",
    "PLC Programming", "Embedded Systems", "Networking", "Cybersecurity", "Network Security", "Cryptography", "Ethical Hacking", "Penetration Testing", "Information Security",
    "Digital Forensics", "Incident Response", "Risk Assessment", "Security Operations", "Wireshark", "Kali Linux", "Cloud Security", "Figma", "UI/UX Design",
    "Graphic Design", "Adobe Photoshop", "Canva", "Technical Writing", "Content Writing", "Digital Marketing",
    "SEO", "Project Management", "Agile", "Scrum", "Accounting", "Bookkeeping", "QuickBooks",
    "Financial Analysis", "Auditing", "Customer Service", "Public Speaking", "Research",
    "Organic Chemistry", "Medicinal Chemistry", "Pharmaceutical Chemistry", "Analytical Chemistry", "Biochemistry", "Pharmacology", "Spectroscopy", "Chromatography",
    "Titration", "Drug Design", "Good Laboratory Practice", "Laboratory Safety", "ChemDraw", "Microsoft Word", "Microsoft PowerPoint",
    "Laboratory Techniques", "Microbiology", "Quality Control", "Health and Safety", "Surveying", "GIS",
    "Electrical Installation", "Computer Hardware", "Technical Support", "Video Editing", "Photography",
    "Microsoft Word", "Microsoft PowerPoint",
]


class Command(BaseCommand):
    help = "Load Nigerian universities, a starter list of polytechnics and a skill vocabulary. Safe to run repeatedly."

    def handle(self, *args, **options):
        added = total = 0
        rows = [(n, sh, U, st) for n, sh, st in universities()] + [(n, sh, P, st) for n, sh, st in POLYTECHNICS]
        for name, short, kind, state in rows:
            total += 1
            school, created = University.objects.get_or_create(
                name=name, defaults={"short_name": short, "kind": kind, "state": state, "is_verified": True}
            )
            added += created
            if not created and ((short and not school.short_name) or (state and not school.state) or not school.is_verified):
                school.short_name, school.state, school.is_verified = school.short_name or short, school.state or state, True
                school.save(update_fields=["short_name", "state", "is_verified", "updated_at"])
        for name in SKILLS:
            get_or_create_skill(name)
        self.stdout.write(self.style.SUCCESS(f"{added} institutions added ({total} in list); {len(SKILLS)} skills in vocabulary."))
