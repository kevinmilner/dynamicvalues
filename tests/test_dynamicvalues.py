import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "flatten_values.py"
sys.path.insert(0, str(TOOL.parent))
from flatten_values import FlattenError, read_csv

ENGINE = os.environ.get("DYNAMICVALUES_ENGINE", "pdflatex")
TEX = shutil.which(ENGINE)
PDFTEXT = shutil.which("pdftotext")
KPSEWHICH = shutil.which("kpsewhich")
SIUNITX = KPSEWHICH and subprocess.run(
    [KPSEWHICH, "siunitx.sty"], capture_output=True, timeout=10,
).returncode == 0


class ProjectTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.project = self.home / "project"
        self.project.mkdir()
        self.destination = self.home / "submission"

    def put(self, path, content):
        path = self.project / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return path

    def flatten(self, *args, entry="main.tex"):
        return subprocess.run(
            [sys.executable, str(TOOL), str(self.project / entry), "--output",
             str(self.destination), *map(str, args)],
            capture_output=True, text=True, timeout=30,
        )

    def document(self, preamble=r"\loadvalues{values.csv}", body=r"\dynval{one}"):
        self.put("main.tex", "\n".join([
            r"\documentclass{article}", r"\usepackage{dynamicvalues}", preamble,
            r"\begin{document}", body, r"\end{document}", "",
        ]))


