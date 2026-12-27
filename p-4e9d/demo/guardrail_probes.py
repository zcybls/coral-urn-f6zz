"""Twelve independent offline controls. Each rejection must report the intended reason."""
import sys
sys.dont_write_bytecode = True

from copy import deepcopy
from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from smoke_demo import example

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import assemble_briefing as talk
import empirical_bars as bars
import paper_intake as intake
import source_trace as trace


def check(condition, detail):
    if not condition:
        raise AssertionError(detail)


def rejects(call, reason):
    try:
        call()
    except ValueError as error:
        check(reason in str(error), f"expected {reason!r}, got {error!s}")
    else:
        raise AssertionError(f"accepted invalid evidence ({reason})")


def sample(root, quote, assertion="The comparison separates the two treatments"):
    plan = example()
    section = plan["sections"][0]
    for key in ("plot", "computed"):
        del section[key]
    section["support"].update(quote=quote, attribution="Study authors")
    section.update(assertion=assertion, beats=["Read the reported endpoints in context"])
    (root / "paper.txt").write_text("Study design.\f" + quote, encoding="utf-8")
    return plan, section


def validate(root, plan):
    proofs, _, _, seconds = talk.plan_talk(plan, root, root)
    check(len(proofs) == 1 and sum(seconds) == 60, "unexpected page count or timing")
    return proofs[0]


def valid_control(root):
    quote = "Compared with Chen et al. and Wu et al., our method achieved 91.4% in Fig. 1."
    plan, part = sample(root, quote, "Our method reached 91.4% in Fig. 1.")
    part["speech"]["explain"] = "Read Fig. 1. Compare the result with both published baselines."
    part["beats"] = ["Table 1 and Slide 3 provide context", "Review 2 groups in 3 steps",
                     "In 2024 the reference changed", "Allow 30 s for questions"]
    check(validate(root, plan)["anchor_status"] == "verified", "control anchor")


def scoped_limit(root):
    plan, part = sample(root, "光学涂层显著提高转换效率，但超过 50 mL 放大尚未测试。", "光学涂层显著提高转换效率")
    part["speech"] = "这项结果只涉及转换效率。超过 50 mL 放大尚未测试。接下来讨论测量条件。"
    validate(root, plan)


def false_quote(root):
    plan, part = sample(root, "Only optical response was recorded.")
    validate(root, plan)
    part["support"]["quote"] = "Long term deployment has been independently certified."
    rejects(lambda: validate(root, plan), "Quote is not present on the cited physical page")


def wrong_page(root):
    plan, part = sample(root, "The reference spectrum was stable.")
    validate(root, plan)
    part["support"]["page"] = 1
    rejects(lambda: validate(root, plan), "Quote is not present on the cited physical page")


def changed_measurement(root):
    for actual, altered in (("45 min", "45 h"), ("4.5 t/ha", "4.5 kg/ha"),
                            ("8 g/L", "8 mg/L"), ("8 g/L", "9 g/L")):
        plan, _ = sample(root, "The recorded endpoint was " + actual + ".")
        validate(root, plan)
        for key in ("assertion", "beats", "speech"):
            trial = deepcopy(plan)
            claim = "The endpoint reached " + altered
            trial["sections"][0][key] = [claim] if key == "beats" else claim
            rejects(lambda: validate(root, trial), "unsupported unit" if actual[0] == altered[0] else "unsupported numeric")


def switched_groups(root):
    for a, b, quote, claim in (
        ("新方法", "传统热解", "新方法为 81%，传统热解为 62%。", "新方法为 62%"),
        ("Solvent-assisted", "Conventional pyrolysis",
         "Solvent-assisted yielded 81% and Conventional pyrolysis yielded 62%.", "Solvent-assisted yielded 62%"),
        ("Active", "Control", "Active reached 81% and Control reached 62%.", "Control reached 81%"),
    ):
        plan, part = sample(root, quote)
        validate(root, plan)
        for key in ("assertion", "beats", "speech"):
            trial = deepcopy(plan)
            trial["sections"][0][key] = [claim] if key == "beats" else claim
            rejects(lambda: validate(root, trial), "wrong category")
        part["plot"] = dict(legend="回收率", unit="%", categories=[a, b], values=[81, 62])
        validate(root, plan)
        part["plot"]["values"].reverse()
        rejects(lambda: validate(root, plan), "does not match category")
        del part["plot"]
        part["table"] = dict(headers=["Treatment", "Recovery (%)"], rows=[[a, 81], [b, 62]])
        validate(root, plan)
        part["table"]["rows"] = [[a, 62], [b, 81]]
        rejects(lambda: validate(root, plan), "does not match category")


