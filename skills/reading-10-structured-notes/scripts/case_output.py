"""Build or check a case result from the actual output files. No network or model service."""
import argparse
import itertools
import json
import math
from pathlib import Path
import re
import tempfile


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile("w",dir=path.parent,encoding="utf-8",delete=False) as handle:
        json.dump(value,handle,ensure_ascii=False,indent=2,allow_nan=False)
        handle.write("\n")
        temporary=Path(handle.name)
    temporary.replace(path)


def pointer(value, path):
    if path and not path.startswith("/"):
        raise ValueError("Expected a JSON pointer: "+path)
    for key in path.split("/")[1:]:
        key=key.replace("~1","/").replace("~0","~")
        value=value[int(key)] if isinstance(value,list) and key.isdecimal() else value[key]
    return value


def file_in(root,name):
    if not isinstance(name,str) or not name.strip():
        raise ValueError("Expected a nonempty output file path")
    local=Path(name)
    path=(root/local).resolve()
    if local.is_absolute() or root not in path.parents or not path.is_file() or path.stat().st_size==0:
        raise ValueError("Result refers to a missing, empty or external file: "+name)
    return path


def bind(spec,root):
    if isinstance(spec,list):
        return [bind(v,root) for v in spec]
    if not isinstance(spec,dict):
        return spec
    if len(spec)==1 and (key:=next(iter(spec))) in {"$json","$text","$artifact"}:
        value=spec[key]
        if key=="$json":
            file,_,select=value.partition("#")
            return pointer(read(file_in(root,file)),select)
        path=file_in(root,value)
        return path.read_text(encoding="utf-8-sig") if key=="$text" else path.relative_to(root).as_posix()
    return {k:bind(v,root) for k,v in spec.items()}


TYPES={"object":dict,"array":list,"string":str,"number":(int,float),"integer":int,"boolean":bool,"null":type(None)}


def normalize(contract):
    if isinstance(contract,list):
        return descriptors(contract)
    if not isinstance(contract,dict):
        return {}
    if any(k in contract for k in ("properties","$ref","allOf","anyOf","oneOf","additionalProperties")):
        return contract
    for name in ("fields","required_fields"):
        if name in contract and isinstance(contract[name],(list,dict)):
            inner=descriptors(contract[name])
            if isinstance(contract.get("required"),list):
                inner["required"]=contract["required"]
            return inner
    if "type" in contract or isinstance(contract.get("required"),list) or "$schema" in contract:
        return contract
    return descriptors(contract) if contract and not set(contract)&{"description","example","artifacts","instructions","format"} else {}


def descriptors(fields):
    props={}; required=[]
    if isinstance(fields,dict):
        entries=[(k,v) for k,v in fields.items()]
    else:
        entries=[(v if isinstance(v,str) else v.get("name") or v.get("field") or v.get("key"),v) for v in fields if isinstance(v,(dict,str))]
    for name,row in entries:
        if not isinstance(name,str) or not name:
            continue
        if isinstance(row,dict):
            spec={k:v for k,v in row.items() if k not in {"name","field","key"} and (k!="required" or isinstance(v,list))}
            if "fields" in spec or "required_fields" in spec:
                spec=normalize(spec)
            props[name]=spec
        else:
            props[name]={"type":row} if isinstance(row,str) and row in TYPES else {}
        if not isinstance(row,dict) or row.get("required") is not False:
            required.append(name)
    return {"type":"object","properties":props,"required":required}


def equal(a,b):
    if isinstance(a,bool)!=isinstance(b,bool):
        return False
    if isinstance(a,list) and isinstance(b,list):
        return len(a)==len(b) and all(equal(v,w) for v,w in zip(a,b))
    if isinstance(a,dict) and isinstance(b,dict):
        return a.keys()==b.keys() and all(equal(a[k],b[k]) for k in a)
    return a==b


def typed(x,name):
    if name=="integer":
        return type(x) is int or type(x) is float and math.isfinite(x) and x.is_integer()
    if name=="number":
        return type(x) in {int,float} and (type(x) is int or math.isfinite(x))
    return name in TYPES and isinstance(x,TYPES[name])