class PythonTests(ProjectTest):
    def test_csv_rules(self):
        path = self.put("values.csv", (
            '\ufeff \t\r\n"key" , "value"\r\n'
            ' q.3_- , \t " x, ""y"" \t "  \r\n'
            'raw,  -4.2e-3 \t \r\n'
            'empty,\r\n'
            'quoted,""\r\n'
            'key,ordinary\r\n'
        ))
        self.assertEqual([(key, value) for key, value, _ in read_csv(path, path.name)], [
            ("q.3_-", ' x, "y" \t '), ("raw", "-4.2e-3"), ("empty", ""),
            ("quoted", ""), ("key", "ordinary"),
        ])
        headerless = self.put("without.csv", "key,7\nfoo,8\n")
        self.assertEqual(next(read_csv(headerless, headerless.name))[:2], ("key", "7"))
        inferred = self.put("inferred.csv", "My variable,My result\nfoo,8\n")
        self.assertEqual(next(read_csv(inferred, inferred.name))[:2], ("foo", "8"))

    def test_includes_and_preserves_source(self):
        main = (
            b"\\documentclass{article}\r\n"
            b"\\usepackage{amsmath, % keep package comment\r\n"
            b" dynamicvalues,hyperref}\r\n"
            b"\\input settings.tex\r\n"
            b"\\loadvalues% keep setup comment\r\n"
            b"{override.csv}\r\n"
            b"\\begin{document}\r\n"
            b"\\input{chapters/start}\\include{chapters/end}\r\n"
            b"\\bibliography{references}\r\n"
            b"\\includegraphics{figures/map.pdf}\r\n"
            b"\\end{document}\r\n"
        )
        self.put("main.tex", main)
        self.put("settings.tex", r"\loadvalues{values.csv}" + "\n")
        self.put("values.csv", 'key,value\none,2\npunct,"A, ""B"" \\% \\{\\}"\n')
        self.put("override.csv", "one,4\n")
        child = (
            r"""\textbf{A \dynval% keep lookup comment
{one}} and \dynval{pun%
ct}.
\% \dynval{one} % ignore \dynval{missing}
\\dynval{missing}
\verb*|\dynval{missing}| \Verb[formatcom=\itshape]|\dynval{missing}|
\lstinline[language=TeX]!\dynval{missing}!
\mintinline{tex}{\dynval{missing}}
\url{https://example.invalid/\dynval{missing}}
\string\dynval{missing}
\detokenize{\dynval{missing}}
\begin{verbatim}
\loadvalues{missing.csv}\dynval{missing}\input{nowhere}
\end{verbatim}
\begin{comment}
\dynval{missing}
\end{comment}
"""
        )
        self.put("chapters/start.tex", child)
        self.put("chapters/end.tex", r"\dynval{one}" + "\n")
        self.put("figures/map.pdf", b"figure placeholder")
        self.put("references.bib", "@misc{sample}\n")
        self.put("dynamicvalues.sty", "omitted package")
        self.put("main.aux", "stale")
        self.put("chapters/end.aux", "stale")
        self.put("other.aux", "cross-reference dependency")
        self.put("other.csv", "unrelated CSV dependency")
        result = self.flatten()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("replaces a value from values.csv", result.stderr)
        out = (self.destination / "main.tex").read_bytes()
        self.assertEqual(out, main.replace(b"dynamicvalues,", b"").replace(
            b"\\loadvalues% keep setup comment\r\n{override.csv}", b"% keep setup comment\r\n"))
        self.assertEqual((self.project / "main.tex").read_bytes(), main)
        self.assertEqual((self.destination / "chapters/start.tex").read_text(), child.replace(
            "\\dynval% keep lookup comment\n{one}", "% keep lookup comment\n4").replace(
            "\\dynval{pun%\nct}", '%\nA, "B" \\% \\{\\}').replace(r"\% \dynval{one}", r"\% 4"))
        self.assertEqual((self.destination / "chapters/end.tex").read_text(), "4\n")
        self.assertEqual((self.destination / "figures/map.pdf").read_bytes(), b"figure placeholder")
        for name in ("dynamicvalues.sty", "values.csv", "override.csv", "main.aux", "chapters/end.aux"):
            self.assertFalse((self.destination / name).exists(), name)
        for name in ("references.bib", "other.aux", "other.csv"):
            self.assertTrue((self.destination / name).exists(), name)

    def test_rejects_unsafe_or_unresolved_source_without_output(self):
        self.put("values.csv", "one,2\n")
        for body, expected in [
            (r"\dynval{missing}", "undefined key 'missing'"),
            (r"\dynval{\somemacro}", "invalid literal key"),
            (r"\num{\dynvalraw{missing}}", "undefined key 'missing'"),
            (r"\dynvalraw{bad key}", r"invalid literal key 'bad key' in \dynvalraw"),
            (r"\dynround{2}{missing}", "undefined key 'missing'"),
            (r"\dynround[bogus]{2}{one}", "unsupported rounding mode"),
            (r"\dynround[figures]{\precision}{one}", "literal integer precision"),
            (r"\dynroundqty{1}{one}", "literal braced argument"),
            (r"\dynroundqty{1}{one}{\dynval{missing}}", "undefined key 'missing'"),
            (r"\input{\filemacro}", "literal project-relative filename"),
            (r"\input{../outside.tex}", "path escapes"),
            (r"\input{missing}", "cannot read project input file"),
            (r"\includeonly{chapter}", "remove \\includeonly"),
            (r"\iffalse \dynval{one}\fi", "inside a group or conditional"),
            (r"\let\alias=\dynval", "used as a token"),
            (r"\csname dynval\endcsname{one}", "generated by"),
            (r"\unexpanded{\dynval{one}}", "inside \\unexpanded"),
            (r"\iffalse \dynvalraw{one}\fi", "inside a group or conditional"),
            (r"\let\alias=\dynvalraw", "used as a token"),
            (r"\csname dynvalraw\endcsname{one}", "generated by"),
            (r"\unexpanded{\dynvalraw{one}}", "inside \\unexpanded"),
            (r"\loadvalues{values.csv}", "must be in the preamble"),
            (r"\input{main}", "recursive LaTeX input"),
        ]:
            with self.subTest(body=body):
                self.document(body=body)
                result = self.flatten()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(expected, result.stderr)
                self.assertFalse(self.destination.exists())

    def test_raw_lookup_preserves_numeric_source_and_literals(self):
        self.put("values.csv", "rate_6.5-a,-1.2300e-03\n")
        literals = r"""% \dynvalraw{missing}
\verb|\dynvalraw{missing}| \string\dynvalraw \dynvalrawextra{missing}
\begin{verbatim}
\dynvalraw{missing}
\end{verbatim}
"""
        self.document(body=r"\input{section}")
        self.put("section.tex", r"""\num{\dynvalraw{rate_6.5-a}} and \dynval{rate_6.5-a}
\dynvalraw% lookup
{rate_6.5-a} """ + literals)
        result = self.flatten()
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = "\\num{-1.2300e-03} and -1.2300e-03\n% lookup\n-1.2300e-03 " + literals
        self.assertEqual((self.destination / "section.tex").read_text(), expected)

    def test_rounding_keeps_precision_and_units_in_submission_source(self):
        self.put("values.csv", "rate,27.045935\nunit,yr\n")
        self.document(body=r"""
\dynround{0}{rate}
\dynround[figures]{3}{rate}
\dynround% comment
[places]{-1}{rate}
\dynroundqty{1}{rate}{events/\dynval{unit}}
\dynroundqty[figures]{2}{rate}{\metre\per\second\squared}
\verb|\dynround{2}{missing}|
""")
        result = self.flatten()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(r"""
\num[round-mode=places,round-precision=0]{27.045935}
\num[round-mode=figures,round-precision=3]{27.045935}
% comment
\num[round-mode=places,round-precision=-1]{27.045935}
\qty[round-mode=places,round-precision=1]{27.045935}{events/yr}
\qty[round-mode=figures,round-precision=2]{27.045935}{\metre\per\second\squared}
\verb|\dynround{2}{missing}|
""", (self.destination / "main.tex").read_text())

    def test_supports_root_relative_paths_and_control_word_boundaries(self):
        self.put("docs/main.tex", "\n".join([
            r"\documentclass{article}", r"\usepackage{dynamicvalues}", r"\loadvalues{values.csv}",
            r"\begin{document}", r"\LaTeX\dynval{word} \dynval{command}next.",
            r"\LaTeX\dynval{empty}\dynval{word}.", r"\end{document}", "",
        ]))
        self.put("values.csv", "word,abc\ncommand,\\LaTeX\nempty,\n")
        result = self.flatten("--root", self.project, entry="docs/main.tex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(r"\LaTeX abc \LaTeX next." + "\n" + r"\LaTeX abc.",
                      (self.destination / "docs/main.tex").read_text())
        self.document(body=r"\dynval{command} next.")
        self.destination = self.home / "bad"
        self.assertIn("swallow whitespace", self.flatten().stderr)
        self.assertFalse(self.destination.exists())

    def test_nested_output_directory_and_existing_output(self):
        self.document()
        self.put("values.csv", "one,1\n")
        self.destination = self.project / "submission"
        result = self.flatten()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.destination / "submission").exists())
        self.assertFalse(any(self.destination.glob(".dynamicvalues-*")))
        self.assertIn("already exists", self.flatten().stderr)