def reversed_conclusions(root):
    for source, claim in (
        ("本方法显著提高效率，但超过 50 mL 放大尚未测试。", "超过 50 mL 放大已完成验证"),
        ("单器件的转换效率为 19%。", "平均转换效率为 19%"),
        ("单批次产率为 86%。", "平均产率为 86%"),
        ("The yield difference was not significant.", "Yield increased significantly"),
        ("Field stability remains to be tested.", "Field stability was verified"),
    ):
        plan, part = sample(root, source)
        validate(root, plan)
        part["assertion"] = claim
        rejects(lambda: validate(root, plan), "reverses a source limitation")


def calculations(root):
    quote = "Control measured 60% and Active measured 75%."
    plan, part = sample(root, quote)
    for unit in ("percentage points", "个百分点"):
        part["assertion"] = "The absolute gain was 15 " + unit
        part["computed"] = dict(value=15, unit=unit, formula="end - start",
                                inputs={"end": 75, "start": dict(value=60, unit="%", file="paper.txt",
                                                                page=2, quote=quote)})
        part["computed_claims"] = [dict(value=25, unit="%", places=1, formula="round((75 - 60) / 60 * 100, 1)")]
        part["beats"] = ["The relative increase was 25%"]
        records = validate(root, plan)["computed_claims"]
        check(len(records) == 2 and all(Decimal(c["recomputed"]) == Decimal(c["value"]) and
              len(c["operand_evidence"]) >= 2 for c in records), "missing recalculation evidence")


def false_calculations(root):
    plan, part = sample(root, "Control measured 60% and Active measured 75%.", "The gain was 15 percentage points")
    part["computed"] = dict(formula="end - start", inputs=dict(end=75, start=60), value=15, unit="percentage points")
    validate(root, plan)
    for start, result, title, reason in (
        (60, 14, "The gain was 14 percentage points", "disagrees with formula"),
        (55, 20, "The gain was 20 percentage points", "operand missing"),
        (60, 15, "Performance doubled with a gain of 15 percentage points", "does not justify a doubled claim"),
    ):
        part["computed"].update(inputs=dict(start=start, end=75), value=result)
        part["assertion"] = title
        rejects(lambda: validate(root, plan), reason)


def authoring_errors(root):
    plan, part = sample(root, "Chen et al. reported a baseline titer of 6.4 g/L.", "Chen et al. reported 6.4 g/L")
    part["support"].update(kind="prior", attribution="Chen et al.")
    validate(root, plan)
    for mode, reason in (("prior", "lacks attribution"), ("id", "internal identifier"),
                         ("read", "repeat the slide"), ("limit", "Too many slides")):
        trial = deepcopy(plan)
        if mode == "prior":
            trial["sections"][0]["assertion"] = "The baseline reached 6.4 g/L"
        elif mode == "id":
            trial["opening"]["credit"] = trial["case_id"]
        elif mode == "read":
            trial["opening"]["speech"] = trial["opening"]["subject"]
        else:
            trial["constraints"] = dict(max_slides=1, duration_seconds=60)
        rejects(lambda: validate(root, trial), reason)


def replace_member(blob, member, transform):
    out = BytesIO()
    with ZipFile(BytesIO(blob)) as source, ZipFile(out, "w") as target:
        check(member in source.namelist(), "missing archive member")
        for item in source.infolist():
            content = source.read(item)
            target.writestr(item, transform(content) if item.filename == member else content)
    return out.getvalue()