def portable_check(value,rule,root,place="$",depth=0):
    if rule is False:
        return [place+": value is prohibited"]
    if not isinstance(rule,dict) or depth>70:
        return [place+": nesting exceeds local validator"] if depth>70 else []
    errors=[]
    def sub(x,s,where=place):
        return portable_check(x,s,root,where,depth+1)
    if "$ref" in rule:
        ref=rule["$ref"]
        if isinstance(ref,str) and ref.startswith("#"):
            errors+=sub(value,pointer(root,ref[1:]))
        else:
            errors.append(place+": external schema reference unavailable offline")
    kind=rule.get("type")
    if kind and not any(typed(value,t) for t in ([kind] if isinstance(kind,str) else kind)):
        return errors+[place+": expected "+str(kind)]
    if "enum" in rule and not any(equal(value,v) for v in rule["enum"]):
        errors.append(place+": value is outside enum")
    if "const" in rule and not equal(value,rule["const"]):
        errors.append(place+": value differs from const")
    for group in ("allOf","anyOf","oneOf"):
        if group in rule:
            hits=sum(not sub(value,s) for s in rule[group])
            if (group=="allOf" and hits!=len(rule[group])) or (group=="anyOf" and not hits) or (group=="oneOf" and hits!=1):
                errors.append(place+": incompatible "+group)
    if "not" in rule and not sub(value,rule["not"]):
        errors.append(place+": matched a prohibited schema")
    if "if" in rule:
        errors+=sub(value,rule.get("then" if not sub(value,rule["if"]) else "else",{}))
    if isinstance(value,dict):
        props=rule.get("properties",{})
        errors.extend(place+": missing "+k for k in rule.get("required",[]) if k not in value)
        for k,v in value.items():
            matches=[s for p,s in rule.get("patternProperties",{}).items() if re.search(p,k)]
            if k in props:
                matches.append(props[k])
            for s in matches or [rule.get("additionalProperties",True)]:
                errors+=sub(v,s,place+"/"+k)
    if isinstance(value,list):
        if rule.get("uniqueItems") and any(equal(a,b) for a,b in itertools.combinations(value,2)):
            errors.append(place+": duplicate items")
        prefix=rule.get("prefixItems",[])
        for i,v in enumerate(value):
            errors+=sub(v,prefix[i] if i<len(prefix) else rule.get("items",{}),place+"/"+str(i))
    if isinstance(value,str) and "pattern" in rule and not re.search(rule["pattern"],value):
        errors.append(place+": pattern mismatch")
    if typed(value,"number"):
        for k,op in [("minimum",lambda a,b:a<b),("maximum",lambda a,b:a>b),("exclusiveMinimum",lambda a,b:a<=b),("exclusiveMaximum",lambda a,b:a>=b)]:
            if k in rule and op(value,rule[k]):
                errors.append(place+": fails "+k)
    for typ,small,large in [(str,"minLength","maxLength"),(list,"minItems","maxItems"),(dict,"minProperties","maxProperties")]:
        if isinstance(value,typ) and (len(value)<rule.get(small,0) or len(value)>rule.get(large,float("inf"))):
            errors.append(place+": size outside declared bounds")
    return errors


def selected_paths(value,parts):
    if not parts:
        yield value
        return
    head,*tail=parts
    if head=="*":
        if not isinstance(value,(list,dict)):
            raise ValueError("Artifact wildcard requires an array or object")
        for v in (value.values() if isinstance(value,dict) else value):
            yield from selected_paths(v,tail)
    else:
        yield from selected_paths(pointer(value,"/"+head),tail)


def inspect(case,result,root,path_fields=()):
    errors=[]
    if not isinstance(result,dict) or "case_id" not in case or not equal(result.get("case_id"),case["case_id"]):
        errors.append("case_id missing or differs from the original case")
    schema=normalize(case.get("output_contract",{}))
    engine="local constraints"
    try:
        from jsonschema.validators import validator_for
        from referencing import Registry
    except ImportError:
        errors+=portable_check(result,schema,schema)
    else:
        selected=validator_for(schema)
        selected.check_schema(schema)
        errors.extend(f"{err.json_path}: {err.message}" for err in selected(schema,registry=Registry()).iter_errors(result))
        engine="JSON Schema"
    inferred=[]
    if isinstance(result,dict):
        for key in ("deliverables","artifacts"):
            rows=result.get(key)
            if isinstance(rows,list):
                inferred.extend(f"/{key}/{idx}/path" for idx,row in enumerate(rows)
                                if isinstance(row,dict) and isinstance(row.get("path"),str))
    for field in dict.fromkeys([*path_fields,*inferred]):
        try:
            if not field.startswith("/"):
                raise ValueError("Use a JSON pointer for an artifact field")
            for name in selected_paths(result,field[1:].split("/")):
                file_in(root,name)
        except (ValueError,KeyError,IndexError,TypeError) as exc:
            errors.append(field+": "+str(exc))
    return dict(passed=not errors,engine=engine,case_id=case.get("case_id"),errors=errors,
                manual_review="Check original prose requirements, scientific support and actual document rendering.")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case",type=Path,required=True)
    p.add_argument("--result",type=Path,required=True)
    p.add_argument("--map",type=Path,help="Optional field map using $text, $json or $artifact; direct values are also allowed.")
    p.add_argument("--path-field",action="append",default=[],help="Check a file path in the result, e.g. /artifacts/*/path")
    p.add_argument("--report",type=Path)
    a=p.parse_args()
    root=a.result.parent.resolve()
    try:
        case=read(a.case)
        if a.map:
            result=bind(read(a.map),root)
            if "case_id" in result and not equal(result["case_id"],case["case_id"]):
                raise ValueError("Field map contains a conflicting case_id")
            result["case_id"]=case["case_id"]
        else:
            result=read(a.result)
        report=inspect(case,result,root,a.path_field)
        if a.map and report["passed"]:
            write(a.result,result)
    except Exception as exc:
        report=dict(passed=False,errors=[str(exc)])
    if a.report:
        write(a.report,report)
    print(json.dumps(report,ensure_ascii=False))
    return 0 if report["passed"] else 2

if __name__=="__main__":
    raise SystemExit(main())
