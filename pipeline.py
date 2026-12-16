"""Batch STEP-to-drawing pipeline. Run 'python pipeline.py run --help' for options."""

import argparse
from collections import Counter
from contextlib import closing
from http.client import HTTPException
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import uuid4

from cad_pipeline import ENGINE, ENGINES, batch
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
    review = subs.add_parser("review", help="核验库存图纸并读取制图引擎的审图结论")
    review.add_argument("--work-dir", type=Path, default=Path(".pipeline"))
    review.add_argument("--workers", type=positive, default=3)
    review.add_argument("--sha", action="append", default=[])
    task = subs.add_parser("scheduled-run", help="由 Windows 任务计划程序执行已登记的采集")
    task.add_argument("--work-dir", type=Path, required=True)
    task.add_argument("--id", required=True)
    scoring = subs.add_parser("score-step", help="比较标准 STEP 与候选 STEP，输出几何、数量和位姿得分")
    scoring.add_argument("reference", type=Path)
    scoring.add_argument("candidate", type=Path)
    scoring.add_argument("--output", type=Path, required=True)
    for name in ("backup", "restore", "verify-workbench"):
        sub = subs.add_parser(
            name,
            help={
                "backup": "备份工作台与库存",
                "restore": "验签并恢复备份",
                "verify-workbench": "核对冻结快照的公私文件及审图报告",
            }[name],
        )
        sub.add_argument("--work-dir", type=Path, default=Path(".pipeline"))
        if name != "verify-workbench":
            sub.add_argument("--out", type=Path, required=True)
    for name, description in (
        ("run", "抓取并转换本批次的 STEP"),
        ("fetch", "只抓取"),
        ("convert", "只转换库存"),
        ("status", "查看库存和队列"),
        ("verify", "核验库存和图纸摘要"),
        ("export", "导出达到准入线的已审核图版"),
        ("archive", "归档原始库存以供修图和审计"),
    ):
        sub = subs.add_parser(name, help=description, description=description)
        sub.add_argument(
            "--work-dir", type=Path, default=Path(".pipeline"), help="状态和产物根目录，默认 .pipeline"
        )
        if name in {"run", "fetch", "convert"}:
            sub.add_argument("--retry-failed", action="store_true", help="允许重新处理失败或跳过的项")
            sub.add_argument(
                "--fill", action="store_true", help="按新增唯一模型数、成功出图数补足额度，直到候选用尽"
            )
        if name in {"run", "fetch"}:
            group = sub.add_mutually_exclusive_group()
            group.add_argument("--repo", help="GitHub OWNER/REPO，默认 FreeCAD/FreeCAD-library")
            group.add_argument("--local-file", type=Path, help="仅导入和转换一个本机 STEP/STP")
            group.add_argument("--local-dir", type=Path, help="递归扫描本地 STEP/STP")
            group.add_argument("--browser-url", help="浏览器采集的站点入口")
            sub.add_argument(
                "--keywords", default="", help="以逗号分隔的类目关键词，轮流采集，如 弹簧,法兰,齿轮"
            )
            sub.add_argument("--search", default="")
            sub.add_argument("--links-only", action="store_true", help="按可识别的 STEP 和翻页链接采集")
            sub.add_argument("--source-license", default="")
            sub.add_argument("--source-author", default="")
            sub.add_argument("--license-url", default="")
            sub.add_argument("--ref", default="HEAD", help="Git 提交、分支或标签，默认 HEAD")
            sub.add_argument("--prefix", help="仓库内目录或文件，传 / 扫描全库")
            sub.add_argument(
                "--fetch-count",
                "--fetch-limit",
                type=count,
                default=10,
                help="本次最多处理的来源文件数，默认 10，0 跳过",
            )
            sub.add_argument("--max-mib", type=positive, default=32, help="单文件上限 MiB，默认 32")
            sub.add_argument("--network-timeout", type=positive, default=20, help="每次网络读超时秒数")
            sub.add_argument("--retries", type=count, default=2, help="瞬时网络错误的额外重试次数")
        if name in {"run", "convert"}:
            sub.add_argument(
                "--convert-count",
                "--convert-limit",
                type=count,
                default=5,
                help="本次最多启动的不同模型数，默认 5，0 跳过",
            )
            sub.add_argument("--workers", type=positive, default=1, help="并行几何进程数，默认 1")
            sub.add_argument(
                "--part-timeout", type=positive, default=900 if ENGINE=="nx75" else 180,
                help="单件转换超时秒数，NX 7.5 默认 900，interX 默认 180"
            )
        if name == "status":
            sub.add_argument("--details", action="store_true", help="显示逐个模型、来源和失败原因")
        if name == "verify":
            sub.add_argument("--dataset", type=Path, help="核对已导出的数据集，无需库存")
        if name in {"export", "archive"}:
            sub.add_argument("--out", type=Path, required=True, help="新数据集目录")
            sub.add_argument("--sha", action="append", default=[], help="选取完整源件 SHA-256，可重复")
            if name == "export":
                sub.add_argument("--format", choices=("pdf", "png"), default="pdf", help="评测输入媒介")
            if name == "archive":
                sub.add_argument(
                    "--credits",
                    type=Path,
                    help="按 STEP SHA-256 关联署名与许可的 JSON，默认 data/attribution.json",
                )
    for command in subs.choices.values():
        command.add_argument("--engine", choices=list(ENGINES), default=ENGINE,
                             help="制图引擎，默认 NX 7.5，可用 CAD_DRAWING_ENGINE 或 --engine interx 指定旧引擎")
    return cli


