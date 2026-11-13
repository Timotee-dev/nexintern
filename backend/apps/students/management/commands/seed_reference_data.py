from django.core.management.base import BaseCommand

from apps.students.services import get_or_create_skill
from apps.universities.models import University

U, P = University.Kind.UNIVERSITY, University.Kind.POLYTECHNIC

# A starter list, not a complete register. Students can add a missing institution themselves.
INSTITUTIONS = [
    ("University of Lagos", "UNILAG", U, "Lagos"), ("University of Ibadan", "UI", U, "Oyo"),
    ("Obafemi Awolowo University", "OAU", U, "Osun"), ("University of Nigeria, Nsukka", "UNN", U, "Enugu"),
    ("Ahmadu Bello University", "ABU", U, "Kaduna"), ("University of Benin", "UNIBEN", U, "Edo"),
    ("University of Ilorin", "UNILORIN", U, "Kwara"), ("University of Port Harcourt", "UNIPORT", U, "Rivers"),
    ("University of Abuja", "UNIABUJA", U, "FCT"), ("University of Calabar", "UNICAL", U, "Cross River"),
    ("University of Uyo", "UNIUYO", U, "Akwa Ibom"), ("University of Jos", "UNIJOS", U, "Plateau"),
    ("University of Maiduguri", "UNIMAID", U, "Borno"), ("Bayero University Kano", "BUK", U, "Kano"),
    ("Nnamdi Azikiwe University", "UNIZIK", U, "Anambra"), ("Usmanu Danfodiyo University", "UDUS", U, "Sokoto"),
    ("Federal University of Technology, Akure", "FUTA", U, "Ondo"), ("Federal University of Technology, Minna", "FUTMINNA", U, "Niger"),
    ("Federal University of Technology, Owerri", "FUTO", U, "Imo"), ("Federal University of Agriculture, Abeokuta", "FUNAAB", U, "Ogun"),
    ("Federal University Oye-Ekiti", "FUOYE", U, "Ekiti"), ("University of Medical Sciences, Ondo", "UNIMED", U, "Ondo"),
    ("Adekunle Ajasin University", "AAUA", U, "Ondo"), ("Olusegun Agagu University of Science and Technology", "OAUSTECH", U, "Ondo"),
    ("Lagos State University", "LASU", U, "Lagos"), ("Lagos State University of Science and Technology", "LASUSTECH", U, "Lagos"),
    ("Ekiti State University", "EKSU", U, "Ekiti"), ("Olabisi Onabanjo University", "OOU", U, "Ogun"),
    ("Ladoke Akintola University of Technology", "LAUTECH", U, "Oyo"), ("Rivers State University", "RSU", U, "Rivers"),
    ("Delta State University", "DELSU", U, "Delta"), ("Covenant University", "CU", U, "Ogun"),
    ("Babcock University", "BU", U, "Ogun"), ("Landmark University", "LMU", U, "Kwara"),
    ("Afe Babalola University", "ABUAD", U, "Ekiti"), ("Elizade University", "", U, "Ondo"),
    ("Achievers University", "", U, "Ondo"),
    ("Yaba College of Technology", "YABATECH", P, "Lagos"), ("The Polytechnic, Ibadan", "", P, "Oyo"),
    ("Federal Polytechnic, Ado-Ekiti", "", P, "Ekiti"), ("Federal Polytechnic, Ilaro", "", P, "Ogun"),
    ("Federal Polytechnic, Nekede", "", P, "Imo"), ("Rufus Giwa Polytechnic", "RUGIPO", P, "Ondo"),
    ("Auchi Polytechnic", "", P, "Edo"), ("Kaduna Polytechnic", "KADPOLY", P, "Kaduna"),
]

SKILLS = [
    "Python", "Django", "Flask", "FastAPI", "JavaScript", "TypeScript", "React", "Vue", "Angular", "Node.js",
    "Express", "Next.js", "HTML", "CSS", "Tailwind CSS", "Bootstrap", "PHP", "Laravel", "Java", "Spring Boot",
    "Kotlin", "Swift", "Flutter", "Dart", "React Native", "C++", "C#", ".NET", "Golang", "Rust", "Ruby",
    "SQL", "PostgreSQL", "MySQL", "MongoDB", "Redis", "SQLite", "Git", "GitHub", "Docker", "Kubernetes", "Linux",
    "AWS", "Azure", "Google Cloud", "CI/CD", "REST APIs", "GraphQL", "Machine Learning", "Deep Learning",
    "Data Analysis", "Data Science", "TensorFlow", "PyTorch", "Pandas", "NumPy", "Power BI", "Tableau",
    "Microsoft Excel", "Statistics", "SPSS", "MATLAB", "AutoCAD", "SolidWorks", "Revit", "Arduino",
    "PLC Programming", "Embedded Systems", "Networking", "Cybersecurity", "Figma", "UI/UX Design",
    "Graphic Design", "Adobe Photoshop", "Canva", "Technical Writing", "Content Writing", "Digital Marketing",
    "SEO", "Project Management", "Agile", "Scrum", "Accounting", "Bookkeeping", "QuickBooks",
    "Financial Analysis", "Auditing", "Customer Service", "Public Speaking", "Research",
    "Laboratory Techniques", "Microbiology", "Quality Control", "Health and Safety", "Surveying", "GIS",
    "Electrical Installation", "Computer Hardware", "Technical Support", "Video Editing", "Photography",
    "Microsoft Word", "Microsoft PowerPoint",
]


class Command(BaseCommand):
    help = "Load a starter list of Nigerian institutions and a skill vocabulary. Safe to run repeatedly."

    def handle(self, *args, **options):
        added = 0
        for name, short, kind, state in INSTITUTIONS:
            _, created = University.objects.get_or_create(
                name=name, defaults={"short_name": short, "kind": kind, "state": state, "is_verified": True}
            )
            added += created
        for name in SKILLS:
            get_or_create_skill(name)
        self.stdout.write(self.style.SUCCESS(f"{added} institutions added ({len(INSTITUTIONS)} in list); {len(SKILLS)} skills in vocabulary."))
