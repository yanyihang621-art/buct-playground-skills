"""Order positioned tokens, keeping the original words and coordinates as evidence."""
import math
import re
import statistics
from collections import Counter


def median(values, default=10.0):
    return statistics.median(values) if values else default


def bounds(items):
    boxes = [item["bbox"] for item in items]
    return [round(min(b[0] for b in boxes), 2), round(min(b[1] for b in boxes), 2),
            round(max(b[2] for b in boxes), 2), round(max(b[3] for b in boxes), 2)]


def center(box):
    return (box[1] + box[3]) / 2


def join_words(words):
    if not words:
        return ""
    text = words[0]["text"]
    for prev, word in zip(words, words[1:]):
        gap = word["bbox"][0] - prev["bbox"][2]
        tight = gap <= max(0.7, min(prev["size"], word["size"]) * 0.10)
        adjacent_cjk = re.search(r"[\u3000-\u9fff]$", prev["text"]) and re.match(r"[\u3000-\u9fff]", word["text"])
        text += ("" if tight or adjacent_cjk else " ") + word["text"]
    return text


def group_lines(words, width, tables):
    def cell_owner(word):
        box = word["bbox"]
        x, y = (box[0]+box[2])/2, center(box)
        return next((t["id"] for t in tables if t["bbox"][0] <= x <= t["bbox"][2]
                     and t["bbox"][1] <= y <= t["bbox"][3]), None)

    bands = []
    for word in sorted(words, key=lambda w: (center(w["bbox"]), w["bbox"][0])):
        y = center(word["bbox"])
        prior = bands[-1] if bands else None
        if prior and abs(y-prior["center"]) <= max(2.0, .44*max(prior["size"], word["size"])):
            prior["words"].append(word)
        else:
            bands.append({"center": y, "size": word["size"], "words": [word]})
    lines = []
    for band in bands:
        members = sorted(band["words"], key=lambda w: w["bbox"][0])
        h = median([w["size"] for w in members])
        gap_limit = max(11, min(width * .032, h * 1.7))
        runs = []
        for w in members:
            owner = cell_owner(w)
            if (not runs or owner != runs[-1][0] or
                    w["bbox"][0] - runs[-1][1][-1]["bbox"][2] > gap_limit):
                runs.append((owner, []))
            runs[-1][1].append(w)
        for owner, items in runs:
            box = bounds(items)
            role = "table_text" if owner else "body"
            line = {"bbox": box, "text": join_words(items), "role": role, "words": items,
                    "size": round(median([w["size"] for w in items]), 2)}
            if owner:
                line["table_id"] = owner
            lines.append(line)
    return lines


def aligned_tables(page):
    """Recover a conservative word-box grid where no vector table was found."""
    rows = []
    for line in sorted(page["lines"], key=lambda l: (center(l["bbox"]),l["bbox"][0])):
        if not rows or abs(center(rows[-1][0]["bbox"])-center(line["bbox"])) > max(2.5,.42*line["size"]):
            rows.append([])
        rows[-1].append(line)
    rows = [sorted(r,key=lambda l:l["bbox"][0]) for r in rows]
    i=0
    while i<len(rows):
        first=rows[i]
        if len(first)<2 or any(l.get("table_id") for l in first):
            i+=1; continue
        group=[first]
        for other in rows[i+1:]:
            if len(other)!=len(first) or any(l.get("table_id") for l in other):
                break
            if other[0]["bbox"][1]-group[-1][0]["bbox"][3]>max(34,3*first[0]["size"]):
                break
            if not all(min(abs(a["bbox"][side]-b["bbox"][side]) for side in (0,2))<max(11,1.2*a["size"])
                       for a,b in zip(first,other)):
                break
            group.append(other)
        short=all(len(l["text"])<46 for r in group for l in r)
        numeric=sum(bool(re.search(r"\d",l["text"])) for r in group for l in r[1:])
        recent_caption=any(re.match(r"^(?:table|表)\s*[A-Z]?\d+",l["text"],re.I)
                           for r in rows[max(0,i-3):i] for l in r)
        if len(group)>=3 and short and numeric>=2 and (len(first)>=3 or recent_caption):
            tid=f'p{page["page"]:03d}-t{len(page["tables"])+1:02d}'
            cells=[]
            for ri,r in enumerate(group,1):
                for ci,l in enumerate(r,1):
                    cells.append(dict(row=ri,column=ci,row_span=1,col_span=1,bbox=l["bbox"],text=l["text"]))
                    l["table_id"],l["role"]=tid,"table_text"
            page["tables"].append(dict(id=tid,bbox=bounds(cells),rows=[[l["text"] for l in r] for r in group],
                                       cells=cells,basis="candidate from aligned word boxes; limits are ink boxes, spans unverified"))
            i+=len(group)
        else:
            i+=1


