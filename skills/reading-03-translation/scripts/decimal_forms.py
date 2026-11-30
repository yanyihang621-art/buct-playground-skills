"""Validate an author's explicit decimal-mark choices while preserving digits and precision."""
import re


def locate(source,forms):
    located=[]
    for item in forms:
        before=item["source"];after=item["target"]
        marks=(item["source_decimal"],item["target_decimal"])
        if (not all(isinstance(v,str) for v in (before,after)) or set(marks)!={".",","} or
            not re.fullmatch(r"[+−-]?\d+"+re.escape(marks[0])+r"\d+(?:[eE][+−-]?\d+)?",before) or
            after!=before.replace(marks[0],marks[1])):
            raise ValueError("A decimal conversion must preserve the sign, every digit, precision and exponent; declare both decimal conventions.")
        pattern=re.compile(r"(?<![A-Za-z0-9_.,])"+re.escape(before)+r"(?![A-Za-z0-9_]|[.,]\d)")
        starts=[m.start() for m in pattern.finditer(source)]
        pos=item.get("start")
        if pos is None and len(starts)==1:pos=starts[0]
        if type(pos) is not int or pos not in starts:
            raise ValueError("The decimal literal is missing, clipped, or ambiguous. Check its source offset.")
        located.append((pos,pos+len(before),before,after,marks[0]))
    located.sort()
    if any(a[1]>b[0] for a,b in zip(located,located[1:])):
        raise ValueError("Decimal choices overlap.")
    return located


def machine_text(text,forms,field):
    for item in forms:
        literal=item[field]
        canonical=item["source"].replace(item["source_decimal"],".")
        text=re.sub(r"(?<![\d.,])"+re.escape(literal)+r"(?!\d|[.,]\d)",lambda _:canonical,text)
    return text
