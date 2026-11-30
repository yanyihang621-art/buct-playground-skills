"""Compare explicitly stated necessary and sufficient conditions across English, Chinese and French."""
import re
import unicodedata

PATTERNS={
    "both":(r"\bnecessary\s+and\s+sufficient\b|\bsufficient\s+and\s+necessary\b|\bif\s+and\s+only\s+if\b",
            r"充要条件|充分必要条件|必要(?:且|而且)充分|充分(?:且|而且)必要|当且仅当|既(?:是)?必要(?:条件)?又(?:是)?充分",
            r"\bnécessaires?\s+et\s+suffisantes?\b|\bsi\s+et\s+seulement\s+si\b"),
    "necessary_only":(r"\bnecessary\s*(?:,\s*)?(?:but\s+not|and\s+not)\s+sufficient\b",
                      r"必要(?:条件)?[，,\s]*(?:但|而|却)(?:并)?(?:非|不(?:是)?)充分(?:条件)?",
                      r"\bnécessaires?\s*,?\s+mais\s+(?:pas|non)\s+suffisantes?\b"),
    "sufficient_only":(r"\bsufficient\s*(?:,\s*)?(?:but\s+not|and\s+not)\s+necessary\b",
                       r"充分(?:条件)?[，,\s]*(?:但|而|却)(?:并)?(?:非|不(?:是)?)必要(?:条件)?",
                       r"\bsuffisantes?\s*,?\s+mais\s+(?:pas|non)\s+nécessaires?\b")}


def condition_strength(text):
    text=unicodedata.normalize("NFKC",text)
    matches=set()
    for name,patterns in PATTERNS.items():
        for pattern in patterns:
            for m in re.finditer(pattern,text,re.I):
                # Negation of the whole statement requires reading its full syntax.
                if re.search(r"(?:\bnot\s+(?:both\s+)?|\bpas\s+|并非|不是|并不是)$",text[max(0,m.start()-18):m.start()],re.I):
                    continue
                matches.add(name)
    return next(iter(matches)) if len(matches)==1 else None