HANDLED = (
    OSError,
    ValueError,
    RuntimeError,
    HTTPException,
    KeyError,
    sqlite3.Error,
    subprocess.SubprocessError,
)


def run_batch(db, root, args):
    run_id = uuid4().hex
    report = dict(
        run_id=run_id,
        started=now(),
        counting="success" if args.fill else "attempt",
        fetch_limit=getattr(args, "fetch_count", 0),
        convert_limit=getattr(args, "convert_count", 0),
        fetch=[],
        convert=[],
        errors=[],
    )
    args.target_sha = None
    sourced = args.command == "run" and (
        args.fetch_count or args.browser_url or args.local_dir or args.local_file or args.repo
    )
    report["scope"] = "source" if sourced or args.command == "fetch" else "inventory"
    if getattr(args, "browser_url", None):
        args.web_source = report["web_source"] = dict(
            url=args.browser_url, state="fetch_disabled", detail="本批次抓取数为 0"
        )
    for name, operation in (("fetch", batch.fetch), ("convert", batch.convert)):
        if report[name + "_limit"]:
            print(f"[stage] {name}", file=sys.stderr)
            try:
                if name == "convert" and sourced:
                    args.input_shas = list(dict.fromkeys(
                        item["sha"] for item in report["fetch"] if item.get("sha")
                    ))
                    if args.target_sha and args.target_sha not in args.input_shas:
                        args.input_shas.append(args.target_sha)
                    args.input_names = {item["sha"]: Path(item.get("filename") or item["path"]).stem
                                        for item in report["fetch"] if item.get("sha")}
                operation(db, root, args, report[name])
            except HANDLED as error:
                report["errors"].append({"stage": name, "detail": str(error)})
                if name == "fetch" and "web_source" in report:
                    args.web_source.update(state=getattr(error, "state", "source_unavailable"), detail=str(error))
    report["new_models"] = sum(item["new_model"] for item in report["fetch"])
    report["converted"] = sum(item["status"] == "converted" for item in report["convert"])
    from cad_pipeline.auto_review import review_batch

    converted = [item["sha"] for item in report["convert"] if item["status"] == "converted"]
    review_inputs = list(converted)
    if retries := getattr(args, "review_retries", set()):
        room = max(0, report["convert_limit"] - len(report["convert"]))
        acquired = dict.fromkeys(item["sha"] for item in report["fetch"]
                                 if item.get("sha") in retries and item["sha"] not in converted
                                 and item.get("status") in {"reused", "fetched", "duplicate"})
        review_inputs.extend(list(acquired)[:room])
    if review_inputs:
        print("[stage] review", file=sys.stderr)
    report["reviews"] = review_batch(root, review_inputs, getattr(args, "workers", 1))
    report["remaining"] = dict(
        fetch=report["fetch_limit"] - (report["new_models"] if args.fill else len(report["fetch"])),
        convert=report["convert_limit"] - (report["converted"] if args.fill else len(report["convert"])),
    )
    report["finished"] = now()
    atomic_json(root / "runs" / f"{run_id}.json", report)
    atomic_json(root / "catalog.json", catalog(db))
    result = {name: dict(Counter(item["status"] for item in report[name])) for name in ("fetch", "convert")}
    result.update(
        new_models=report["new_models"],
        converted=report["converted"],
        reviews=dict(Counter(r["state"] for r in report["reviews"])),
        remaining=report["remaining"],
        report=str(root / "runs" / f"{run_id}.json"),
        errors=report["errors"],
    )
    if getattr(args, "local_file", None):
        result["model_sha256"] = args.target_sha
    if "web_source" in report:
        result["web_source"] = report["web_source"]
    failed = (
        report["errors"]
        or result["fetch"].get("deferred")
        or any(result[name].get("failed") for name in ("fetch", "convert"))
    )
    if getattr(args, "local_file", None) and not args.target_sha:
        failed = True
    return result, int(bool(failed))


