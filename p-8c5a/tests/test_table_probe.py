import sys; sys.dont_write_bytecode = True

import codecs
import json
from pathlib import Path
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    from table_probe import decode_table
except ImportError:
    raise
finally:
    sys.path.pop(0)


class AssayTableProbe(unittest.TestCase):
    def setUp(self):
        workspace_root = workspace(self)
        self.file = workspace_root / "fermentation.txt"

    def probe(self, raw, **options):
        self.file.write_bytes(raw)
        try:
            return decode_table(self.file, **options)
        finally:
            self.assertEqual(self.file.read_bytes(), raw)

    def test_signed_utf8_quoted_fields_and_local_repairs(self):
        body = '" strain ",titer,note\r\n"０００７",０．０,"CO₂, µm and μm"\r\nF\ufeff0\u200b9,ＮＤ,３７ °C\r\n'
        data = self.probe(codecs.BOM_UTF8 + body.encode("utf-8"))
        self.assertEqual(data["headers"], ["strain", "titer", "note"])
        self.assertEqual(data["rows"], [["0007", "0.0", "CO₂, µm and μm"], ["F09", "ND", "37 °C"]])
        info = data["profile"]
        self.assertEqual(info["encoding"], "utf-8")
        self.assertEqual(info["delimiter"], ",")
        self.assertTrue(info["bom"])
        self.assertEqual(info["repair_counts"], dict(bom=2, zero_width_space=1, header_padding=1,
                                                    fullwidth_ascii=4))
        first = [entry for entry in data["repairs"] if entry["row"] == 0]
        self.assertEqual(first[0], dict(row=0, column=1, reason="bom", before="\ufeff strain ",
                                       after=" strain "))
        self.assertEqual(first[1]["before"], first[0]["after"])
        self.assertEqual(first[1]["after"], "strain")
        self.assertEqual([r["column"] for r in data["repairs"] if r["reason"] == "zero_width_space"], [1])

    def test_mojibake_is_reversible_and_field_local(self):
        original = "μm ± 0.005 g/L, CO₂"
        damaged = original.encode("utf-8").decode("cp1252")
        second = "\u83cc\u682a".encode("utf-8").decode("latin-1")
        body = f'ï»¿"strain";units;note\n{second};"{damaged}";ΔKm and Vmax\n'
        data = self.probe(body.encode("utf-8"))
        self.assertEqual(data["headers"], ["strain", "units", "note"])
        self.assertEqual(data["rows"], [["\u83cc\u682a", original, "ΔKm and Vmax"]])
        self.assertEqual(data["profile"]["repair_counts"], dict(mojibake=3, bom=1))
        self.assertIn(dict(row=1, column=2, reason="mojibake", before=damaged, after=original),
                      data["repairs"])

    def test_double_encoded_uncertainty_and_ordinary_scientific_unicode(self):
        bad = "±".encode().decode("cp1252").encode().decode("cp1252")
        data = self.probe(f"run|activity|unit\n0008|1.80 {bad} 0.20|μmol·L⁻¹\n".encode())
        self.assertEqual(data["rows"], [["0008", "1.80 ± 0.20", "μmol·L⁻¹"]])
        self.assertEqual([r["reason"] for r in data["repairs"]], ["mojibake", "mojibake"])

    def test_utf16_and_utf32_byte_order(self):
        body = "strain\tOD600\nF07\t0.420\nF08\t0.515\n"
        for encoding, signature in (("utf-16-le", codecs.BOM_UTF16_LE), ("utf-16-be", codecs.BOM_UTF16_BE),
                                    ("utf-32-le", codecs.BOM_UTF32_LE), ("utf-32-be", codecs.BOM_UTF32_BE)):
            with self.subTest(encoding=encoding):
                data = self.probe(signature + body.encode(encoding))
                self.assertEqual(data["profile"]["encoding"], encoding)
                self.assertEqual(data["profile"]["encoding_route"], "signature")
                self.assertEqual(data["rows"][0], ["F07", "0.420"])
                if encoding.startswith("utf-16"):
                    unsigned = self.probe(body.encode(encoding))
                    self.assertEqual(unsigned["profile"]["encoding_route"], "byte_lanes")
                    self.assertEqual(unsigned["rows"], data["rows"])

    def test_legacy_encodings_and_documented_override(self):
        body = "\u83cc\u682a,\u53d1\u9175\u6279\u6b21,\u7ec8\u70b9\u6d53\u5ea6\n\u83cc\u682a\u4e03,００１,0.725\n"
        data = self.probe(body.encode("gb18030"))
        self.assertEqual(data["profile"]["encoding"], "gb18030")
        self.assertEqual(data["rows"], [["\u83cc\u682a\u4e03", "001", "0.725"]])
        western = "strain;measurement;unit\nF07;3.3 ± 0.2;g/L\n".encode("cp1252")
        guessed = self.probe(western)
        self.assertEqual(guessed["profile"]["encoding"], "cp1252")
        explicit = self.probe(western, encoding="windows-1252", delimiter=";")
        self.assertEqual(explicit["rows"], [["F07", "3.3 ± 0.2", "g/L"]])
        self.assertEqual(explicit["profile"]["encoding_route"], "explicit")
        self.assertEqual(explicit["profile"]["delimiter_route"], "explicit")

    def test_ambiguity_in_a_legacy_degree_sign_is_disclosed(self):
        data = self.probe("strain,temperature\nF07,37 °C\n".encode("cp1252"))
        self.assertEqual(data["rows"][0][1], "37 °C")
        self.assertTrue(data["profile"]["warnings"])
        forced = self.probe(self.file.read_bytes(), encoding="cp1252")
        self.assertEqual(forced["profile"]["warnings"], [])

    def test_multiline_quotes_and_all_inconsistent_widths_are_retained(self):
        source = ('strain;value;note\n"F07";2,45;"lag, log\nand ""stationary"""\n'
                  'F08;NA\n\nF09;0;OD600;extra\nF10;ND;K\u200bm\n')
        data = self.probe(source.encode())
        self.assertEqual(data["profile"]["delimiter"], ";")
        self.assertEqual(data["profile"]["malformed_rows"], [2, 3, 4])
        self.assertEqual(data["profile"]["row_count"], 5)
        self.assertEqual(data["rows"][0], ["F07", "2,45", 'lag, log\nand "stationary"'])
        self.assertEqual(data["rows"][2], [])
        self.assertEqual(len(data["rows"][3]), 4)
        self.assertEqual(data["repairs"][0]["row"], 5)
        self.assertEqual(data["repairs"][0]["column"], 3)

    def test_no_silent_delimiter_guess_on_compatible_channels(self):
        raw = b"strain,batch|titer\nF07,B3|9.89\nF04,B4|5.31\n"
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            self.probe(raw)
        data = self.probe(raw, delimiter="|")
        self.assertEqual(data["headers"], ["strain,batch", "titer"])
        self.assertEqual(data["rows"][0][1], "9.89")

    def test_fullwidth_separator_only_when_no_ascii_separator_matches(self):
        data = self.probe("strain，titer\n００１，０．５０\n".encode())
        self.assertEqual(data["profile"]["delimiter_route"], "fullwidth_separator")
        self.assertEqual(data["rows"], [["001", "0.50"]])
        notes = self.probe("strain,notes\n００１,lag，log\n".encode())
        self.assertEqual(notes["rows"], [["001", "lag,log"]])

    def test_repaired_headers_cannot_merge_columns(self):
        for first in ("strain,ｓｔｒａｉｎ", "OD600,OD\u200b600", "Km, Km ", "titer,"):
            with self.assertRaises(ValueError, msg=first):
                self.probe((first + "\n1,2\n").encode())

    def test_reject_undecodable_and_malformed_tables(self):
        for invalid, kwargs in [
            (b"", {}), (b"strain\nF07\n", {}), (b"strain,titer\nF07,\x81", {}),
            (b'strain,titer\n"F07,1\n', {}), (b"strain,titer\nF07,1\n", dict(delimiter="::")),
            ("strain,titer\nF07,\ufffd".encode(), {}), (b"strain,titer\nF07,1", dict(encoding="unknown")),
            (b"strain,titer\nF07,\xb1", dict(encoding="utf-8")),
            (codecs.BOM_UTF8 + b"strain,titer\nF07,1", dict(encoding="gbk")),
            (b"strain,titer\nF07,1", dict(encoding="utf-16")),
            (b"strain,titer\nF07,1", dict(encoding="unicode_escape")),
            (b"strain,titer\nF07,1\x00", {}),
        ]:
            with self.assertRaises(ValueError, msg=repr(invalid)):
                self.probe(invalid, **kwargs)

    def test_command_line_preview_runs_without_site_packages(self):
        self.file.write_bytes("strain|OD600\nＦ０７|０．０９\n".encode())
        call = [sys.executable, "-B", "-S", str(SCRIPTS / "table_probe.py"), str(self.file)]
        result = subprocess.run(call, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        preview = json.loads(result.stdout)
        self.assertEqual(preview["profile"]["row_count"], 1)
        self.assertEqual(preview["repairs"][0]["after"], "F07")
        self.assertNotIn("rows", preview)


if __name__ == "__main__":
    unittest.main()
