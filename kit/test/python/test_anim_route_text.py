"""test_anim_route_text.py - every `kit anim <word>` a model reads names a real command (B5 of
board/plans/2026-11-28-anim-pipeline-deep-dive.md).

Reads subcommands from BOTH `kit/cmd/anim.luau` (`pos[1] == "..."`) and `kit/core/anim/v32_commands.luau`
(`sub == "..."`), and scans the anim route card, reference pages, cases, boot sheet, all Luau command/lib/core/engine
files (comments blanked), and all kit Python printed strings (docstrings excluded).
Run: python -m pytest kit/test/python/test_anim_route_text.py -q"""

import ast
import glob
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CMD = os.path.join(ROOT, "kit", "cmd", "anim.luau")
CMD_V32 = os.path.join(ROOT, "kit", "core", "anim", "v32_commands.luau")
_SP = r"(?:[ \t ]+\n?[ \t ]*|\n[ \t ]*)"
WORD = re.compile(r"\b(?:kit|parallax)" + _SP + r"anim" + _SP + r"[`'\"]?([a-z][a-z0-9_-]*)")
_LUAU = re.compile(r"""(?P<c>--\[(?P<e>=*)\[.*?\](?P=e)\]|--[^\n]*)|\[(?P<e2>=*)\[.*?\](?P=e2)\]"""
                   r"""|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`""", re.S)


def luau_code(text):
    return _LUAU.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)) if m.group("c") else m.group(0), text)


def subcommands(cmd_text, v32_text=""):
    s1 = set(re.findall(r'pos\[1\] == "([a-z][a-z0-9_-]*)"', cmd_text))
    s2 = set(re.findall(r'sub == "([a-z][a-z0-9_-]*)"', v32_text))
    return s1 | s2


def unknown(text, subs):
    return [w for w in WORD.findall(text) if w not in subs]


def _found(text, subs, first_line=1):
    return [(first_line + text.count("\n", 0, m.start()), m.group(1)) for m in WORD.finditer(text)
            if m.group(1) not in subs]


def py_strings(source):
    tree = ast.parse(source)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docs.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def _rel(path, root):
    return os.path.relpath(path, root).replace(os.sep, "/")


def route_text_problems(root=ROOT):
    cmd_text = open(os.path.join(root, "kit", "cmd", "anim.luau"), encoding="utf-8").read()
    v32_path = os.path.join(root, "kit", "core", "anim", "v32_commands.luau")
    v32_text = open(v32_path, encoding="utf-8").read() if os.path.isfile(v32_path) else ""
    subs = subcommands(cmd_text, v32_text)
    out = []
    skill = os.path.join(root, "kit", "skills", "parallax-anim")
    for path in ([os.path.join(skill, "SKILL.md")] + sorted(glob.glob(os.path.join(skill, "reference", "*.md")))
                 + [os.path.join(root, "kit", "knowledge", "cases", "anim.json")]
                 + [os.path.join(root, "kit", "knowledge", "vault", "anim", "boot.md")]):
        if os.path.isfile(path):
            out += [f"{_rel(path, root)}:{n}: kit anim {w}" for n, w in _found(open(path, encoding="utf-8").read(), subs)]
    for path in sorted(glob.glob(os.path.join(root, "kit", "cmd", "*.luau"))
                       + glob.glob(os.path.join(root, "kit", "lib", "*.luau"))
                       + glob.glob(os.path.join(root, "kit", "core", "anim", "*.luau"))
                       + glob.glob(os.path.join(root, "kit", "engines", "roblox", "anim", "*.luau"))):
        code = luau_code(open(path, encoding="utf-8").read())
        out += [f"{_rel(path, root)}:{n}: kit anim {w}" for n, w in _found(code, subs)]
    for path in sorted(glob.glob(os.path.join(root, "kit", "anim", "**", "*.py"), recursive=True)
                       + glob.glob(os.path.join(root, "kit", "tools", "*.py"))
                       + glob.glob(os.path.join(root, "kit", "prompt", "*.py"))
                       + glob.glob(os.path.join(root, "kit", "scripts", "*.py"))
                       + glob.glob(os.path.join(root, "kit", "vision", "*.py"))):
        try:
            strings = list(py_strings(open(path, encoding="utf-8").read()))
        except (SyntaxError, UnicodeDecodeError) as e:
            out.append(f"{_rel(path, root)}: cannot be read to check it ({type(e).__name__})")
            continue
        for line, s in strings:
            out += [f"{_rel(path, root)}:{n}: kit anim {w}" for n, w in _found(s, subs, line)]
    return out