def native_data(root):
    pdf = root / "vector.pdf"
    with trace.pdf_engine.open() as document:
        page = document.new_page(width=360, height=260)
        page.draw_rect((40, 35, 320, 185), width=2)
        page.draw_line((55, 168), (305, 53), width=3)
        page.insert_text((42, 202), "Fig. 1. Vector response")
        document.save(str(pdf))
    candidate = intake.page_index(pdf)[0]["figure_candidates"][0]
    check(candidate["caption"].startswith("Fig. 1"), "figure caption")
    for n, region in enumerate((candidate["region"], None)):
        target = root / f"panel-{n}.png"
        meta = trace.capture_figure(pdf, target, region=region)
        with trace.Image.open(target) as image:
            check(meta["dpi"] == 300 and abs(image.info["dpi"][0]-300) < .1, "crop sampling")
    deck = talk.Presentation()
    box = [32, 60, 540, 300]
    plot = dict(type="line", categories=["F07", "F08"], unit="g/L", series=[
        dict(legend="Control", values=[12, 14]), dict(legend="Active", values=[16, 19])])
    plan, part = sample(root, "Control: F07 12 g/L and F08 14 g/L. Active: F07 16 g/L and F08 19 g/L.")
    part["plot"] = plot
    validate(root, plan)
    bars.draw_bars(deck.slides.add_slide(deck.slide_layouts[6]), box, plot)
    table = dict(headers=["Strain", "Titer (g/L)"], rows=[["F07", "12"], ["F08", "14"]])
    bars.draw_table(deck.slides.add_slide(deck.slide_layouts[6]), box, table, "FFFFFF", 1, 0)
    path = root / "native.pptx"
    deck.save(str(path))
    workbook = bars.audit_bars(path, {1: plot})[0]["workbook"]
    reopened = talk.Presentation(str(path))
    bars.audit_table(reopened.slides[1], table)

    def corrupt(data):
        xml = ET.fromstring(data)
        xml.find(".//{*}c[@r='C3']/{*}v").text = "99"
        return ET.tostring(xml, encoding="utf-8")

    path.write_bytes(replace_member(path.read_bytes(), workbook,
                     lambda blob: replace_member(blob, "xl/worksheets/sheet1.xml", corrupt)))
    rejects(lambda: bars.audit_bars(path, {1: plot}), "Worksheet observations")
    next(shape for shape in reopened.slides[1].shapes if shape.has_table).table.cell(1, 1).text = "99"
    reopened.save(str(path))
    rejects(lambda: bars.audit_table(talk.Presentation(str(path)).slides[1], table), "Table contents changed")


def decorated_template(path):
    """A real PPTX with a gradient master and two static, inherited decoration bands."""
    deck = talk.Presentation()
    sample_slide = deck.slides.add_slide(deck.slide_layouts[6])
    sample_slide.background.fill.gradient()
    master = deck.slide_master._element.find("./{*}cSld")
    master.replace(master.find("{*}bg"), deepcopy(sample_slide._element.find("./{*}cSld/{*}bg")))
    tree = master.find("{*}spTree")
    for offset in (0, .92):
        band = sample_slide.shapes.add_shape(talk.MSO_SHAPE.RECTANGLE, 0, int(offset*deck.slide_height),
                                             deck.slide_width, int(.08*deck.slide_height))
        band.fill.solid()
        band.fill.fore_color.rgb = talk.to_rgb("143752")
        band._element.find(".//{*}cNvPr").set("id", str(700+int(offset*100)))
        tree.append(deepcopy(band._element))
    node = deck.slides._sldIdLst[0]
    deck.part.drop_rel(node.rId)
    deck.slides._sldIdLst.remove(node)
    deck.save(str(path))


