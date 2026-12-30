# dynamicvalues

Load scientific results from two-column CSV files and use them in a LaTeX manuscript. Update the CSV when the results change. To prepare a journal submission, use the Python utility to make a separate copy with the values written directly into the source.

## Overleaf or local LaTeX

Put [dynamicvalues.sty](dynamicvalues.sty) beside the main document. For a minimal Overleaf project, upload that file, [examples/main.tex](examples/main.tex), and [examples/results.csv](examples/results.csv) to the project root. Set **Compiler** to **pdfLaTeX** and compile. The package only needs the LaTeX kernel and its bundled LaTeX3 interfaces. It expects a LaTeX format dated November 2023 or newer and uses no shell escape or external programs.

In your own document, load the package and CSV files in the preamble. CSV paths are relative to the build directory in a typical Overleaf or local project.

~~~latex
\usepackage{dynamicvalues}
\loadvalues{results.csv}
\loadvalues{results-extra.csv}
~~~

~~~latex
The maximum PGA for \dynval{model.name} was \dynval{hazard.pga.max} g.
The estimate is \dynval{hazard.uncertainty} g.
In math mode, write $\lambda=\dynval{mfd.m6.5.rate}$.
~~~

Use `\dynval{key}` for typesetting and `\dynvalraw{key}` for parsers that need to expand the value. The rounding commands below use the same keys. The package raises an error if any of its public commands is already defined when loaded.

## Numbers and units with siunitx

`siunitx` is optional. To use `\dynround` or `\dynroundqty`, load `\usepackage{siunitx}` (v3) in the preamble, in either order with `dynamicvalues`. The helpers check for `siunitx` when called and give a package error with the required preamble line if it is missing.

For a row `obs.gnmi.union.m5.rate,27.045935`, use the following lookups in your manuscript.

~~~latex
\dynround{1}{obs.gnmi.union.m5.rate}            % 27.0
\dynround[figures]{2}{obs.gnmi.union.m5.rate}   % 27
\dynroundqty{2}{obs.gnmi.union.m5.rate}{events/yr} % 27.05 events/yr
~~~

Both commands take an optional `[mode]`, then `{precision}{key}`. `\dynroundqty` takes an additional `{unit}`. They pass the mode and precision to `\num` or `\qty` for that call. Other formatting options follow your `\sisetup` settings. For example, `\sisetup{round-pad=false}` omits trailing zeros added by rounding.

| Mode | Meaning of precision | Example |
| --- | --- | --- |
| `places` (default) | Decimal places | `\dynround{2}{rate}` rounds `27.045935` to `27.05`. |
| `figures` | Significant figures | `\dynround[figures]{2}{rate}` rounds `27.045935` to `27`. |
| `uncertainty` | Significant figures in the uncertainty | `\dynround[uncertainty]{1}{estimate}` rounds `1.2345(67)` to `1.235(7)`. |
| `none` | Precision is ignored | `\dynround[none]{1}{rate}` disables rounding for this call. |

Store plain numeric input, such as `0.84736`, `121500`, or `1.23e-3`, when `siunitx` handles the formatting. Use `\dynvalraw` for custom options and aligned `S` columns. This example uses [the sample CSV](examples/results.csv), which gives peak ground acceleration (PGA) in units of standard gravity.

~~~latex
\documentclass{article}
\usepackage{dynamicvalues}
\usepackage{siunitx}
\DeclareSIUnit{\standardgravity}{g}
\loadvalues{results.csv}

\begin{document}
The maximum PGA was
\dynroundqty{2}{hazard.pga.max}{\standardgravity}.

\begin{tabular}{l S[table-format=1.3]}
  Maximum PGA & \dynvalraw{hazard.pga.max} \\
\end{tabular}
\end{document}
~~~