def find_gutters(lines, width):
    """Sustained vertical whitespace with same-height ink on both sides."""
    body = [l for l in lines if l["role"] == "body"]
    rows = []
    for line in sorted(body, key=lambda l: center(l["bbox"])):
        if not rows or abs(center(rows[-1][0]["bbox"])-center(line["bbox"])) > max(3, line["size"]*.55):
            rows.append([])
        rows[-1].append(line)
    # Favor cuts supported by many actual inter-column gaps. A crossing title
    # can interrupt a gutter; its span must split the page into reading bands.
    candidates = []
    for i in range(18, 84):
        x = width*i/100
        paired = crossing = left = right = 0
        gap_mid = []
        for row in rows:
            boxes = [l["bbox"] for l in row]
            a = [b[2] for b in boxes if b[2] <= x]
            b = [v[0] for v in boxes if v[0] >= x]
            cross = any(v[0] < x < v[2] for v in boxes)
            crossing += cross
            left += bool(a)
            right += bool(b)
            if a and b and not cross:
                paired += 1
                gap_mid.append((max(a)+min(b))/2)
        if paired >= 2 and paired >= .20*(paired+crossing) and min(left,right) >= 3:
            score = paired - .55*crossing - .12*abs(x-median(gap_mid))/max(1,width/100)
            if score > .8:
                candidates.append((score, x))
    candidates.sort(reverse=True)
    cuts = []
    for score, x in candidates:
        if len(cuts) >= 2 or (cuts and score < .62*candidates[0][0]):
            break
        if all(abs(x-cut) >= .235*width for cut in cuts):
            cuts.append(x)
    return sorted(cuts)


def reading_order(lines, cuts, tables):
    if not cuts:
        return sorted(lines, key=lambda l: (round(center(l["bbox"])/3), l["bbox"][0]))
    # A whole-page whitespace band can mark a change of layout even when
    # the first line in the new, single-column section is very short.
    vertical = sorted(lines,key=lambda l:l["bbox"][1])
    bands=[]; bottom=None
    gap_limit=max(28,3*median([l["size"] for l in lines]))
    for l in vertical:
        if bottom is None or l["bbox"][1]-bottom > gap_limit:
            bands.append([])
        bands[-1].append(l)
        bottom=max(bottom or 0,l["bbox"][3])
    if len(bands)>1:
        return [l for band in bands for l in reading_order(band,cuts,tables)]
    spanning_tables = {t["id"] for t in tables if any(t["bbox"][0] < x < t["bbox"][2] for x in cuts)}
    def spans_with_table(line):
        if not re.match(r"^(?:table|表)\s*[A-Z]?\d+",line["text"],re.I):
            return False
        return any(t["id"] in spanning_tables and
                   0 <= t["bbox"][1]-line["bbox"][3] <= max(42,3*line["size"])
                   for t in tables)
    anchors = [l for l in lines if spans_with_table(l) or l.get("table_id") in spanning_tables or
               any(l["bbox"][0] < x < l["bbox"][2] for x in cuts)]
    anchors.sort(key=lambda l: (round(center(l["bbox"])/3),l["bbox"][0]))
    anchor_ids = {id(l) for l in anchors}
    pending = sorted((l for l in lines if id(l) not in anchor_ids), key=lambda l: center(l["bbox"]))
    def column_key(line):
        b = line["bbox"]
        return (sum((b[0]+b[2])/2 > x for x in cuts), round(center(b)/3), b[0])
    result, pos = [], 0
    for anchor in anchors:
        end = pos
        while end < len(pending) and center(pending[end]["bbox"]) < center(anchor["bbox"])-2:
            end += 1
        result.extend(sorted(pending[pos:end], key=column_key))
        result.append(anchor)
        pos = end
    return result + sorted(pending[pos:], key=column_key)


def heading_depth(text, size, base):
    match = re.match(r"^(\d+(?:\.\d+){0,3})[.)、]?\s+[^\d]", text)
    if match and len(text) < 130 and (size >= .98*base or match[1].count(".")):
        return 1+match[1].count(".")
    if re.fullmatch(r"(?:abstract|summary|introduction|methods?|results?|discussion|conclusions?|references|acknowledg(?:e)?ments|摘要|引言|方法|结果|讨论|结论|参考文献)\s*[:：]?",text,re.I):
        return 1
    if len(text) < 100 and size >= base * 1.18 and not text.endswith((".", "。")):
        return 1
    return None


