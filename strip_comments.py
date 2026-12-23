"""Takes the comments out of a built page (build.py runs it on the hours page and on /map/, whose source is a quarter comments). Only comments go: in
JavaScript everything that can hold a "//" or a "/*" without being one (strings, templates and the code inside them, regular
expressions) is read as what it is, and where a "/" could be a division or a regular expression and this file can't tell, the
build stops. tools/check.py (check_strip) compares the code before and after, token by token, with a real parser."""
import re
import sys

# One token of JavaScript that isn't a template, a "/" or a bracket. A string can't hold a line end.
_TOK = re.compile(r"""(?P<space>[ \t\r]+)|(?P<nl>\n)|(?P<line>//[^\n]*)|(?P<block>/\*.*?\*/)|(?P<str>'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")"""
                  r"""|(?P<word>[\w$#\u0080-\uffff]+)|(?P<op>\+\+|--|=>|\?\.|[^\s\w$/`'"])""", re.S)
_RE = re.compile(r"/(?![/*])(?:[^/\\\[\n]|\\[^\n]|\[(?:[^\]\\\n]|\\[^\n])*\])+/\w*")
_TPL = re.compile(r"(?:[^`\\$]|\\.|\$(?!\{))*", re.S)
# A "/" after one of these words starts a regular expression; after any other word, a number or a closing bracket it divides.
_BEFORE_RE = set("return typeof case in delete void throw new else do instanceof".split())
_EITHER = {"of", "await", "yield"}   # a word of the language in one place and a name in another
_HEADS = {"if", "while", "for", "with"}   # "if(x) /re/": the ")" of these ends a head, not a value


def _stop(s, i, why):
    sys.exit(f"strip_comments: {why}, near {s[max(0, i - 40):i + 40]!r}")


def js(s: str) -> str:
    """The script s without its comments. A comment that is a line of its own goes with its line; one that holds a line end leaves one
    (JavaScript can end a statement there), any other a space where two words would touch."""
    out, i, last, prev = [], 0, "", ""   # last: the last token that isn't space or a comment; prev: the one before
    stack = []                           # open brackets: "(" , "h(" (an if / while / for head), "[", "{", or "${" of a template
    ended = ""                           # what the last ")" closed

    def push(t):
        nonlocal last, prev
        prev, last = last, t
        out.append(t)

    def template(i):   # i: just after "`" or the "}" of a "${...}"
        m = _TPL.match(s, i)
        out.append(m.group(0))
        j = m.end()
        if s.startswith("${", j):
            stack.append("${")
            push("${")
            return j + 2
        if s[j:j + 1] != "`":
            _stop(s, i, "a template without its end")
        push("`")
        return j + 1

    while i < len(s):
        c = s[i]
        if c == "`":
            out.append("`")
            i = template(i + 1)
            continue
        if c == "/" and s[i + 1:i + 2] not in ("/", "*"):
            # "." too: the end of a number (1./2), or of "..." before a regular expression.
            if last in ("}", "++", "--", ".") or last in _EITHER and prev not in (".", "?."):
                _stop(s, i, 'a "/" that could be a division or a regular expression (put it after a bracket or a name)')
            # After a value it divides: a name, a number, a string, a template, a regular expression ("re"), or what "]" or ")" closed.
            if last[:1] in ("`", "]", "'", '"') or last == ")" and ended != "h(" \
                    or re.match(r"[\w$#\u0080-\uffff]", last) and (last not in _BEFORE_RE or prev in (".", "?.")):
                push("/")
                i += 1
                continue
            m = _RE.match(s, i)
            if not m:
                _stop(s, i, "a regular expression without its end")
            out.append(m.group(0))
            prev, last = "/", "re"
            i = m.end()
            continue
        m = _TOK.match(s, i)
        if not m:
            _stop(s, i, "code this can't read")
        t, kind, i = m.group(0), m.lastgroup, m.end()
        if kind in ("space", "nl"):
            out.append(t)
        elif kind in ("line", "block"):
            before = out.pop() if out and out[-1].strip(" \t\r") == "" and out[-1] else ""
            alone = not out or out[-1].endswith("\n")
            rest = re.compile(r"[ \t\r]*(\n|$)").match(s, i)
            if alone and rest:
                i = rest.end()         # its whole line
            elif rest:
                i = rest.start(1)      # the end of a line: with the space before it
            elif "\n" in t:
                out.append("\n")
            else:
                out.append(before or ("" if s[i:i + 1].isspace() else " "))
        else:
            if t == "(":
                stack.append("h(" if last in _HEADS and prev not in (".", "?.") else "(")
            elif t in ("[", "{"):
                stack.append(t)
            elif t in (")", "]", "}"):
                if not stack:
                    _stop(s, i, "a closing bracket too many")
                ended = stack.pop()
                if {"(": ")", "h(": ")", "[": "]", "{": "}", "${": "}"}[ended] != t:
                    _stop(s, i, "brackets that don't match")
                if ended == "${":
                    out.append("}")
                    i = template(i)
                    continue
            push(t)
    if stack:
        _stop(s, len(s), "a bracket without its end")
    return "".join(out)


def css(s: str) -> str:
    """The style sheet s without its comments, never inside a string or a url()."""
    def one(m):
        if m.group("own"):
            return ""
        if not m.group("c"):
            return m.group(0)
        a, b = s[m.start() - 1:m.start()], s[m.end():m.end() + 1]
        return "" if not a or not b or re.match(r"[\s{};,]", a) or re.match(r"[\s{};,]", b) else "/**/"
    return re.sub(r"""(?P<own>(?m:^)[ \t]*/\*(?:(?!\*/).)*\*/[ \t]*\n)|(?P<c>/\*.*?\*/)|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|url\([^)]*\)""",
                  one, s, flags=re.S)


def markup(s: str) -> str:
    return re.sub(r"(?m:^)[ \t]*<!--.*?-->[ \t]*\n|<!--.*?-->", "", s, flags=re.S)


def page(t: str) -> str:
    """The whole page: its scripts, its styles and the markup around them, each by its own rules."""
    out = []
    for i, x in enumerate(re.split(r"(<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>)", t, flags=re.S)):
        if i % 2 == 0:
            out.append(markup(x))
            continue
        a, body, z = re.fullmatch(r"(<\w+[^>]*>)(.*)(</\w+>)", x, re.S).groups()
        out.append(a + (css if a.startswith("<style") else js)(body) + z)
    return "".join(out)
