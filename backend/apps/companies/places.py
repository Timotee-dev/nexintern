"""Where to look inside a state: its main towns, and the kinds of organisation that take students, large and small."""
import re

TOWNS = {
    "Abia": ["Umuahia", "Aba", "Arochukwu", "Ohafia"], "Adamawa": ["Yola", "Mubi", "Jimeta", "Numan"],
    "Akwa Ibom": ["Uyo", "Eket", "Ikot Ekpene", "Oron"], "Anambra": ["Awka", "Onitsha", "Nnewi", "Ekwulobia"],
    "Bauchi": ["Bauchi", "Azare", "Misau"], "Bayelsa": ["Yenagoa", "Ogbia", "Brass"], "Benue": ["Makurdi", "Gboko", "Otukpo"],
    "Borno": ["Maiduguri", "Biu", "Bama"], "Cross River": ["Calabar", "Ogoja", "Ikom"],
    "Delta": ["Asaba", "Warri", "Sapele", "Effurun", "Ughelli"], "Ebonyi": ["Abakaliki", "Afikpo", "Onueke"],
    "Edo": ["Benin City", "Auchi", "Ekpoma", "Uromi"], "Ekiti": ["Ado-Ekiti", "Ikere", "Ikole", "Oye"],
    "Enugu": ["Enugu", "Nsukka", "Agbani", "Oji River"], "Gombe": ["Gombe", "Kumo", "Dukku"], "Imo": ["Owerri", "Orlu", "Okigwe", "Mbaise"],
    "Jigawa": ["Dutse", "Hadejia", "Gumel", "Kazaure"], "Kaduna": ["Kaduna", "Zaria", "Kafanchan", "Kagoro"],
    "Kano": ["Kano", "Wudil", "Gaya", "Rano"], "Katsina": ["Katsina", "Daura", "Funtua", "Malumfashi"],
    "Kebbi": ["Birnin Kebbi", "Argungu", "Zuru"], "Kogi": ["Lokoja", "Okene", "Kabba", "Idah"],
    "Kwara": ["Ilorin", "Offa", "Omu-Aran", "Jebba"],
    "Lagos": ["Ikeja", "Lekki", "Victoria Island", "Yaba", "Surulere", "Ikorodu", "Apapa", "Ajah"],
    "Nasarawa": ["Lafia", "Keffi", "Karu"], "Niger": ["Minna", "Suleja", "Bida", "Kontagora"],
    "Ogun": ["Abeokuta", "Ijebu Ode", "Sagamu", "Ota", "Ilaro"], "Ondo": ["Akure", "Ondo town", "Owo", "Ikare", "Okitipupa", "Ore", "Idanre"],
    "Osun": ["Osogbo", "Ile-Ife", "Ilesa", "Ede", "Ikirun"], "Oyo": ["Ibadan", "Ogbomosho", "Oyo town", "Iseyin", "Saki"],
    "Plateau": ["Jos", "Bukuru", "Pankshin"], "Rivers": ["Port Harcourt", "Obio-Akpor", "Bonny", "Eleme"],
    "Sokoto": ["Sokoto", "Tambuwal", "Wurno"], "Taraba": ["Jalingo", "Wukari", "Bali"], "Yobe": ["Damaturu", "Potiskum", "Gashua"],
    "Zamfara": ["Gusau", "Kaura Namoda", "Talata Mafara"], "Abuja": ["Garki", "Wuse", "Maitama", "Gwarinpa", "Jabi", "Central Business District"],
}
STATE_NAMES = list(TOWNS)

# Small and large: every kind of organisation that might host a student, so a state is searched in depth, not just for "big companies".
BUSINESS_TYPES = [
    "software and IT companies", "technology startups", "banks and microfinance banks", "hospitals and clinics", "schools and training centres",
    "engineering and construction firms", "hotels and event centres", "radio and TV stations and media houses", "telecom and internet service providers",
    "farms and agro-processing companies", "manufacturing and processing companies", "government agencies and ministries",
    "NGOs and development organisations", "logistics and transport companies", "insurance and cooperative societies",
    "printing, branding and digital marketing agencies", "electronics, computer and phone businesses", "real estate and property firms",
    "oil, gas and power companies", "accounting, law and consulting firms",
]

_STATE_RE = {s: re.compile(rf"\b{re.escape(s)}\b", re.I) for s in STATE_NAMES}


_TOWN_RE = [(re.compile(rf"\b{re.escape(t.replace(' town', ''))}\b", re.I), state) for state, towns in TOWNS.items() for t in towns]


def states_in(text: str) -> list[str]:
    """Nigerian states a request names, in the order they appear; a town counts as its state. 'FCT' means Abuja."""
    found = [(m.start(), s) for s, rx in _STATE_RE.items() if (m := rx.search(text or ""))]
    found += [(m.start(), state) for rx, state in _TOWN_RE if (m := rx.search(text or ""))]
    if re.search(r"\bFCT\b", text or ""):
        found.append((re.search(r"\bFCT\b", text).start(), "Abuja"))
    return list(dict.fromkeys(s for _, s in sorted(found)))