def classify(pages):
    counts = Counter()
    def margin_key(line, page):
        b, h = line["bbox"], page["height"]
        zone = "header" if b[3] <= h*.12 else ("footer" if b[1] >= h*.89 else None)
        return (zone, re.sub(r"\d+", "#", line["text"].strip().casefold()),
                round(b[1]/h*40)) if zone else None
    for page in pages:
        counts.update(set(margin_key(l,page) for l in page["lines"]) - {None})
    history = []
    for page in pages:
        lines, width = page["lines"], page["width"]
        for l in lines:
            key = margin_key(l,page)
            if key and (counts[key] >= max(2,math.ceil(len(pages)*.35)) or
                        re.fullmatch(r"(?:page\s*)?\d+(?:\s*(?:/|of)\s*\d+)?", l["text"],re.I)):
                l["role"] = "running_"+key[0]
        cuts = find_gutters(lines,width)
        page["gutter_x"] = [round(x,2) for x in cuts]
        margin = [l for l in lines if l["role"].startswith("running_")]
        lines = reading_order([l for l in lines if not l["role"].startswith("running_")], cuts, page["tables"])
        body_sizes = [w["size"] for l in lines for w in l["words"] if l["role"] == "body"]
        base = median(body_sizes)
        title_max = max((l["size"] for l in lines if l["bbox"][1] < page["height"]*.32),default=0)
        for n, l in enumerate(lines+margin,1):
            l["id"] = f'p{page["page"]:03d}-l{n:04d}'
            text = l["text"].strip()
            if l["role"] == "body":
                if re.match(r"^(?:(?:fig(?:ure)?\.?|table|scheme)\s*[A-Z]?\d+(?:[a-z])?\b|[图表]\s*[A-Z]?\d+(?!\d))",text,re.I):
                    l["role"] = "caption"
                elif page["page"] == 1 and l["size"] == title_max and title_max > base*1.35 and l["bbox"][1] < page["height"]*.32:
                    l["role"] = "title"
                elif re.search(r"[=≈≃≤≥∑∫]",text) and (len(text)<95 or re.search(r"\(\d+[a-z]?\)$",text)):
                    l["role"] = "equation_candidate"
                elif re.match(r"^\[\d+\]",text) or (history and re.search(r"References|参考文献",history[0],re.I) and not heading_depth(text,l["size"],base)):
                    l["role"] = "reference"
                elif (depth := heading_depth(text,l["size"],base)):
                    l["role"],l["level"] = "heading",depth
                    history = history[:depth-1]+[text]
                elif l["bbox"][1] > .70*page["height"] and l["size"] < .89*base:
                    l["role"] = "footnote_candidate"
            l["section_path"] = history.copy() if not l["role"].startswith("running_") else []
        page["lines"] = lines + margin
        add_structures(page)


def add_structures(page):
    lines=page["lines"]; paragraphs=[]
    for line in lines:
        if line["role"] not in {"body","reference","footnote_candidate"}: continue
        prev=paragraphs[-1]["members"][-1] if paragraphs else None
        index=int(line["id"].split("-l")[1])
        if prev:
            b,a=line["bbox"],prev["bbox"]
            adjacent=(index==int(prev["id"].split("-l")[1])+1 and line["role"]==prev["role"]
                      and -1<=b[1]-a[3]<=max(5,prev["size"]*.7)
                      and abs(b[0]-a[0]) <= max(9,prev["size"])
                      and abs(line["size"]-prev["size"])<=1)
        if not prev or not adjacent: paragraphs.append({"members":[]})
        paragraphs[-1]["members"].append(line)
    page["paragraphs"]=[]
    for n,g in enumerate(paragraphs,1):
        members=g["members"]
        page["paragraphs"].append(dict(id=f'p{page["page"]:03d}-b{n:04d}',role=members[0]["role"],section_path=members[0]["section_path"],
            bbox=bounds(members),line_ids=[x["id"] for x in members],text="\n".join(x["text"] for x in members)))

    page["captions"]=[];page["equations"]=[]
    for l in lines:
        if l["role"]=="caption":
            b=l["bbox"]; is_table=bool(re.match(r"^(?:table|表)",l["text"],re.I))
            candidates=[]
            for entry in page["tables"] if is_table else page["images"]:
                a=entry["bbox"]
                overlap=max(0,min(a[2],b[2])-max(a[0],b[0]))
                distance=min(abs(b[1]-a[3]),abs(a[1]-b[3]))
                if overlap>0 and distance<max(55,4*l["size"]):
                    candidates.append((distance,entry["id"]))
            page["captions"].append({"line_id":l["id"],"text":l["text"],"bbox":b,
                "nearby_region_id":min(candidates)[1] if candidates else None,
                "link_basis":"geometry candidate; inspect page for vector artwork, multi-panel figures and ambiguous neighbors"})
        if l["role"]=="equation_candidate":
            labels=[k for k in lines if k["bbox"][0]>=l["bbox"][2] and
                    abs(center(k["bbox"])-center(l["bbox"]))<l["size"]*.75 and
                    re.fullmatch(r"\([A-Za-z]?\d+[a-z]?\)",k["text"])]
            eq={"line_id":l["id"],"text":l["text"],"bbox":l["bbox"]}
            if labels:
                tag=min(labels,key=lambda k:k["bbox"][0]);eq.update(label=tag["text"],label_line_id=tag["id"])
            page["equations"].append(eq)