For a CSV value of `0.847`, the sentence rounds to `0.85` and the table retains all three decimal places. You can also use `\num{\dynvalraw{key}}`, `\numrange{\dynvalraw{low}}{\dynvalraw{high}}`, and `\qtyrange{\dynvalraw{low}}{\dynvalraw{high}}{\metre}`.

`\dynvalraw` expands to the stored LaTeX tokens. It leaves parsing and formatting to the surrounding command. For a key whose value already contains LaTeX formatting, such as `$0.847 \pm 0.032$`, use `\dynval{hazard.uncertainty}` directly. If you added the prototype definition of `\dynvalraw` to your preamble, remove it when updating the package.

## CSV format

~~~csv
key,value
hazard.pga.max,0.847
hazard.uncertainty,"$0.847 \pm 0.032$"
mfd.m6.5.rate,1.23 \times 10^{-3}
model.name,\textit{NSHM23}
run.count,"121,500"
experiment.label,"Result, labelled ""A"""
hazard.bias-percent,-3.2\%
optional.note,
~~~

- Use UTF-8 and one record per physical line. LF and CRLF, an initial UTF-8 BOM, and blank lines are accepted. Each nonblank row has exactly two fields.
- The header is optional. The first nonblank record is skipped if its decoded fields are exactly `key,value` or its first field fails the key grammar below. A syntactically valid first key with a different value is data. This heuristic can also skip a typo in the first key of a headerless file. Malformed field syntax is an error even on the first record.
- Keys are case-sensitive and may contain ASCII letters, digits, periods, underscores, and hyphens in any position. Use the exact key inside `\dynval{...}` or `\dynvalraw{...}`.
- Quote a field to include a comma or double quote. Write a double quote inside a quoted field as two double quotes. Backslashes have no special CSV meaning. Always quote a value if it needs leading or trailing ASCII spaces or tabs. Both readers discard exterior field padding and preserve whitespace inside the quotes at the CSV layer. The TeX tokenizer then applies its usual whitespace rules.
- Empty values are valid. A duplicate key in a single file is an error. Across files, the last load wins and emits a warning with both filenames. Unused keys are silent. Missing files and malformed records are errors, with CSV line numbers for record errors.
- For a missing key, `\dynval` issues a warning and prints a visible marker with the key. `\dynvalraw`, `\dynround`, and `\dynroundqty` raise a compilation error naming the key because a numeric parser cannot use the marker. A defined empty field expands to empty content, which the receiving command must be able to handle.

## Where lookups work

Use `\dynval` in prose, ordinary macro arguments such as `\textbf{...}`, inline and display math, table cells, captions, and section headings. Values are ordinary LaTeX fragments. Supply math delimiters if the fragment needs them in text mode. Number formats, significant figures, and units come from the CSV.

`\dynval` is protected so it survives moving arguments such as table-of-contents entries. With `hyperref`, headings with plain values produce ordinary bookmarks. For math or other markup unsupported in PDF strings, wrap the lookup in `\texorpdfstring{\dynval{key}}{Plain text}` or provide both forms in the CSV value.

`\dynvalraw` is expandable, so `\edef\maxpga{\dynvalraw{hazard.pga.max}}` captures the value at definition time. Use it with values suitable for the receiving context. TeX can expand commands inside the value during an `\edef` or a write to an auxiliary file.

Keep values to a single balanced LaTeX fragment under standard document catcodes. Escape literal percent and hash signs as `\%` and `\#`. Balanced braces, escaped braces, math syntax, alignment tokens, and ordinary control sequences are allowed. Bare comments and parameter tokens, a dangling backslash, TeX `^^` notation, and direct calls to dynamicvalues commands inside CSV values are rejected. Fragments that require local catcode changes, verbatim scanning, or unmatched group boundaries are outside the supported format. Unicode characters need the same engine, fonts, or LaTeX support as if they appeared directly in your document.

## Make a submission copy

Run with Python 3.9 or newer. The tool uses only the standard library.

~~~bash
python3 tools/flatten_values.py path/to/main.tex --output path/to/submission
~~~

