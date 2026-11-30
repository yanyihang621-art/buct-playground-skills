"""Index publisher JATS reading order, including captions and physical table cells."""
import re
from collections import Counter
from xml.etree import ElementTree as ET


def local(element):
    return element.tag.rsplit("}", 1)[-1]


def inline(node, warnings):
    tag = local(node)
    if tag == "alternatives":
        choices = list(node)
        chosen = next((c for c in choices if local(c) == "tex-math"), None)
        if chosen is None:
            chosen = next((c for c in choices if local(c) == "math"), None)
        if chosen is None:
            chosen = choices[0] if choices else None
        return inline(chosen, warnings) if chosen is not None else ""
    if tag in {"graphic", "inline-graphic"}:
        warnings.append("Inspect the visible graphic in the publisher version.")
        return "〔graphic〕"
    if tag == "math":
        warnings.append("Verify rendered MathML layout against the publisher version.")
        return "〔MathML: " + " ".join(node.itertext()).strip() + "〕"
    value = (node.text or "") + "".join(inline(c, warnings) + (c.tail or "") for c in node)
    if tag == "tex-math":
        return value if value.strip().startswith("$") else "$" + value.strip() + "$"
    if tag in {"sup","sub"}:
        script = ("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻" if tag == "sup" else "₀₁₂₃₄₅₆₇₈₉₊₋")
        if all(c in "0123456789+-−" for c in value):
            return value.translate(str.maketrans("0123456789+-−", script+script[-1]))
        return ("^{" if tag=="sup" else "_{") + value + "}"
    return value


def extract(path, include_references=False):
    article = ET.parse(path).getroot()
    if local(article) != "article":
        raise ValueError("Expected a JATS article root; inspect other XML formats separately.")
    def visit(node, path_key, context, ancestors):
        tag = local(node)
        loc = dict(context, xpath=path_key)
        if tag in {"fig","table-wrap","sec","fn","disp-formula"} and node.get("id"):
            loc[tag.replace("-","_")+"_id"] = node.get("id")
        if tag == "sec":
            title = next((q for q in node if local(q)=="title"), None)
            if title is not None:
                loc["section"] = [*loc.get("section",[]), " ".join("".join(title.itertext()).split())]
        ignore = {"contrib-group","permissions","article-categories","custom-meta-group","journal-meta","history","sub-article"}
        if tag in ignore or (tag=="ref-list" and not include_references):
            return
        kinds={"article-title":"title","p":"paragraph","th":"table_header","td":"table_cell",
               "disp-formula":"equation","mixed-citation":"reference","element-citation":"reference"}
        kind = kinds.get(tag)
        if tag=="title" and any(q in ancestors for q in ("sec","abstract","caption","table-wrap","fig")):
            kind = "heading"
        elif tag=="label" and any(q in ancestors for q in ("fig","table-wrap","disp-formula","fn")):
            kind = "label"
        elif tag=="p":
            kind = "caption" if "caption" in ancestors else "footnote" if "fn" in ancestors else "paragraph"
        if kind:
            warnings=[]
            content=re.sub(r"\s+"," ",inline(node,warnings)).strip()
            if content:
                yield content, dict(loc,kind=kind), " ".join(dict.fromkeys(warnings))
            return
        # Row numbers stay global across thead/tbody/tfoot. Nested tables have their own sequence.
        if tag=="table":
            loc["row_counter"]=[0]
        if tag=="tr" and "row_counter" in loc:
            loc["row_counter"][0] += 1
            loc["row"]=loc["row_counter"][0]
        child_counts=Counter()
        cell_number=0
        for child in node:
            name=local(child)
            child_counts[name]+=1
            child_loc=dict(loc)
            if name in {"th","td"}:
                cell_number+=1
                child_loc["cell"]=cell_number
                for attr in ("colspan","rowspan"):
                    if child.get(attr):
                        child_loc[attr]=child.get(attr)
            for text, anchor, issue in visit(child,path_key+f"/{name}[{child_counts[name]}]",child_loc,ancestors+(tag,)):
                anchor.pop("row_counter",None)
                yield text,anchor,issue
    yield from visit(article, "/article[1]", {}, ())
