"""Independent cylindrical measurements for incomplete single-part drawings."""

from case_tools.nx75_demo.bore_schedule import schedule

import pymupdf

from .library import read


def measured(rev):
    return schedule(
        read(rev.upstream_asset("step.json")), read(rev.upstream_asset("quiddity.json"))
    )


def pdf(rev):
    rows = measured(rev)
    if not rows:
        raise KeyError("没有可独立复核的完整圆柱段")
    step = read(rev.upstream_asset("step.json"))
    holes = len(read(rev.upstream_asset("quiddity.json"))["solids"][0]["holes"])
    origin = "  /  ".join(f"{round(v, 3) or 0:g}" for v in step["bbox_mm"][:3])
    font = pymupdf.Font("cjk")
    count = (len(rows) + 21) // 22
    with pymupdf.open() as doc:
        for i in range(count):
            page = doc.new_page(width=595.276, height=841.89)
            writer = pymupdf.TextWriter(page.rect)

            def put(x, y, text, size=10, writer=writer):
                if x + font.text_length(text, fontsize=size) > 562:
                    raise ValueError("孔位坐标超出表格")
                writer.append((x, y), text, font=font, fontsize=size)

            page.draw_rect((26, 26, 569, 816), color=(0.12, 0.19, 0.25))
            put(40, 62, "孔位复核表", 19)
            put(386, 61, "局部几何审阅    禁止直接投产", 11)
            put(
                40,
                91,
                f"图版 {rev.version}    {rev.name[:25]}    原图 {rev.sha[:12]}    单位 mm",
            )
            put(40, 115, "沿用 STEP 坐标轴，表内坐标从包围盒最小角起算。")
            put(40, 134, "起算点在 STEP 中的 X / Y / Z 坐标    " + origin, 9)
            put(
                40,
                155,
                f"已核对 {len(rows)} / {holes} 处候选孔。坐标指首段圆柱入口的轴心，正负号表示钻入方向。",
                9,
            )
            xs = (40, 77, 124, 192, 260, 328, 441)
            for x, title in zip(
                xs,
                ("序号", "方向", "X", "Y", "Z", "首段  直径 × 深", "次段  直径 × 深"),
                strict=True,
            ):
                put(x, 187, title)
            page.draw_line((39, 195), (556, 195), width=0.7)
            for j, row in enumerate(rows[i * 22 : (i + 1) * 22]):
                y = 215 + j * 24
                values = [
                    str(i * 22 + j + 1),
                    row["axis"],
                    *[f"{v:.3f}".rstrip("0").rstrip(".") for v in row["start"]],
                    *[f"{d:.10g} × {length:.10g}" for d, length in row["stages"]],
                ]
                for x, v in zip(xs, values):
                    put(x, y, v)
                page.draw_line(
                    (39, y + 7), (556, y + 7), width=0.35, color=(0.65, 0.72, 0.76)
                )
            put(
                40,
                761,
                "各段深度分别计算，不含入口倒角、锥面或钻尖。通盲、螺纹、配合和加工基准另行复核。",
                9,
            )
            put(40, 788, "附后为 NX 原图。仅列两套测量结果一致的圆柱段。", 9)
            put(467, 788, f"附表  {i + 1} / {count}", 9)
            writer.write_text(page, color=(0.06, 0.14, 0.19))
        with pymupdf.open(rev.upstream_asset("drawing.pdf")) as drawing:
            doc.insert_pdf(drawing)
        return doc.tobytes(deflate=True, garbage=4)