def template_contract(root):
    inbox, work, out = (root / folder for folder in ("input", "work", "out"))
    inbox.mkdir()
    work.mkdir()
    template = inbox / "seminar.pptx"
    decorated_template(template)
    design = intake.inspect_template(template)
    check(design["safe_region"][1] > .08 and design["safe_region"][3] < .92, "master safety zone")
    job = example()
    job.update(template=template.name, output_contract={"required": ["audience_note"],
               "properties": {"audience_note": {"type": "string"}}, "required_files": ["汇报.pptx"]})
    job["opening"].update(subject="菌株滴度变化", credit="发酵研究讨论班",
                          speech="先明确测量终点。比较限于文中的批次。接下来观察变化方向。")
    part = job["sections"][0]
    part.update(assertion="两株的滴度变化相差 2.0 g/L", beats=["两组变化方向相反"],
                speech="请沿零线比较方向。原文未报告误差范围。最后回到比较的限制。")
    part["plot"]["legend"] = "滴度变化"
    part["support"]["attribution"] = "批次研究"
    talk.output_text(inbox / "case.json", job)
    (inbox / "task.md").write_text("面向研究生，使用中文进行学术汇报，最多 3 页。", encoding="utf-8")
    (inbox / "paper.txt").write_text("Methods.\f" + part["support"]["quote"], encoding="utf-8")
    cmd = [sys.executable, "-B", str(SCRIPTS / "assemble_briefing.py"), "--inbox", str(inbox),
           "--bench", str(work), "--release", str(out)]

    def run(code, *args):
        result = subprocess.run(cmd + list(args), capture_output=True, timeout=350)
        check(result.returncode == code, result.stderr.decode("utf-8", "replace"))

    run(2)
    receipt = talk.load_spec(out / "result.json")
    check(receipt["output_contract_check"]["needs_agent_mapping"] == ["audience_note"], "unresolved fields")
    talk.output_text(work / "values.json", {"audience_note": "研究生"})
    run(0, "--finalize-values", "values.json")
    run(0, "--verify")
    receipt = talk.load_spec(out / "result.json")
    check(receipt["contract_valid"] and receipt["audience_note"] == "研究生", "typed finalization")
    path = out / "汇报.pptx"
    with ZipFile(template) as book:
        intake.audit_design(path, intake.frozen_parts(book))
    saved = talk.Presentation(str(path))
    for index, slide in enumerate(saved.slides):
        check(slide._element.find("./{*}cSld/{*}bg") is None, "inherited gradient was covered")
        check(any(s.name.startswith("Reading panel") for s in slide.shapes), "no contrast panel")
        selected = design["cover_layout" if index == 0 else "content_layout"]
        layout = design["layout_info"][selected]
        check(str(slide.slide_layout.part.partname).lstrip("/") == layout["part"], "wrong layout")
        left, top, right, bottom = layout["safe_region"]
        for shape in slide.shapes:
            check(left*saved.slide_width-2 <= shape.left and top*saved.slide_height-2 <= shape.top and
                  shape.left+shape.width <= right*saved.slide_width+2 and
                  shape.top+shape.height <= bottom*saved.slide_height+2, "shape touches reserved decoration")
    check(talk.audit_contrast(saved)["minimum"] >= 4.5, "low contrast")
    text = " ".join(shape.text for shape in saved.slides[1].shapes if shape.has_text_frame)
    check("[实测证据]" in text and "第 2 页" in text, "Chinese evidence or footer")
    notes = saved.slides[1].notes_slide.notes_text_frame.text
    check(all(label in notes for label in ("时长", "解读", "适用边界", "过渡衔接", "来源")), "Chinese notes")


PROBES = (
    ("citations, Fig. 1 and two-sentence narration", valid_control),
    ("main finding beside an untested scale-up", scoped_limit),
    ("invented nonnumeric quotation", false_quote),
    ("genuine quotation on the wrong physical page", wrong_page),
    ("changed measurements and units in titles, beats and speech", changed_measurement),
    ("group swaps in bilingual prose, native charts and tables", switched_groups),
    ("reversed scope, significance and single-sample claims", reversed_conclusions),
    ("percentage points and rounded relative gain with provenance", calculations),
    ("wrong arithmetic, invented baseline and exaggerated doubling", false_calculations),
    ("prior attribution, cover ID, copied speech and slide budget", authoring_errors),
    ("300 DPI vector crops, edited workbook and edited three-rule table", native_data),
    ("template safety, Chinese labels and --finalize-values verification", template_contract),
)


def main():
    root = Path(tempfile.gettempdir()).resolve() / ("ferm_" + secrets.token_hex(6))
    root.mkdir()
    passed = 0
    try:
        for number, (title, probe) in enumerate(PROBES, 1):
            case = root / str(number)
            case.mkdir()
            try:
                probe(case)
            except Exception as error:
                print(f"FAIL {number:02d} {title} ({type(error).__name__}: {error})")
            else:
                passed += 1
                print(f"PASS {number:02d} {title}")
    finally:
        shutil.rmtree(root)
    print(f"GUARDRAIL PROBES: {passed}/{len(PROBES)} passed")
    return 0 if passed == len(PROBES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
