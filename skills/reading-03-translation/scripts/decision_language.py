"""Read explicitly stated calendar bounds and the force of operative verbs."""
import re

YEAR = r"(?<!\d)((?:1[5-9]|20|21)\d{2})(?!\d)"
BOUNDS = {
    "on_or_before": (
        r"(?:\b(?:no later than|at (?:the )?latest (?:in|by)|(?:by|in)\s*,?\s*or\s+before\s*,?|by(?: the end of)?|au plus tard en|d['’]ici(?: à)?)\s*)"+YEAR,
        YEAR+r"\s*(?:at the latest|au plus tard|年(?:或)?(?:以前|及以前)|年或更早)",
        r"(?:不迟于|不晚于|最迟(?:于|在)?|截至)\s*"+YEAR,
    ),
    "after": (r"(?:\b(?:after|après)|晚于|迟于)\s*"+YEAR, YEAR+r"\s*年(?:之后|以后)"),
    "before": (r"(?:\b(?:before|avant)|早于)\s*"+YEAR, YEAR+r"\s*年之前"),
    "on_or_after": (r"(?:\b(?:no earlier than|at the earliest in|à partir de)|不早于)\s*"+YEAR,),
}
FORCE = {
    "propose":r"\b(?:propos(?:e|es|ed|ing|al|als|er|ent|ée?s?)|recommend(?:s|ed|ation)?)\b|提议|建议|拟议",
    "adopt":r"\b(?:adopt(?:s|ed|ing|er|ent|ée?s?)?|approv(?:e|es|ed)|approuv(?:e|er|ée?s?))\b|采纳|通过决议|批准",
    "decide":r"\b(?:decid(?:e|es|ed)|resolv(?:e|es|ed)|décid(?:e|er|é|ent))\b|决定|决议规定",
    "request":r"\b(?:requests?|requested|asks?\s+(?:for|that)|demande(?:r|nt)?)\b|请求|要求",
    "encourage":r"\b(?:encourag(?:e|es|ed|er|ent))\b|鼓励",
}

def dates(text):
    found = {}
    occupied = []
    # Longer phrases have priority over nested "before 2035".
    matches=[(m.start(),m.end(),m.group(1),kind) for kind,patterns in BOUNDS.items()
             for pattern in patterns for m in re.finditer(pattern,text,re.I)]
    for a,b,y,kind in sorted(matches,key=lambda t:(-(t[1]-t[0]),t[0])):
        if any(a<v and u<b for u,v in occupied):
            continue
        occupied.append((a,b))
        found.setdefault(y,set()).add(kind)
    return {y:sorted(v) for y,v in found.items()}

def forces(text):
    return sorted(k for k,p in FORCE.items() if re.search(p,text,re.I))