@unittest.skipUnless(TEX, f"{ENGINE} is required for compilation tests")
class TeXTests(ProjectTest):
    def run_tex(self, directory=None, runs=1):
        directory = directory or self.project
        env = os.environ.copy()
        env.pop("TEXINPUTS", None)
        env["max_print_line"] = "240"
        if directory == self.project:
            shutil.copyfile(ROOT / "dynamicvalues.sty", directory / "dynamicvalues.sty")
        for _ in range(runs):
            result = subprocess.run(
                [TEX, "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode",
                 "-file-line-error", "main.tex"],
                cwd=directory, env=env, capture_output=True, text=True, errors="replace", timeout=45,
            )
            if result.returncode:
                break
        return result

    def assertTeXOk(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_csv_errors_agree(self):
        cases = [
            ('key,value\none,"never closes\n', "expected two well-formed CSV fields"),
            ('key,value\none,unquoted"quote\n', "expected two well-formed CSV fields"),
            ("key,value\none,too,many\n", "expected two well-formed CSV fields"),
            ("key,value\none\n", "expected two well-formed CSV fields"),
            ("key,value\na b,0\n", "invalid key"),
            ("key,value\none,{bad\n", "unbalanced braces"),
            ("key,value\none,}{\n", "unbalanced braces"),
            ("key,value\none,word%\n", "bare percent/hash"),
            ("key,value\none,#\n", "bare percent/hash"),
            ("key,value\none,\\\n", "dangling backslash"),
            ("key,value\none,^^25\n", "double caret"),
            ("key,value\none,\\dynval{other}\n", "dynamicvalues commands inside a value"),
            ("key,value\none,\\num{\\dynvalraw{other}}\n", "dynamicvalues commands inside a value"),
            ("key,value\none,\\dynround{2}{other}\n", "dynamicvalues commands inside a value"),
            ("key,value\none,\\dynroundqty{1}{other}{m}\n", "dynamicvalues commands inside a value"),
            ("key,value\none,1\none,2\n", "duplicate key 'one'"),
        ]
        self.document()
        for csv, detail in cases:
            with self.subTest(csv=csv):
                self.put("values.csv", csv)
                python = self.flatten()
                self.assertEqual(python.returncode, 1, python.stderr)
                self.assertIn(detail.lower(), python.stderr.lower())
                tex = self.run_tex()
                self.assertNotEqual(tex.returncode, 0, tex.stdout)
                log = re.sub(r"\(dynamicvalues\)\s*", " ", tex.stdout)
                log = " ".join(log.lower().split())
                self.assertIn(detail.lower(), log)
                self.assertIn("line 3" if "duplicate" in detail else "line 2", log)

    def test_missing_csv_and_command_collision(self):
        self.document()
        self.assertIn("Cannot open CSV file 'values.csv'", self.run_tex().stdout)
        for name in ("dynval", "dynvalraw", "dynround", "dynroundqty", "loadvalues"):
            with self.subTest(name=name):
                self.put("main.tex", "\n".join([
                    r"\documentclass{article}", rf"\newcommand{{\{name}}}{{existing}}",
                    r"\usepackage{dynamicvalues}", r"\begin{document}", r"\end{document}", "",
                ]))
                result = self.run_tex()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Command \\{name} is already defined", " ".join(result.stdout.split()))

    def test_raw_expansion_preserves_empty_values_and_overrides(self):
        self.put("values.csv", "rate_6.5-a,1\nempty,\n")
        self.put("later.csv", "rate_6.5-a,-1.2300e-03\n")
        self.document(
            preamble=r"\loadvalues{values.csv}\loadvalues{later.csv}",
            body=r"""
\edef\actual{[\dynvalraw{rate_6.5-a}][\dynvalraw{empty}]}
\def\expected{[-1.2300e-03][]}
\ifx\actual\expected\else\errmessage{Incorrect raw expansion}\fi
\actual
""",
        )
        self.assertTeXOk(self.run_tex())

    def test_rounding_only_requires_siunitx_on_use(self):
        self.put("values.csv", "one,1.2\n")
        self.document(body=r"""
\IfPackageLoadedTF{siunitx}{\errmessage{Unexpected siunitx dependency}}{}
\dynval{one} and \dynvalraw{one}
""")
        self.assertTeXOk(self.run_tex())
        for lookup in (r"\dynround{1}{one}", r"\dynroundqty[figures]{2}{one}{m}"):
            with self.subTest(lookup=lookup):
                self.document(body=lookup)
                result = self.run_tex()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(r"Load \usepackage{siunitx}", result.stdout)

    @unittest.skipUnless(SIUNITX, "siunitx is required to test rounding modes")
    def test_rounding_modes_and_quantities_survive_flattening(self):
        self.put("values.csv", "obs.gnmi.union.m5.rate,27.045935\nmeasurement,1.2345(67)\n")
        self.document(
            preamble=r"\usepackage{siunitx,hyperref}\loadvalues{values.csv}",
            body=r"""
\section{Rate \dynround{1}{obs.gnmi.union.m5.rate}}
\dynroundqty{2}{obs.gnmi.union.m5.rate}{events/yr}\par
\dynround[figures]{2}{obs.gnmi.union.m5.rate}\par
\dynroundqty[figures]{3}{obs.gnmi.union.m5.rate}{\metre}\par
\dynround[uncertainty]{1}{measurement}\par
\dynround[none]{1}{obs.gnmi.union.m5.rate}
""",
        )
        result = self.run_tex(runs=2)
        self.assertTeXOk(result)
        self.assertNotIn("Token not allowed in a PDF string", result.stdout)
        flattened = self.flatten()
        self.assertEqual(flattened.returncode, 0, flattened.stderr)
        self.assertTeXOk(self.run_tex(self.destination, runs=2))
        self.assertEqual((self.project / "main.out").read_bytes(),
                         (self.destination / "main.out").read_bytes())
        if PDFTEXT:
            before, after = (
                subprocess.check_output([PDFTEXT, "-layout", "main.pdf", "-"], cwd=tree, text=True)
                for tree in (self.project, self.destination)
            )
            self.assertIn("Rate 27.0", " ".join(before.split()))
            self.assertIn("27.05 events/yr", " ".join(before.split()))
            self.assertIn("1.235(7)", before)
            self.assertEqual(before, after)

    @unittest.skipUnless(SIUNITX, "siunitx is required to test number parsing")
    def test_siunitx_reports_the_missing_key(self):
        self.put("values.csv", "one,1\n")
        for lookup in (r"\num{\dynvalraw{missing_key-2}}", r"\dynround{1}{missing_key-2}"):
            with self.subTest(lookup=lookup):
                self.document(
                    preamble=r"\usepackage{siunitx}\loadvalues{values.csv}",
                    body=lookup,
                )
                result = self.run_tex()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Undefined key 'missing_key-2'", result.stdout)

    @unittest.skipUnless(SIUNITX, "siunitx is required to test numeric formatting and alignment")
    def test_siunitx_numbers_tables_and_bookmarks_survive_flattening(self):
        self.put("values.csv", """key,value
run.count,121500
hazard.pga_max-2,0.84736
bias,-0.032
rate,1.23e-3
model,NSHM23
""")
        self.put("main.tex", r"""
\documentclass{article}
\usepackage{siunitx,dynamicvalues,hyperref}
\loadvalues{values.csv}
\begin{document}
\tableofcontents
\section{Count \num{\dynvalraw{run.count}}}
\dynval{model}:
\qty[round-mode=places,round-precision=2]{\dynvalraw{hazard.pga_max-2}}{\metre\per\second\squared}.
\num{\dynvalraw{rate}}.
\numrange{\dynvalraw{bias}}{\dynvalraw{hazard.pga_max-2}}.
\qtyrange{\dynvalraw{bias}}{\dynvalraw{hazard.pga_max-2}}{\metre}.
\input{table}
\end{document}
""")
        self.put("table.tex", r"""
\begin{tabular}{S[table-format=-1.5]}
\dynvalraw{bias} \\
\dynvalraw{hazard.pga_max-2} \\
\end{tabular}
""")
        result = self.run_tex(runs=2)
        self.assertTeXOk(result)
        self.assertNotIn("Token not allowed in a PDF string", result.stdout)
        flattened = self.flatten()
        self.assertEqual(flattened.returncode, 0, flattened.stderr)
        main = (self.destination / "main.tex").read_text()
        self.assertIn(r"\num{1.23e-3}", main)
        self.assertIn(r"\qtyrange{-0.032}{0.84736}{\metre}", main)
        self.assertIn(r"\usepackage{siunitx,hyperref}", main)
        self.assertNotIn(r"\dynval", main + (self.destination / "table.tex").read_text())
        self.assertTeXOk(self.run_tex(self.destination, runs=2))
        bookmark = (self.project / "main.out").read_bytes()
        self.assertIn(b"121500", bookmark.replace(b"\\000", b""))
        self.assertEqual(bookmark, (self.destination / "main.out").read_bytes())
        if PDFTEXT:
            before, after = (
                subprocess.check_output([PDFTEXT, "-layout", "main.pdf", "-"], cwd=tree, text=True)
                for tree in (self.project, self.destination)
            )
            self.assertIn("0.85", before)
            self.assertEqual(before, after)

    @unittest.skipUnless(PDFTEXT, "pdftotext is required to inspect the missing-key placeholder")
    def test_missing_key_placeholder_in_text_and_math(self):
        self.put("values.csv", "")
        self.document(body=r"\dynval{missing_key-2} $\dynval{missing_key-2}$")
        result = self.run_tex()
        self.assertTeXOk(result)
        self.assertIn("Undefined key 'missing_key-2'", result.stdout)
        rendered = subprocess.check_output([PDFTEXT, "-raw", "main.pdf", "-"], cwd=self.project, text=True)
        self.assertEqual(rendered.count("[?? missing_key-2 ??]"), 2)

    @unittest.skipUnless(PDFTEXT, "pdftotext is required to compare PDFs")
    def test_pdf_and_bookmark_agree_with_flattened_manuscript(self):
        self.put("main.tex", r"""
\documentclass{article}
\usepackage{amsmath,dynamicvalues,hyperref}
\newcommand{\site}{\textbf{Berkeley}}
\newcommand{\val}{Independent}
\input{settings}
\loadvalues{later.csv}
\begin{document}
\tableofcontents
\listoftables
\section{PGA \dynval{hazard.pga_max-2} and \dynval{heading}}
\input{chapters/prose}
\include{chapters/table}
\end{document}
""")
        self.put("settings.tex", "\\loadvalues{values.csv}\n\\loadvalues{inferred.csv}\n")
        self.put("values.csv", r'''
key,value
hazard.pga_max-2,0.847
empty,
negative,  -1.32e-6
model,\textit{NSHM{\textbf{23}}}
special,"A, ""B"" \% \# \& \_ \{ \} \textbackslash{}"
math,"$0.847 \pm 0.032$"
rate,1.23 \times 10^{-3}
spaces," left   right "
edge,"""C"""
utf,café
site,\site{}
heading,"\texorpdfstring{$M_{\mathrm{w}}$}{Magnitude}"
'''.lstrip())
        self.put("later.csv", '\ufeff \t\r\n "hazard.pga_max-2" , "0.900" \t\r\nkey,ordinary\r\n')
        self.put("inferred.csv", "My label,My value\ninferred,header detection\n")
        self.put("chapters/prose.tex", r"""
\val{} \emph{\dynval{model}} at \dynval{site}.
Text: \dynval{special}, \dynval{utf}, \dynval{edge} and \verb|\dynval{missing}|.
Empty: before\dynval{empty}after. Spaces: A\dynval{spaces}B.
Minus: \dynval{negative}. $\dynval{rate}$, \dynval{math}.
\[\lambda=\dynval{rate}.\]
\dynval{key} and \dynval{inferred}.
""")
        self.put("chapters/table.tex", r"""
\begin{table}[ht]
\centering
\caption{Table with \dynval{model} and \dynval{hazard.pga_max-2}.}
\begin{tabular}{ll}
PGA & \dynval{hazard.pga_max-2} \\
Empty & \dynval{empty} \\
\end{tabular}
\end{table}
""")
        result = self.run_tex(runs=2)
        self.assertTeXOk(result)
        self.assertIn("replaces a value from", result.stdout)
        self.assertNotIn("Token not allowed in a PDF string", result.stdout)
        flattened = self.flatten()
        self.assertEqual(flattened.returncode, 0, flattened.stderr)
        self.assertTeXOk(self.run_tex(self.destination, runs=2))
        before, after = (
            subprocess.check_output([PDFTEXT, "-layout", "main.pdf", "-"], cwd=tree, text=True)
            for tree in (self.project, self.destination)
        )
        self.assertEqual(before, after)
        for text in ("0.900", "NSHM23", "Berkeley", "beforeafter", "A left right B", "header detection"):
            self.assertIn(text, before)
        self.assertEqual((self.project / "main.out").read_bytes(),
                         (self.destination / "main.out").read_bytes())
        self.assertIn(b"M\\000a\\000g", (self.project / "main.out").read_bytes())

    def test_example_compiles_with_only_upload_files(self):
        for name in ("main.tex", "results.csv"):
            shutil.copyfile(ROOT / "examples" / name, self.project / name)
        self.assertTeXOk(self.run_tex(runs=2))


if __name__ == "__main__":
    unittest.main()