class RouteText(unittest.TestCase):
    def test_every_kit_anim_word_a_model_reads_is_a_command(self):
        self.assertEqual(route_text_problems(), [])

    def test_the_subcommands_are_the_dispatchers(self):
        subs = subcommands(open(CMD, encoding="utf-8").read(), open(CMD_V32, encoding="utf-8").read())
        self.assertGreaterEqual(len(subs), 60, sorted(subs))
        self.assertTrue({"auto", "candidates", "play", "record", "taste", "usage", "verdict", "pose-from", "direct", "native"} <= subs, sorted(subs))
        self.assertFalse({"build", "tune"} & subs)

    def test_it_catches_the_two_dead_commands_the_route_card_named(self):
        subs = subcommands(open(CMD, encoding="utf-8").read(), open(CMD_V32, encoding="utf-8").read())
        old = ("nearly every clean build, which no setting fixes - fix the generator). A search, not a ship: the move ships "
               "through\n`kit anim build` with its locks.\n    `kit anim tune` rewrites a posed file per candidate: a posed "
               "move made after the rule cannot be tuned before")
        self.assertEqual(unknown(old, subs), ["build", "tune"])

    def test_punctuation_bold_and_line_breaks_never_hide_a_dead_word(self):
        subs = subcommands(open(CMD, encoding="utf-8").read(), open(CMD_V32, encoding="utf-8").read())
        for text in ("ships through kit anim build.", "**kit anim tune**", "run kit anim\nbuild", "kit anim build/tune",
                     "kit  anim build", "kit anim build]", "parallax anim build", "kit anim `build`", "kit anim 'build'",
                     "kit anim build"):
            self.assertTrue(unknown(text, subs), text)
        self.assertEqual(_found("one\ntwo kit anim\nbuild", subs), [(2, "build")])
        self.assertEqual(unknown("the clip kit anim\n\nbakes it - a new paragraph", subs), [])

    def test_luau_comments_are_blanked_and_strings_kept(self):
        src = ('local a = 1 -- kit anim rebuilds it\n--[[ kit anim nope\nkit anim nope ]]\n'
               'print("next: lune run kit anim gone -- not a comment")\nlocal b = [[ -- kit anim kept ]]\n')
        code = luau_code(src)
        self.assertEqual(code.count("\n"), src.count("\n"))
        self.assertNotIn("rebuilds", code)
        self.assertNotIn("nope", code)
        self.assertIn('"next: lune run kit anim gone -- not a comment"', code)
        self.assertIn("[[ -- kit anim kept ]]", code)

    def test_names_placeholders_flags_and_prose_after_a_code_span_are_not_subcommands(self):
        subs = subcommands(open(CMD, encoding="utf-8").read(), open(CMD_V32, encoding="utf-8").read())
        fine = ("lune run kit anim KatanaKesa, `kit anim <Name>`, f'lune run kit anim {name} --no-look', "
                "`kit anim` bakes it, kit anim sheet <Name>, parallax anim auto <Name>, lune run kit anim --help, "
                "kit anim pose-from <Ref> --as <Name>, each clip passes kit anim (its gates)")
        self.assertEqual(unknown(fine, subs), [])

    def test_docstrings_are_the_tools_own_notes_and_strings_are_what_it_prints(self):
        src = '"""kit anim bakes it (a note)"""\ndef f():\n    """kit anim runs it"""\n    return "next: lune run kit anim nope"\n'
        self.assertEqual([s for _n, s in py_strings(src)], ["next: lune run kit anim nope"])


if __name__ == "__main__":
    unittest.main()
