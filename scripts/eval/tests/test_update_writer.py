"""D.2 #27 compares actual Writer round trips, page pixels and scored format items."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile
import unittest

from scripts.eval.expect import build_expected
from scripts.eval.fixtures.synthetic import make_fixture as fixture
from scripts.eval.scorers.update import align, changes, docx_format, docx_model


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Writer:
    def __init__(self, work):
        distro = os.environ.get("BB_EVAL_RENDER_WSL") if os.name == "nt" else None
        self.prefix = []
        self.local = work
        if distro:
            wsl = shutil.which("wsl.exe")
            if not wsl:
                raise RuntimeError("D.2 #27 requires wsl.exe for BB_EVAL_RENDER_WSL.")
            self.prefix = [wsl, "-d", distro, "--exec"]
            try:
                translated = subprocess.check_output([*self.prefix, "wslpath", "-u", str(work)],
                                                     text=True, encoding="utf-8", timeout=30)
            except (OSError, subprocess.SubprocessError) as exc:
                raise RuntimeError("D.2 #27 could not access the requested BB_EVAL_RENDER_WSL distribution.") from exc
            self.root = PurePosixPath(translated.strip())
            self.writer, self.poppler = "libreoffice", "pdftoppm"
        else:
            self.root = work
            self.writer = shutil.which("libreoffice") or shutil.which("soffice")
            self.poppler = shutil.which("pdftoppm")
        if not self.writer or not self.poppler:
            raise RuntimeError("D.2 #27 requires LibreOffice Writer and Poppler pdftoppm on PATH "
                               "or a Windows BB_EVAL_RENDER_WSL distribution containing both.")
        values = {"TMPDIR": str(self.root), "TMP": str(self.root), "TEMP": str(self.root),
                  "LC_ALL": "C", "SAL_USE_VCLPLUGIN": "svp"}
        self.env = os.environ if distro else {**os.environ, **values}
        if distro:
            self.prefix += ["env", *(f"{key}={value}" for key, value in values.items())]
        try:
            self.version = self.run([self.writer, "--version"]).decode("utf-8").strip()
            self.run([self.poppler, "-v"])
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError("D.2 #27 could not run LibreOffice Writer and Poppler pdftoppm. "
                               "Install libreoffice-writer, fonts-noto-cjk and poppler-utils.") from exc

    def run(self, args):
        return subprocess.run([*self.prefix, *map(str, args)], env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=180, check=True).stdout

    def convert(self, inputs, folder, export):
        (self.local / folder).mkdir()
        self.run([self.writer, "-env:UserInstallation=" + (self.root / "writer-profile").as_uri(),
                  "--headless", "--norestore", "--convert-to", export, "--outdir", self.root / folder,
                  *(self.root / path for path in inputs)])

    def raster_hashes(self, folder, stem):
        prefix = self.root / folder / stem
        self.run([self.poppler, "-r", "72", "-gray", prefix.with_suffix(".pdf"), prefix])
        pages = sorted((self.local / folder).glob(stem + "-*.pgm"),
                       key=lambda p: int(p.stem.rsplit("-", 1)[1]))
        if not pages:
            raise AssertionError("Poppler did not produce any synthetic page rasters.")
        return [_digest(path) for path in pages]


def _score_formats(source, saved, workbook, metrics):
    baseline = docx_model.read_docx(source)
    target = {"stock": fixture.TARGET_CUTOFF, "flow": {"start": "2026-01-01", "end": fixture.TARGET_CUTOFF}}
    context = {"target": target, "glossary_terms": baseline["glossary_terms"], "metrics": metrics}
    sources = {"historical_sha256": _digest(source), "gold_sha256": _digest(source),
               "financial_sha256": [_digest(workbook)]}
    expected, _ = build_expected.make_expected(
        "upd-synthetic-format", sources, target, align.compare_documents(baseline, baseline, **context),
        source_index=None, format_equal=docx_format.equivalent, freeze=True,
    )
    actual = align.compare_documents(baseline, docx_model.read_docx(saved), **context)
    scored = changes.evaluate_changes(expected, actual)
    required = {r["id"] for r in expected["items"] if r["dimension"] == "format"}
    rows = [r for r in scored if r["dimension"] == "format"]
    retained = {r["id"] for r in rows if r["state"] == "retained"}
    return {"total": len(required), "retained": len(required & retained), "scored": len(rows),
            "unexpected": len({r["id"] for r in rows} - required), "pass": bool(required) and retained == required
            and len(rows) == len(required)}


def roundtrip_results(work):
    work = Path(work).resolve()
    files = fixture.make_fixture(work / "inputs")
    metrics = json.loads((build_expected.EVAL_DIR / "core/metric-set-core-27-v1.json").read_bytes())["metrics"]
    names = ("historical.docx", "gold.docx")
    originals = {name: _digest(files[name]) for name in names}
    renderer = Writer(work)
    renderer.convert([Path("inputs") / n for n in names], "saved", "docx:Office Open XML Text")
    renderer.convert([Path("inputs") / n for n in names], "before", "pdf:writer_pdf_Export")
    renderer.convert([Path("saved") / n for n in names], "after", "pdf:writer_pdf_Export")
    result = []
    for name in names:
        saved = work / "saved" / name
        if not saved.is_file() or originals[name] == _digest(saved):
            raise AssertionError("Writer must produce a distinct OOXML package for each input.")
        scores = _score_formats(files[name], saved, files["financial.xlsx"], metrics)
        a = renderer.raster_hashes("before", Path(name).stem)
        b = renderer.raster_hashes("after", Path(name).stem)
        result.append({**scores, "reference_pages": len(a), "output_pages": len(b),
                       "identical_rasters": sum(x == y for x, y in zip(a, b)), "same_render": a == b,
                       "source_unchanged": _digest(files[name]) == originals[name]})
    return {"writer": renderer.version, "d2_27": result}


class WriterRoundtripTest(unittest.TestCase):
    def test_d2_27_visually_identical_resaves_retain_every_frozen_format(self):
        with tempfile.TemporaryDirectory(prefix="bb-eval-synthetic-writer-") as work:
            outcome = roundtrip_results(work)
        self.assertIn("LibreOffice", outcome["writer"])
        self.assertEqual(len(outcome["d2_27"]), 2)
        for result in outcome["d2_27"]:
            with self.subTest(format_items=result["total"]):
                self.assertTrue(result["source_unchanged"])
                self.assertTrue(result["same_render"], result)
                self.assertTrue(result["pass"], result)
        print("D.2 #27", json.dumps(outcome, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    unittest.main()
