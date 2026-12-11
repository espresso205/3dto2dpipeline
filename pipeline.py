"""Batch STEP-to-drawing pipeline. Run 'python pipeline.py run --help' for options."""
import argparse
from collections import Counter
from contextlib import closing
from http.client import HTTPException
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import uuid4

from cad_pipeline import batch
from cad_pipeline.storage import atomic_json, catalog, connect, now, writer


def count(value):
    n = int(value)
    if n < 0:
        raise argparse.ArgumentTypeError("数量须大于或等于 0")
    return n


def positive(value):
    n = count(value)
    if n == 0:
        raise argparse.ArgumentTypeError("参数须大于 0")
    return n


def parser():
    cli = argparse.ArgumentParser(description="自动抓取 STEP/STP，批量生成 DXF、PDF 和逐页 PNG。")
    subs = cli.add_subparsers(dest="command", required=True)
    web = subs.add_parser("serve", help="启动本机零件库、审图、数据集和评测工作台")
    web.add_argument("--work-dir", type=Path, default=Path(".pipeline"))
    web.add_argument("--port", type=positive, default=8765)
    for name in ("backup","restore","verify-workbench"):
        sub=subs.add_parser(name,help={"backup":"备份工作台与库存","restore":"验签并恢复备份",
                                      "verify-workbench":"核对冻结快照的公私文件及审图报告"}[name])
        sub.add_argument("--work-dir",type=Path,default=Path(".pipeline"))
        if name!="verify-workbench":
            sub.add_argument("--out",type=Path,required=True)
    for name, description in (("run", "抓取后从库存转换"), ("fetch", "只抓取"),
                              ("convert", "只转换库存"), ("status", "查看库存和队列"),
                              ("verify", "核验库存和图纸摘要"), ("export", "导出可随 Git 提交的配对数据集")):
        sub = subs.add_parser(name, help=description, description=description)
        sub.add_argument("--work-dir", type=Path, default=Path(".pipeline"), help="状态和产物根目录，默认 .pipeline")
        if name in {"run", "fetch", "convert"}:
            sub.add_argument("--retry-failed", action="store_true", help="允许重新处理失败或跳过的项")
            sub.add_argument("--fill", action="store_true", help="按新增唯一模型数、成功出图数补足额度，直到候选用尽")
        if name in {"run", "fetch"}:
            group = sub.add_mutually_exclusive_group()
            group.add_argument("--repo", help="GitHub OWNER/REPO，默认 FreeCAD/FreeCAD-library")
            group.add_argument("--local-dir", type=Path, help="递归扫描本地 STEP/STP")
            sub.add_argument("--ref", default="HEAD", help="Git 提交、分支或标签，默认 HEAD")
            sub.add_argument("--prefix", help="仓库内目录或文件，传 / 扫描全库")
            sub.add_argument("--fetch-count", "--fetch-limit", type=count, default=10,
                             help="本次最多处理的来源文件数，默认 10，0 跳过")
            sub.add_argument("--max-mib", type=positive, default=32, help="单文件上限 MiB，默认 32")
            sub.add_argument("--network-timeout", type=positive, default=20, help="每次网络读超时秒数")
            sub.add_argument("--retries", type=count, default=2, help="瞬时网络错误的额外重试次数")
        if name in {"run", "convert"}:
            sub.add_argument("--convert-count", "--convert-limit", type=count, default=5,
                             help="本次最多启动的不同模型数，默认 5，0 跳过")
            sub.add_argument("--workers", type=positive, default=1, help="并行几何进程数，默认 1")
            sub.add_argument("--part-timeout", type=positive, default=180, help="单件转换超时秒数，默认 180")
        if name == "status":
            sub.add_argument("--details", action="store_true", help="显示逐个模型、来源和失败原因")
        if name == "verify":
            sub.add_argument("--dataset", type=Path, help="核对已导出的数据集，无需库存")
        if name == "export":
            sub.add_argument("--out", type=Path, required=True, help="新数据集目录")
            sub.add_argument("--sha", action="append", default=[], help="选取完整源件 SHA-256，可重复")
            sub.add_argument("--credits", type=Path, help="按 STEP SHA-256 关联署名与许可的 JSON，默认 data/attribution.json")
    return cli


HANDLED = (OSError, ValueError, RuntimeError, HTTPException, KeyError, sqlite3.Error, subprocess.SubprocessError)


def run_batch(db, root, args):
    run_id = uuid4().hex
    report = dict(run_id=run_id, started=now(), counting="success" if args.fill else "attempt",
                  fetch_limit=getattr(args, "fetch_count", 0),
                  convert_limit=getattr(args, "convert_count", 0), fetch=[], convert=[], errors=[])
    for name, operation in (("fetch", batch.fetch), ("convert", batch.convert)):
        if report[name + "_limit"]:
            try:
                operation(db, root, args, report[name])
            except HANDLED as error:
                report["errors"].append({"stage": name, "detail": str(error)})
    report["new_models"] = sum(item["new_model"] for item in report["fetch"])
    report["converted"] = sum(item["status"] == "converted" for item in report["convert"])
    report["remaining"] = dict(
        fetch=report["fetch_limit"] - (report["new_models"] if args.fill else len(report["fetch"])),
        convert=report["convert_limit"] - (report["converted"] if args.fill else len(report["convert"])))
    report["finished"] = now()
    atomic_json(root / "runs" / f"{run_id}.json", report)
    atomic_json(root / "catalog.json", catalog(db))
    result = {name: dict(Counter(item["status"] for item in report[name])) for name in ("fetch", "convert")}
    result.update(new_models=report["new_models"], converted=report["converted"],
                  remaining=report["remaining"], report=str(root / "runs" / f"{run_id}.json"), errors=report["errors"])
    failed = report["errors"] or result["fetch"].get("deferred") or any(
        result[name].get("failed") for name in ("fetch", "convert"))
    return result, int(bool(failed))


def main(argv=None):
    args = parser().parse_args(argv)
    root = args.work_dir.resolve()
    try:
        if args.command == "serve":
            import uvicorn
            from cad_pipeline.workbench.api import create_app
            uvicorn.run(create_app(root), host="127.0.0.1", port=args.port)
            return 0
        if args.command in {"backup","restore","verify-workbench"}:
            from cad_pipeline.workbench import maintenance
            from cad_pipeline.workbench.library import Library
            if args.command=="verify-workbench":
                result=maintenance.verify(Library(root))
            else:
                result=maintenance.checkpoint(root,args.out,restore=args.command=="restore")
            code=int(bool(result["issues"]))
        elif args.command == "verify" and args.dataset is not None:
            result = batch.verify_dataset(args.dataset)
            code = int(bool(result["issues"]))
        elif args.command in {"status", "verify", "export"}:
            if not (root/"catalog.sqlite").is_file():
                raise ValueError(f"未找到库存 {root}，请先运行 fetch 或 run")
            with closing(connect(root, read_only=True)) as db:
                if args.command == "status":
                    items = catalog(db)
                    result = items if args.details else dict(
                        models=dict(Counter(m["status"] for m in items["models"])),
                        sources=dict(Counter(s["status"] for s in items["sources"])))
                    code = 0
                elif args.command == "verify":
                    result = batch.verify(db, root)
                    code = int(bool(result["issues"]))
                else:
                    result = batch.export_dataset(db, root, args.out, args.sha, args.credits)
                    code = 0
        else:
            with writer(root), closing(connect(root)) as db:
                result, code = run_batch(db, root, args)
    except HANDLED as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