def main(argv=None):
    args = parser().parse_args(argv)
    if args.engine != ENGINE:
        # Each process retains one immutable recipe, including workbench subprocesses.
        return subprocess.call([sys.executable, __file__, *(sys.argv[1:] if argv is None else argv)],
                               env=dict(os.environ, CAD_DRAWING_ENGINE=args.engine))
    root = getattr(args, "work_dir", Path(".pipeline")).resolve()
    try:
        if args.command == "score-step":
            from cad_pipeline.step_score import score

            result = score(args.reference, args.candidate)
            atomic_json(args.output, result)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "serve":
            import uvicorn
            from cad_pipeline.workbench.api import create_app

            uvicorn.run(create_app(root), host="127.0.0.1", port=args.port)
            return 0
        if args.command == "scheduled-run":
            from cad_pipeline.workbench.library import Library
            from cad_pipeline.workbench.schedules import execute

            result = execute(Library(root), args.id)
            code = int(result["state"] != "completed")
        elif args.command == "review":
            from cad_pipeline.auto_review import review_batch

            with closing(connect(root, read_only=True)) as db:
                stock = [m["sha"] for m in catalog(db)["models"] if m["status"] == "converted"]
            if set(args.sha) - set(stock):
                raise ValueError("请求的模型尚未成功转换")
            results = review_batch(root, args.sha or stock, args.workers)
            result = dict(outcomes=dict(Counter(r["state"] for r in results)), reviews=results)
            code = int(any(state in result["outcomes"] for state in ("needs_revision", "needs_input", "pending")))
        elif args.command in {"backup", "restore", "verify-workbench"}:
            from cad_pipeline.workbench import maintenance
            from cad_pipeline.workbench.library import Library

            if args.command == "verify-workbench":
                result = maintenance.verify(Library(root))
            else:
                result = maintenance.checkpoint(root, args.out, restore=args.command == "restore")
            code = int(bool(result["issues"]))
        elif args.command == "verify" and args.dataset is not None:
            result = batch.verify_dataset(args.dataset)
            code = int(bool(result["issues"]))
        elif args.command in {"status", "verify", "export", "archive"}:
            if not (root / "catalog.sqlite").is_file():
                raise ValueError(f"未找到库存 {root}，请先运行 fetch 或 run")
            with closing(connect(root, read_only=True)) as db:
                if args.command == "status":
                    items = catalog(db)
                    result = (
                        items
                        if args.details
                        else dict(
                            models=dict(Counter(m["status"] for m in items["models"])),
                            sources=dict(Counter(s["status"] for s in items["sources"])),
                        )
                    )
                    code = 0
                elif args.command == "verify":
                    result = batch.verify(db, root)
                    code = int(bool(result["issues"]))
                else:
                    if args.command == "archive":
                        result = batch.export_dataset(db, root, args.out, args.sha, args.credits)
                    else:
                        from cad_pipeline.workbench.library import Library
                        from cad_pipeline.workbench.packs import export_approved

                        result = export_approved(Library(root), args.out, args.sha, args.format)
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
