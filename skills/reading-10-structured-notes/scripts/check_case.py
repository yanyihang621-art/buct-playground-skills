"""Check an existing case result and its editable deliverables."""
import argparse
import json
from pathlib import Path
from case_output import file_in, inspect, read


def check(case,result,root=None):
    verdict=inspect(case,result,Path(root or ".").resolve())
    return verdict["errors"],[verdict["manual_review"]]


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case",type=Path)
    cli.add_argument("result",type=Path)
    cli.add_argument("--artifact",action="append",default=[])
    cli.add_argument("--path-field",action="append",default=[])
    args=cli.parse_args()
    try:
        root=args.result.resolve().parent
        report=inspect(read(args.case),read(args.result),root,args.path_field)
        for item in args.artifact:
            try:
                file_in(root,item)
            except ValueError as exc:
                report["errors"].append(str(exc))
        print(json.dumps({"errors":report["errors"],"manual_checks":[report["manual_review"]]},ensure_ascii=False))
        return 1 if report["errors"] else 0
    except Exception as exc:
        cli.exit(2,str(exc)+"\n")

if __name__=="__main__":
    raise SystemExit(main())
