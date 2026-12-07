"""Conservative listing rules shared by search and screening."""
import re

LEVEL = re.compile(r"\b(?:senior|sr\.?|lead|principal|head|director|architect|mid[- ]?level|intermediate)\b", re.I)
JUNIOR = re.compile(r"\b(?:junior|graduate|trainee|entry[- ]level|assistant|associate|interns?|internships?)\b", re.I)

# A part of a title names a role only if it has a role noun: "C# / .NET", "2 roles" or
# "Balcatta, Perth" after a separator are details of one role, not a second, unlevelled role.
ROLE_NOUN = re.compile(r"\b(?:engineers?|developers?|programmers?|analysts?|administrators?|consultants?|specialists?"
                       r"|architects?|managers?|officers?|technicians?|scientists?|designers?|leads?|leaders?|testers?"
                       r"|coordinators?|director|head|owners?|modellers?|advisors?|partners?|support)\b", re.I)

def title_parts(title):
    return [p.strip() for p in re.split(r"\s*[|/]\s*", title or "") if p.strip()]

def role_parts(title):
    """The separator-split parts that each name a role; the whole title when none does."""
    parts = title_parts(title)
    roles = [p for p in parts if ROLE_NOUN.search(p)]
    return roles or ([title.strip()] if (title or "").strip() else [])

def ambiguous_level(title):
    """Junior wording, or a mixed-level ad ("Senior Data Analyst | Data Analyst")."""
    roles = role_parts(title)
    return bool(JUNIOR.search(title or "") or (len(roles) > 1 and any(not LEVEL.search(p) for p in roles)))

def excluded_title(title, pattern):
    """Every role the title names carries a senior or management word, anywhere in it
    ("Cyber Security Architect", "Senior Developer (C# / .NET)"). Junior wording and
    mixed-level ads are kept for the JD to decide."""
    if not pattern or ambiguous_level(title):
        return False
    roles = role_parts(title)
    return bool(roles and all(re.search(pattern, p, re.I) for p in roles))

def fifo_required(text):
    for clause in re.split(r"[;\n]|(?<=[.!?])\s+", text or ""):
        if not re.search(r"\b(?:FIFO|DIDO|BIBO|fly[- ]in[- ]fly[- ]out)\b", clause, re.I):
            continue
        # A mention alone (clients, colleagues, or a negation) is not an applicant requirement.
        if re.search(r"\b(?:no|not|without|never)\b.{0,30}\b(?:FIFO|DIDO|BIBO|fly[- ]in[- ]fly[- ]out)\b|\b(?:FIFO|DIDO|BIBO)\b.{0,25}\b(?:not required|not necessary|optional)\b", clause, re.I):
            continue
        if re.search(r"\b(?:FIFO|DIDO|BIBO)\b.{0,25}\b(?:role|position|roster|required|mandatory)\b|\b(?:must|required|roster|position|role)\b.{0,35}\b(?:FIFO|DIDO|BIBO|fly[- ]in[- ]fly[- ]out)\b", clause, re.I):
            return True
    return False

PERTH_SUBURBS = re.compile(r"\b(?:Canning Vale|Cannington|Bentley|Welshpool|Victoria Park|Fremantle|Joondalup|Osborne Park|West Perth|East Perth|Subiaco|Nedlands|Claremont|Malaga|Balcatta|Belmont|Kewdale|Midland|Gosnells|Armadale|Cockburn|Rockingham|Baldivis|Wangara|Wanneroo|Ellenbrook|Bayswater|Morley|South Perth|Burswood|Applecross|Bibra Lake|Henderson|Jandakot|Scarborough|Innaloo|Leederville|Mount Lawley|Kalamunda|Maddington)\b", re.I)

def perth_location(location):
    return bool(re.search(r"\bPerth\b", location or "", re.I) or PERTH_SUBURBS.search(location or ""))


TECHNICAL_TITLE = re.compile(r"\b(?:software|developer|programmer|data|digital|ICT|IT|cyber|network|systems?|analyst|automation|computing|computer|AI|machine learning|application|web|DevOps|cloud)\b", re.I)
NON_IT_PROFESSION = re.compile(r"\b(?:painters?|carpenters?|plumbers?|electricians?|labourers?|factory hand|accessory fitters?|chefs?|cooks?|baristas?|waiters?|nurses?|nursing|dentists?|dental|sonographers?|physiotherapists?|occupational therapists?|speech (?:therapists?|pathologists?)|psychologists?|geologists?|mine surveyors?|mine surveying|civil engineers?|mining engineers?|law graduates?|teachers?|education assistants?|receptionists?)\b", re.I)

def clearly_non_it_title(title):
    return bool(NON_IT_PROFESSION.search(title or "") and not TECHNICAL_TITLE.search(title or ""))


IT_TITLE = re.compile(r"\b(?:IT|ICT|software|developers?|cyber\w*|DevOps|helpdesk|service desk|desktop support|application support|data (?:analysts?|engineers?|scientists?)|business intelligence|machine learning|AI engineer|web (?:developers?|designers?)|database|cloud (?:engineers?|support|administrators?)|systems? (?:administrators?|engineers?)|network (?:engineers?|administrators?)|test analysts?|QA engineers?|UX|UI)\b", re.I)
IT_CONTEXT = re.compile(r"\b(?:software development|software engineering|software testing|software implementation|Python|SQL|JavaScript|React|IT support|information technology|ICT|ITIL|ServiceNow|Active Directory|network administration|cybersecurity|machine learning|Power BI|data warehouse|database|SaaS|API integration|systems? implementation|software testing)\b", re.I)

def it_evidence(title, context="", subclassification=""):
    if IT_TITLE.search(title or ""):
        return True
    if subclassification.casefold() in {"developers/programmers", "engineering - software", "help desk & it support", "business/systems analysts", "testing & quality assurance", "networks & systems administration", "database development & administration", "security", "web development & production"}:
        return True
    return bool(IT_CONTEXT.search(context or ""))