The directory containing `main.tex` is the project root by default. To use a different build root, pass `--root path/to/project`. Compile the generated entry point from the corresponding output root. Use a fresh output directory outside the source tree or a new direct child of the root.

The flattener replaces both `\dynval` and `\dynvalraw` with the decoded CSV source. For example, `\num{\dynvalraw{rate}}` becomes `\num{1.23e-3}` when the row is `rate,1.23e-3`. The submission copy keeps the surrounding `siunitx` commands and their formatting options.

The flattener converts `\dynround` and `\dynroundqty` to ordinary `\num` and `\qty` calls. For example, `\dynround[figures]{2}{rate}` becomes `\num[round-mode=figures,round-precision=2]{1.23e-3}`. This preserves the original precision in the source and lets `siunitx` round at compile time. Use a literal mode from the table above, a braced integer precision, a literal braced key, and a braced unit for quantities.

The tool follows literal, project-relative `\input` and `\include` paths, including preamble files, keeping the directory layout. It reads CSV loads in preamble order, removes dynamicvalues setup, and substitutes CSV source at each lookup. It copies other project files, including graphics, bibliography files, classes, and styles. It omits the loaded CSVs, `dynamicvalues.sty`, VCS metadata, and stale LaTeX auxiliary files for scanned sources. Use a build root containing the material you intend to copy. Project asset symlinks are copied as links. The source tree is left untouched and unresolved lookups fail before output is written.

The scanner preserves comments, common verbatim and code environments, inline literal commands such as `\verb`, and literal text in constructs such as `\detokenize{...}`. It can edit `\usepackage` or `\RequirePackage` lists that also name other packages. Common unsupported constructions such as macro-generated filenames, conditional lookups or file loads, `\includeonly`, and command aliasing produce errors. The scanner does not execute TeX. Custom catcodes, custom verbatim constructs, and references or input commands generated by macros or hidden inside unscanned classes or packages are outside its scope. Compile the copy and check the manuscript before submitting.

In source, adjacent letters can merge with a LaTeX control word. The flattener inserts a control-word separator when it can preserve tokenization. If an inserted value ends with a bare control word and the source needs the whitespace that follows the lookup, delimit the value in the CSV, for example `{\LaTeX}` or `\LaTeX{}`.

## Implementation and tests

The package uses the LaTeX3 string input functions to read each row with the punctuation inert. A two-field parser decodes CSV quoting first and splits ordinary unquoted rows directly. Each checked value is then rescanned under standard document catcodes into unexpanded TeX tokens and stored in a dictionary backed by TeX's control-sequence hash table. Rescanning at load time lets document code execute later where the lookup appears. TeX trims physical trailing padding on input, which is why significant field padding belongs inside quotes. The Python tool mirrors the row grammar and edits source offsets with a LaTeX-aware scanner.

See the [LaTeX3 interface reference](https://mirror.math.princeton.edu/pub/CTAN/macros/latex/required/l3kernel/interface3.pdf) for string input and rescanning, and the [csvsimple manual](https://tug.ctan.org/macros/latex2e/contrib/csvsimple/csvsimple.pdf) for the alternative table-oriented CSV approach and its special-character settings.

~~~bash
python3 -m unittest discover -s tests -v
DYNAMICVALUES_ENGINE=lualatex python3 -m unittest discover -s tests -v
~~~

The integration tests use `pdflatex` by default with shell escape disabled. Install Poppler's `pdftotext` to test rendered output, including PDF text parity between the dynamic and flattened manuscripts. The suite checks bookmarks, moving arguments, row syntax, error cases, and flat compilation with the runtime package and CSV files removed. The optional `siunitx` v3 tests cover rounding, quantities, ranges, scientific notation, aligned `S` columns, and missing keys. They run when `kpsewhich siunitx.sty` finds the package (available in Ubuntu's `texlive-science`).
