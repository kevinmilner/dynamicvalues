#!/usr/bin/env python3
"""Resolve dynamicvalues lookups and write a separate LaTeX project."""

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import sys
import tempfile


FIELD = r'[ \t]*("(?:[^"]|"")*"|[^",]*?)[ \t]*'
ROW = re.compile(FIELD + "," + FIELD)
KEY = re.compile(r"[A-Za-z0-9_.-]+")
FILENAME = re.compile(r"[A-Za-z0-9_. /-]+")
CONTROL = re.compile(r"\\(?:[A-Za-z]+|\r\n|[\s\S])")
LETTER = re.compile(r"[A-Za-z]")
COMMENT = re.compile(r"%[^\r\n]*(?:\r\n|\r|\n|$)")
LINE_END = re.compile(r"\r\n|\r|\n")
TRIVIA = " \t\r\n"
VERBATIM_ENVS = {
    "verbatim", "verbatim*", "Verbatim", "BVerbatim", "LVerbatim",
    "SaveVerbatim", "lstlisting", "minted", "comment", "filecontents",
    "filecontents*",
}
CONDITIONALS = {
    "if", "ifcat", "ifnum", "ifdim", "ifodd", "ifvmode", "ifhmode",
    "ifmmode", "ifinner", "ifvoid", "ifhbox", "ifvbox", "ifx", "ifeof",
    "iftrue", "iffalse", "ifcase", "ifdefined", "ifcsname", "iffontchar",
    "ifincsname", "ifpdf", "ifxetex", "ifluatex",
}
LITERAL_GROUPS = {"detokenize", "showtokens"}
ROUND_COMMANDS = {"dynround": r"\num", "dynroundqty": r"\qty"}
LOOKUPS = {"dynval", "dynvalraw", *ROUND_COMMANDS}
PACKAGE_COMMANDS = LOOKUPS | {"loadvalues"}


class FlattenError(ValueError):
    """A source or CSV construction the flattener cannot resolve."""


def read_text(path, encoding="utf-8"):
    try:
        return path.read_bytes().decode(encoding)
    except (OSError, UnicodeError) as exc:
        raise FlattenError(f"{path}: {exc}") from exc


def decode_field(field):
    if field.startswith('"'):
        return field[1:-1].replace('""', '"')
    return field


def validate_value(value, location):
    if "^^" in value:
        raise FlattenError(f"{location}: unsupported double caret in value")
    if any(match[0][1:] in PACKAGE_COMMANDS for match in CONTROL.finditer(value)):
        raise FlattenError(f"{location}: dynamicvalues commands inside a value are unsupported")
    source = CONTROL.sub("", value)
    depth = 0
    for char in source:
        if char in r"\%#":
            break
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                break
    else:
        if depth == 0:
            return
    raise FlattenError(
        f"{location}: value has unbalanced braces, a bare percent/hash, or a dangling backslash"
    )


def read_csv(path, label):
    first = True
    seen = set()
    for line_number, row in enumerate(LINE_END.split(read_text(path, "utf-8-sig")), 1):
        if not row.strip(" \t"):
            continue
        location = f"{label}:{line_number}"
        match = ROW.fullmatch(row)
        if not match:
            raise FlattenError(f"{location}: expected two well-formed CSV fields")
        key, value = map(decode_field, match.groups())
        if first:
            first = False
            if (key, value) == ("key", "value") or not KEY.fullmatch(key):
                continue
        if not KEY.fullmatch(key):
            raise FlattenError(f"{location}: invalid key {key!r}")
        if key in seen:
            raise FlattenError(f"{location}: duplicate key {key!r}")
        validate_value(value, location)
        seen.add(key)
        yield key, value, location


@dataclass
class Event:
    kind: str
    start: int
    end: int
    value: str = ""
    number_command: str = ""


class Source:
    """Scan literal commands while retaining original source offsets."""

    def __init__(self, path, source):
        self.path = path
        self.text = source

    def error(self, pos, message):
        line = sum(1 for _ in LINE_END.finditer(self.text, 0, pos)) + 1
        return FlattenError(f"{self.path}:{line}: {message}")

    def skip_trivia(self, pos):
        while pos < len(self.text):
            if self.text[pos] in TRIVIA:
                pos += 1
            elif comment := COMMENT.match(self.text, pos):
                pos = comment.end()
            else:
                break
        return pos

    def group_end(self, start, closer="}"):
        depth = 0
        pos = start + 1
        while pos < len(self.text):
            char = self.text[pos]
            if char == "%" and (comment := COMMENT.match(self.text, pos)):
                pos = comment.end()
                continue
            if char == "\\" and (command := CONTROL.match(self.text, pos)):
                pos = command.end()
                continue
            if char == closer and depth == 0:
                return pos + 1
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            pos += 1
        raise self.error(start, f"unterminated argument, expected {closer!r}")

    def literal(self, start, end):
        # Keep escaped percent as a token. A comment removes its physical EOL.
        return re.sub(r"\\[\s\S]|%[^\r\n]*(?:\r\n|\r|\n|$)",
                      lambda m: "" if m[0].startswith("%") else m[0],
                      self.text[start:end])

    def argument(self, pos, origin, command):
        start = self.skip_trivia(pos)
        if self.text[start:start + 1] != "{":
            raise self.error(origin, f"\\{command} requires a literal braced argument")
        end = self.group_end(start)
        return start, end, self.literal(start + 1, end - 1)

    def rounding(self, pos, origin, command):
        mode = "places"
        pos = self.skip_trivia(pos)
        if self.text[pos:pos + 1] == "[":
            end = self.group_end(pos, "]")
            mode = self.literal(pos + 1, end - 1).strip(TRIVIA)
            if mode not in {"places", "figures", "uncertainty", "none"}:
                raise self.error(origin, f"unsupported rounding mode {mode!r} in \\{command}")
            pos = end
        _, pos, precision = self.argument(pos, origin, command)
        precision = precision.strip(TRIVIA)
        if not re.fullmatch(r"[+-]?[0-9]+", precision):
            raise self.error(origin, f"\\{command} requires a literal integer precision")
        return pos, f"{ROUND_COMMANDS[command]}[round-mode={mode},round-precision={precision}]"

    def filename(self, pos, origin, command):
        start = self.skip_trivia(pos)
        if command == "input" and self.text[start:start + 1] != "{":
            match = re.match(r"[A-Za-z0-9_./-]+(?=[ \t\r\n%]|$)", self.text[start:])
            if not match:
                raise self.error(origin, r"\input requires a literal project-relative filename")
            end, name = start + match.end(), match[0]
        else:
            _, end, name = self.argument(pos, origin, command)
            name = name.strip(TRIVIA)
        if not FILENAME.fullmatch(name) or not name.strip():
            raise self.error(origin, f"\\{command} requires a literal project-relative filename")
        return end, name

    def verbatim_end(self, pos, origin, command):
        if command in {"verb", "Verb", "lstinline"} and self.text[pos:pos + 1] == "*":
            pos += 1
        if command != "verb":
            pos = self.skip_trivia(pos)
        if command in {"Verb", "lstinline", "mintinline"} and self.text[pos:pos + 1] == "[":
            pos = self.skip_trivia(self.group_end(pos, "]"))
        if command == "mintinline":
            _, pos, _ = self.argument(pos, origin, command)
            pos = self.skip_trivia(pos)
        delimiter = self.text[pos:pos + 1]
        if delimiter == "{" and command in {"lstinline", "mintinline", "url", "nolinkurl", "path"}:
            # These commands make %, \, etc. literal before reading their body.
            depth = 0
            for index in range(pos, len(self.text)):
                if self.text[index] == "{":
                    depth += 1
                elif self.text[index] == "}":
                    depth -= 1
                    if depth == 0:
                        return index + 1
        elif delimiter and delimiter not in TRIVIA:
            end = self.text.find(delimiter, pos + 1)
            if end != -1 and not LINE_END.search(self.text, pos + 1, end):
                return end + 1
        raise self.error(origin, f"unterminated literal text in \\{command}")

    def events(self, conditionals):
        pos = 0
        groups = 0
        conditions = []
        while pos < len(self.text):
            char = self.text[pos]
            if char == "%":
                pos = COMMENT.match(self.text, pos).end()
                continue
            if char == "{":
                groups += 1
            elif char == "}":
                groups -= 1
                while conditions and conditions[-1] > groups:
                    conditions.pop()
            if char != "\\" or not (match := CONTROL.match(self.text, pos)):
                pos += 1
                continue
            start, pos = pos, match.end()
            command = match[0][1:]
            if command == "newif":
                target = CONTROL.match(self.text, self.skip_trivia(pos))
                if target:
                    conditionals.add(target[0][1:])
                    pos = target.end()
            elif command in conditionals:
                conditions.append(groups)
            elif command == "fi" and conditions:
                conditions.pop()
            elif command in {"verb", "Verb", "lstinline", "mintinline", "url", "nolinkurl", "path"}:
                pos = self.verbatim_end(pos, start, command)
            elif command in LITERAL_GROUPS | {"unexpanded"}:
                arg_start, pos, arg = self.argument(pos, start, command)
                if command == "unexpanded":
                    if any(token[0][1:] in PACKAGE_COMMANDS for token in CONTROL.finditer(arg)):
                        raise self.error(arg_start, r"dynamicvalues command inside \unexpanded")
            elif command in {"string", "meaning", "show", "noexpand", "let", "futurelet"}:
                pos = self.skip_trivia(pos)
                count = 2 if command in {"let", "futurelet"} else 1
                for index in range(count):
                    if index and self.text[pos:pos + 1] == "=":
                        pos = self.skip_trivia(pos + 1)
                    token = CONTROL.match(self.text, pos)
                    if token and token[0][1:] in PACKAGE_COMMANDS and command != "string":
                        raise self.error(start, f"dynamicvalues command used as a token by \\{command}")
                    pos = token.end() if token else pos + 1
                    if index + 1 < count:
                        pos = self.skip_trivia(pos)
            elif command == "csname":
                stop = self.text.find(r"\endcsname", pos)
                if stop < 0:
                    raise self.error(start, r"could not scan \csname")
                if self.literal(pos, stop).strip(TRIVIA) in PACKAGE_COMMANDS:
                    raise self.error(start, r"dynamicvalues command generated by \csname")
                pos = stop + len(r"\endcsname")
            elif command in {"begin", "end"}:
                _, pos, env = self.argument(pos, start, command)
                if command == "begin" and env in VERBATIM_ENVS:
                    terminator = re.compile(
                        r"(?:^|(?<=[\r\n]))[ \t]*\\end\{" + re.escape(env) + r"\}"
                    )
                    end = terminator.search(self.text, pos)
                    if not end:
                        raise self.error(start, f"unterminated {env!r} environment")
                    pos = end.end()
                elif env == "document":
                    if groups or conditions:
                        raise self.error(start, "document boundary inside a group or conditional")
                    if command == "end":
                        return
                    yield Event("body", start, pos)
            elif command == "endinput" and not groups and not conditions:
                # TeX finishes processing tokens on the current input line.
                line_end = LINE_END.search(self.text, pos)
                tail = self.text[pos:line_end.start() if line_end else len(self.text)].strip(" \t")
                if not tail or tail.startswith("%"):
                    return
                raise self.error(start, r"tokens after \endinput on the same line are unsupported")
            elif command in {"usepackage", "RequirePackage"}:
                option_start = self.skip_trivia(pos)
                option_end = option_start
                if self.text[option_start:option_start + 1] == "[":
                    option_end = self.group_end(option_start, "]")
                group_start, pos, packages = self.argument(option_end, start, command)
                names = [name.strip(TRIVIA) for name in packages.split(",")]
                if "dynamicvalues" in names:
                    if groups or conditions:
                        raise self.error(start, "dynamicvalues package load inside a group or conditional")
                    if option_end != option_start and self.literal(
                        option_start + 1, option_end - 1
                    ).strip(TRIVIA):
                        raise self.error(start, "options on the dynamicvalues package declaration are unsupported")
                    date_pos = self.skip_trivia(pos)
                    if self.text[date_pos:date_pos + 1] == "[":
                        date_end = self.group_end(date_pos, "]")
                    else:
                        date_end = pos
                    if not any(name and name != "dynamicvalues" for name in names):
                        yield Event("remove", start, date_end)
                    else:
                        # Edit just the list entries, preserving whitespace and comments.
                        yield from self.package_edits(group_start + 1, pos - 1)
                    pos = date_end
            elif command in PACKAGE_COMMANDS or command in {"input", "include", "includeonly"}:
                if conditions or (command not in LOOKUPS and groups):
                    raise self.error(start, f"cannot resolve \\{command} inside a group or conditional")
                if command in LOOKUPS:
                    number_command = ""
                    if command in ROUND_COMMANDS:
                        pos, number_command = self.rounding(pos, start, command)
                    _, pos, key = self.argument(pos, start, command)
                    if not KEY.fullmatch(key):
                        raise self.error(start, f"invalid literal key {key!r} in \\{command}")
                    if command == "dynroundqty":
                        # Validate the unit group, then let the scanner preserve its source
                        # and handle any lookups inside it with the usual rules.
                        self.argument(pos, start, command)
                    yield Event("lookup", start, pos, key, number_command)
                elif command == "includeonly":
                    raise self.error(start, r"remove \includeonly before flattening")
                else:
                    pos, name = self.filename(pos, start, command)
                    yield Event(command, start, pos, name)

    def package_edits(self, start, end):
        # Identify the non-comment character offsets within each list item.
        items = [[]]
        commas = []
        pos = start
        while pos < end:
            if comment := COMMENT.match(self.text, pos):
                pos = comment.end()
                continue
            if self.text[pos] == ",":
                items.append([])
                commas.append(pos)
            elif self.text[pos] not in TRIVIA:
                items[-1].append(pos)
            pos += 1
        removed = set()
        for index, item in enumerate(items):
            if "".join(self.text[pos] for pos in item) != "dynamicvalues":
                continue
            removed.update(item)
            # Prefer the following comma. At the end, remove the nearest
            # preceding comma that has not already been consumed.
            for comma_index in (index, *range(index - 1, -1, -1)):
                if comma_index < len(commas) and commas[comma_index] not in removed:
                    removed.add(commas[comma_index])
                    break
        for pos in sorted(removed):
            yield Event("remove", pos, pos + 1)

    def comments(self, start, end):
        pos = start
        kept = []
        while pos < end:
            if comment := COMMENT.match(self.text, pos):
                kept.append(comment[0])
                pos = comment.end()
            elif command := CONTROL.match(self.text, pos):
                pos = command.end()
            else:
                pos += 1
        return "".join(kept)

    def render(self, events, values):
        pieces = []
        cursor = 0
        for event in events:
            if event.kind not in {"lookup", "remove", "loadvalues"}:
                continue
            if event.start > cursor:
                pieces.append((self.text[cursor:event.start], None))
            comments = self.comments(event.start, event.end)
            if comments:
                pieces.append((comments, None))
            if event.kind == "lookup":
                if event.value not in values:
                    raise self.error(event.start, f"undefined key {event.value!r}")
                value = values[event.value]
                if event.number_command:
                    value = f"{event.number_command}{{{value}}}"
                pieces.append((value, event))
            cursor = event.end
        pieces.append((self.text[cursor:], None))

        result = []
        previous = ""
        previous_reference = None
        empty_reference = None
        for piece, reference in pieces:
            if not piece:
                empty_reference = reference or empty_reference
                continue
            boundary = reference or previous_reference or empty_reference
            if boundary and previous:
                if previous.endswith("^") and piece.startswith("^"):
                    raise self.error(boundary.start, "substitution would make a double caret")
                if ends_control_word(previous):
                    if LETTER.match(piece):
                        result.append(" ")
                    elif piece[0] in TRIVIA:
                        raise self.error(
                            boundary.start,
                            "substitution would swallow whitespace after a control word; "
                            "delimit the CSV command with braces",
                        )
            result.append(piece)
            previous, previous_reference, empty_reference = piece, reference, None
        return "".join(result)


def ends_control_word(text):
    # Control symbols (including '\\' and '\%') consume their second character.
    # Ignore a raw percent comment while finding the last token on the line.
    last_break = max(text.rfind("\r"), text.rfind("\n"))
    pos = last_break + 1
    control_word = False
    while pos < len(text):
        if text[pos] == "%":
            return False
        if command := CONTROL.match(text, pos):
            control_word = bool(LETTER.match(command[0], 1))
            pos = command.end()
        else:
            control_word = False
            pos += 1
    return control_word


class Project:
    def __init__(self, root):
        self.root = root
        self.sources = {}
        self.values = {}
        self.loaded_csvs = set()
        self.conditionals = set(CONDITIONALS)
        self.in_body = False

    def locate(self, name, kind, source, event):
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise source.error(event.start, f"path escapes the project root: {name!r}")
        path = self.root / relative
        if kind == "include" and not name.endswith(".tex"):
            path = self.root / (name + ".tex")
        elif kind == "input" and not path.is_file():
            path = self.root / (name + ".tex")
        if not path.is_file() or path.resolve() != path:
            raise source.error(event.start, f"cannot read project {kind} file {name!r}")
        return path

    def visit(self, path, stack=()):
        if path in stack:
            cycle = " -> ".join(str(file.relative_to(self.root)) for file in (*stack, path))
            raise FlattenError(f"recursive LaTeX input: {cycle}")
        source = Source(path.relative_to(self.root), read_text(path))
        events = []
        for event in source.events(self.conditionals):
            events.append(event)
            if event.kind in {"input", "include"}:
                self.visit(self.locate(event.value, event.kind, source, event), (*stack, path))
            elif event.kind == "body":
                self.in_body = True
            elif event.kind == "loadvalues":
                if self.in_body:
                    raise source.error(event.start, r"\loadvalues must be in the preamble")
                csv_path = self.locate(event.value, "CSV", source, event)
                self.loaded_csvs.add(csv_path)
                for key, value, location in read_csv(csv_path, csv_path.relative_to(self.root)):
                    if key in self.values:
                        print(
                            f"warning: {location}: key {key!r} replaces a value from "
                            f"{self.values[key][1]}",
                            file=sys.stderr,
                        )
                    self.values[key] = value, csv_path.relative_to(self.root)
        self.sources[path] = source, events

    def write(self, destination):
        values = {key: value for key, (value, _) in self.values.items()}
        # Resolve every lookup before creating a destination.
        rendered = {
            path.relative_to(self.root): source.render(events, values)
            for path, (source, events) in self.sources.items()
        }
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".dynamicvalues-", dir=destination.parent) as staging:
            stage = Path(staging)
            build_suffixes = (".aux", ".log", ".toc", ".lof", ".lot", ".out", ".fls",
                              ".fdb_latexmk", ".synctex.gz")
            generated = {
                Path(str(source.with_suffix("")) + suffix)
                for source in self.sources
                for suffix in build_suffixes
            }

            def ignore(directory, names):
                ignored = {".git", ".hg", ".svn", "dynamicvalues.sty"}
                for name in names:
                    path = Path(directory) / name
                    if path == stage or path == destination or path in generated or path in self.loaded_csvs:
                        ignored.add(name)
                return ignored

            tree = stage / "manuscript"
            shutil.copytree(self.root, tree, ignore=ignore, symlinks=True)
            for relative, source in rendered.items():
                (tree / relative).write_bytes(source.encode("utf-8"))
            if destination.exists() or destination.is_symlink():
                raise FlattenError(f"output path already exists: {destination}")
            tree.rename(destination)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("main", type=Path, help="entry-point .tex file")
    parser.add_argument("--output", "-o", type=Path, required=True, help="new output directory")
    parser.add_argument("--root", type=Path, help="project root (default: entry point directory)")
    args = parser.parse_args(argv)
    try:
        entry = args.main.resolve(strict=True)
        root = args.root.resolve(strict=True) if args.root else entry.parent
        if not entry.is_file() or not entry.is_relative_to(root):
            raise FlattenError("entry point must be a file inside the project root")
        destination = args.output.parent.resolve() / args.output.name
        if destination.exists() or destination.is_symlink():
            raise FlattenError(f"output path already exists: {destination}")
        if destination.is_relative_to(root) and destination.parent != root:
            raise FlattenError("output inside the project must be a direct child of its root")
        project = Project(root)
        project.visit(entry)
        project.write(destination)
    except (FlattenError, OSError, RecursionError) as exc:
        parser.exit(1, f"error: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
