"""Migration assistant phase 5.4: VBScript (classic ASP) translated into C# that runs on DevAtlas.Migration/ClassicAsp.cs.

Every VBScript variable is a C# `dynamic`, and operators, conditions and conversions go through `VB.*`, which keeps the
Variant rules (Empty, Null, `+` on strings, `&`, `=` comparing a number with a numeric string, banker's rounding). Request,
Response, Server, Session and Application become the page's `Asp` context; ADODB, Scripting.Dictionary and the common
FileSystemObject calls become the runtime's classes (ADO runs on Dapper); other COM objects become an interface and a stub.

What the rules cannot translate is a `TODO(DevAtlas)` comment carrying the VBScript, so a person (or, when an owner switched
it on, the AI) can finish it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

KEYWORDS = {
    "if", "then", "else", "elseif", "end", "for", "to", "step", "next", "each", "in", "do", "loop", "while", "until", "wend", "select", "case",
    "dim", "redim", "preserve", "const", "set", "let", "call", "function", "sub", "class", "property", "get", "public", "private", "default",
    "exit", "with", "new", "nothing", "null", "empty", "true", "false", "and", "or", "not", "xor", "eqv", "imp", "is", "mod", "on", "error",
    "resume", "goto", "option", "explicit", "byval", "byref", "erase", "randomize", "me", "stop", "rem",
}
INTRINSICS = {"request", "response", "server", "session", "application", "err"}
# VBScript functions: lower -> name in VB.* (no-argument ones may be written without parentheses)
BUILTINS = {n.lower(): n for n in (
    "IsEmpty IsNull IsObject IsArray IsNumeric IsDate TypeName VarType Cat CStr CBool CInt CLng CByte CDbl CSng CCur CDate Int Fix Abs Sgn Sqr "
    "Exp Log Sin Cos Tan Atn Round Rnd Hex Oct Len Left Right Mid InStr InStrRev Replace LCase UCase Trim LTrim RTrim Space String StrReverse "
    "StrComp Split Join Filter Asc AscW Chr ChrW Escape Unescape Now Date Time Timer Year Month Day Hour Minute Second Weekday MonthName "
    "WeekdayName DateSerial TimeSerial DateValue TimeValue DateAdd DateDiff DatePart FormatDateTime FormatNumber FormatCurrency FormatPercent "
    "UBound LBound Array Eval Execute").split()}
NO_ARG_BUILTINS = {"now", "date", "time", "timer", "rnd"}
CONSTANTS = {n.lower(): n for n in (
    "vbCrLf vbNewLine vbCr vbLf vbTab vbNullString vbNullChar vbFormFeed vbVerticalTab vbBinaryCompare vbTextCompare vbUseDefault vbTrue vbFalse "
    "vbGeneralDate vbLongDate vbShortDate vbLongTime vbShortTime vbSunday vbMonday vbTuesday vbWednesday vbThursday vbFriday vbSaturday "
    "vbUseSystemDayOfWeek vbEmpty vbNull vbInteger vbLong vbSingle vbDouble vbCurrency vbDate vbString vbObject vbBoolean vbVariant vbByte vbArray "
    "vbObjectError vbOKOnly vbOKCancel vbYesNo adOpenForwardOnly adOpenKeyset adOpenDynamic adOpenStatic adLockReadOnly adLockPessimistic "
    "adLockOptimistic adLockBatchOptimistic adUseServer adUseClient adCmdText adCmdTable adCmdStoredProc adCmdUnknown adExecuteNoRecords "
    "adParamInput adParamOutput adParamInputOutput adParamReturnValue adEmpty adSmallInt adInteger adSingle adDouble adCurrency adDate adBSTR "
    "adBoolean adDecimal adTinyInt adBigInt adGUID adChar adWChar adNumeric adDBDate adDBTimeStamp adVarChar adLongVarChar adVarWChar "
    "adLongVarWChar adVarBinary adStateClosed adStateOpen ForReading ForWriting ForAppending").split()}
# members of the runtime's classes, so a.eof, rs.movenext and d.exists find the C# names (dynamic lookups are case sensitive)
KNOWN_MEMBERS = {n.lower(): n for n in (
    "ActiveConnection Source CursorType LockType CursorLocation PageSize CacheSize MaxRecords State EOF BOF RecordCount PageCount Fields "
    "AbsolutePage AbsolutePosition MoveNext MovePrevious MoveFirst MoveLast Move Close GetRows GetString AddNew Update Delete Open Execute "
    "BeginTrans CommitTrans RollbackTrans ConnectionString CommandTimeout ConnectionTimeout Provider CommandText CommandType Prepared "
    "Parameters CreateParameter Append Refresh Name Type Direction Size Value Count Item Keys Items Add Exists Remove RemoveAll CompareMode "
    "AtEndOfStream ReadAll ReadLine Write WriteLine FileExists FolderExists DeleteFile CreateFolder GetFileName GetExtensionName GetBaseName "
    "GetParentFolderName BuildPath GetTempName OpenTextFile CreateTextFile Number Description Raise Clear").split()}
# runtime members that are methods, so `rs.MoveNext` in an expression is still a call
KNOWN_METHODS = {"MoveNext", "MovePrevious", "MoveFirst", "MoveLast", "Close", "GetRows", "GetString", "AddNew", "Update", "Delete", "BeginTrans",
                 "CommitTrans", "RollbackTrans", "RemoveAll", "ReadAll", "ReadLine", "Refresh", "GetTempName", "Clear"}
INDEXED_PROPS = {"Fields", "Parameters"}   # rs.Fields("x"): an indexed property, not a method
SHIM_PROGIDS = {"adodb.connection": "new AdoConnection(Asp)", "adodb.recordset": "new AdoRecordset(Asp)", "adodb.command": "new AdoCommand(Asp)",
                "scripting.dictionary": "new VBDictionary()", "scripting.filesystemobject": "new FileSystemObject(Asp)"}
CS_RESERVED = {
    "abstract", "as", "base", "bool", "break", "byte", "case", "catch", "char", "checked", "class", "const", "continue", "decimal", "default", "delegate",
    "do", "double", "else", "enum", "event", "explicit", "extern", "false", "finally", "fixed", "float", "for", "foreach", "goto", "if", "implicit",
    "in", "int", "interface", "internal", "is", "lock", "long", "namespace", "new", "null", "object", "operator", "out", "override", "params",
    "private", "protected", "public", "readonly", "ref", "return", "sbyte", "sealed", "short", "sizeof", "stackalloc", "static", "string", "struct",
    "switch", "this", "throw", "true", "try", "typeof", "uint", "ulong", "unchecked", "unsafe", "ushort", "using", "virtual", "void", "volatile",
    "while", "dynamic", "var", "value", "async", "await", "record", "nameof", "when", "where", "yield",
}
# names the page model already has (PageModel, AspPageModel and what the generator adds): VBScript names that match get a trailing _
TAKEN = {n.lower() for n in (
    "Asp Err Main Run Page PageContext HttpContext Request Response RouteData ModelState User Url ViewData TempData MetadataProvider "
    "Content Redirect RedirectToPage RedirectToAction LocalRedirect File PhysicalFile NotFound BadRequest Unauthorized Forbid Challenge SignIn "
    "SignOut StatusCode Partial ViewComponent TryUpdateModelAsync TryValidateModel OnGet OnPost OnPageHandlerExecuting OnPageHandlerExecuted "
    "OnPageHandlerSelected OnPageHandlerExecutionAsync OnPageHandlerSelectionAsync Equals GetHashCode GetType ToString MemberwiseClone "
    "Finalize ReferenceEquals VB Ado System Microsoft DevAtlas Exception Math Convert Object String Array").split()}
TOKEN_RX = re.compile(r"""
 (?P<ws>[ \t]+)
|(?P<str>"(?:[^"\n]|"")*")
|(?P<date>\#[0-9][^#\n]*\#)
|(?P<hex>&[Hh][0-9A-Fa-f]+&?)
|(?P<num>\d+\.\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?|\d+(?:[eE][+-]?\d+)?)
|(?P<id>[A-Za-z_]\w*|\[[^\]\n]+\])
|(?P<op><>|<=|>=|=<|=>|[-+*/\\^&=<>(),.:])
""", re.X)


class TranslateError(Exception):
    pass


@dataclass
class Tok:
    kind: str
    text: str
    space: bool = False   # whitespace before it

    @property
    def low(self) -> str:
        return self.text.lower()


def tokenize(text: str) -> list[Tok]:
    out: list[Tok] = []
    i = 0
    space = False
    while i < len(text):
        m = TOKEN_RX.match(text, i)
        if not m:
            raise TranslateError(f"cannot read {text[i:i + 20]!r}")
        kind = m.lastgroup
        if kind == "ws":
            space = True
        else:
            t = m.group(0)
            if kind == "id" and t.startswith("["):
                t = t[1:-1]
            out.append(Tok(kind, t, space))
            space = False
        i = m.end()
    return out


def cs_string(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t").replace("\0", "\\0") + '"'


def cs_verbatim(s: str) -> str:
    return '@"' + s.replace('"', '""') + '"'


# ---------------------------------------------------------------- source text to statements

def strip_comment(line: str) -> str:
    """The line without its ' or Rem comment (outside string literals)."""
    q = False
    i = 0
    while i < len(line):
        c = line[i]
        if c == '"':
            q = not q
        elif not q and c == "'":
            return line[:i]
        elif not q and line[i:i + 3].lower() == "rem" and (i == 0 or line[i - 1] in " \t:") and (i + 3 == len(line) or line[i + 3] in " \t"):
            if not line[:i].strip() or line[:i].rstrip().endswith(":"):
                return line[:i]
        i += 1
    return line


def split_colons(line: str) -> list[str]:
    parts, q, cur = [], False, []
    for c in line:
        if c == '"':
            q = not q
        if c == ":" and not q:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


SINGLE_IF_RX = re.compile(r"^If\b(.*?)\bThen\b(.+)$", re.I | re.S)


def statements(code: str, first_line: int = 1) -> list[tuple[str, int]]:
    """VBScript code into (statement, line) pairs: comments dropped, `_` continuations joined, `:` split (single-line If kept whole)."""
    out = []
    lines = code.split("\n")
    i = 0
    while i < len(lines):
        start = i
        text = strip_comment(lines[i].rstrip("\r"))
        while re.search(r"(^|\s)_\s*$", text) and i + 1 < len(lines):
            i += 1
            text = re.sub(r"(^|\s)_\s*$", " ", text) + strip_comment(lines[i].rstrip("\r")).strip()
        i += 1
        text = text.strip()
        if not text:
            continue
        m = SINGLE_IF_RX.match(text)
        if m and strip_comment(m.group(2)).strip() and _quote_balanced(text[:m.start(2)]):
            out.append((text, first_line + start))
            continue
        for part in split_colons(text):
            out.append((part, first_line + start))
    return out


def _quote_balanced(s: str) -> bool:
    return s.count('"') % 2 == 0


# ---------------------------------------------------------------- names

@dataclass
class Proc:
    name: str
    kind: str                        # Function | Sub | PropertyGet | PropertyLet | PropertySet | Main
    params: list[tuple[str, bool]]   # (name, byref)
    body: list                       # statements: ("vb", text, file, line) | ("html", text, file, line) | ("write", expr, file, line)
    file: str
    line: int
    public: bool = True
    vb: str = ""                     # the VBScript, for stubs and the AI


@dataclass
class ClassDef:
    name: str
    file: str
    line: int
    fields: list[tuple[str, bool]] = field(default_factory=list)   # (name, public)
    procs: list[Proc] = field(default_factory=list)
    vb: str = ""


@dataclass
class Program:
    main: Proc
    procs: list[Proc]
    classes: list[ClassDef]
    consts: list[tuple[str, str]] = field(default_factory=list)


HEAD_RX = re.compile(r"^(?:(Public|Private)\s+)?(?:Default\s+)?(Function|Sub|Property\s+(?:Get|Let|Set))\s+(\w+)\s*(?:\((.*)\))?\s*$", re.I)
END_RX = re.compile(r"^End\s+(Function|Sub|Property|Class)\s*$", re.I)
CLASS_RX = re.compile(r"^Class\s+(\w+)\s*$", re.I)


def _params(text: str | None) -> list[tuple[str, bool]]:
    out = []
    for p in (text or "").split(","):
        p = p.strip()
        if not p:
            continue
        byref = not re.match(r"ByVal\b", p, re.I)
        name = re.sub(r"^(ByVal|ByRef)\s+", "", p, flags=re.I).replace("()", "").strip()
        out.append((name, byref))
    return out


def structure(items: list[tuple]) -> Program:
    """Hoist Function/Sub/Class out of the flow of statements, as VBScript does. items: ("vb"|"html"|"write", text, file, line)."""
    main = Proc("Main", "Main", [], [], items[0][2] if items else "", 1)
    procs: list[Proc] = []
    classes: list[ClassDef] = []
    cur_cls: ClassDef | None = None
    cur: Proc | None = None
    for it in items:
        kind, text, f, line = it
        if kind == "vb":
            m = HEAD_RX.match(text)
            e = END_RX.match(text)
            c = CLASS_RX.match(text)
            if c and cur is None and cur_cls is None:
                cur_cls = ClassDef(c.group(1), f, line, vb=text + "\n")
                continue
            if m and cur is None:
                k = re.sub(r"\s+", "", m.group(2).title())
                cur = Proc(m.group(3), {"Function": "Function", "Sub": "Sub", "PropertyGet": "PropertyGet", "PropertyLet": "PropertyLet",
                                        "PropertySet": "PropertySet"}[k], _params(m.group(4)), [], f, line, (m.group(1) or "Public").lower() == "public",
                           vb=text + "\n")
                continue
            if e and e.group(1).lower() != "class" and cur is not None:
                cur.vb += text + "\n"
                (cur_cls.procs if cur_cls else procs).append(cur)
                if cur_cls:
                    cur_cls.vb += cur.vb
                cur = None
                continue
            if e and e.group(1).lower() == "class" and cur_cls is not None:
                cur_cls.vb += text + "\n"
                classes.append(cur_cls)
                cur_cls = None
                continue
            if cur_cls is not None and cur is None:
                fm = re.match(r"^(Public|Private|Dim)\s+(.+)$", text, re.I)
                if fm:
                    for n in fm.group(2).split(","):
                        cur_cls.fields.append((n.strip().split("(")[0].strip(), fm.group(1).lower() != "private"))
                    cur_cls.vb += text + "\n"
                    continue
        if cur is not None:
            cur.body.append(it)
            cur.vb += (text if kind == "vb" else f"%>{text}<%" if kind == "html" else f"<%= {text} %>") + "\n"
        elif cur_cls is not None:
            cur_cls.vb += text + "\n"
        else:
            main.body.append(it)
            main.vb += (text if kind == "vb" else f"%>{text}<%" if kind == "html" else f"<%= {text} %>") + "\n"
    if cur is not None:
        procs.append(cur)
    if cur_cls is not None:
        classes.append(cur_cls)
    return Program(main, procs, classes)


# ---------------------------------------------------------------- translation

@dataclass
class Unit:
    """What a page knows while translating: its procedures, classes, globals and COM objects."""
    procs: dict[str, Proc]                 # lower -> proc
    classes: dict[str, ClassDef]           # lower -> class
    globals: dict[str, str]                # lower -> C# name
    consts: dict[str, str] = field(default_factory=dict)
    members: dict[str, str] = field(default_factory=lambda: dict(KNOWN_MEMBERS))
    com: dict[str, dict] = field(default_factory=dict)   # progid -> {name, methods:set, props:set}
    com_vars: dict[str, str] = field(default_factory=dict)  # lower var -> progid
    notes: list[str] = field(default_factory=list)


def cs_name(name: str) -> str:
    n = re.sub(r"\W", "_", name)
    if n.lower() in TAKEN:
        n += "_"
    if n.lower() in CS_RESERVED or n in CS_RESERVED:
        n = "@" + n
    return n


def com_class(progid: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"[^A-Za-z0-9]+", progid) if p) or "Com"


class Scope:
    """One method being translated."""

    def __init__(self, unit: Unit, proc: Proc, cls: ClassDef | None):
        self.unit = unit
        self.proc = proc
        self.cls = cls
        self.locals: dict[str, str] = {}
        self.with_stack: list[str] = []
        self.counter = 0
        self.oern = False
        self.cls_members = {}
        if cls:
            for n, _ in cls.fields:
                self.cls_members[n.lower()] = cs_name(n)
            for p in cls.procs:
                self.cls_members[p.name.lower()] = cs_name(p.name)
        for n, _ in proc.params:
            self.locals[n.lower()] = cs_name(n)

    def tmp(self, prefix: str) -> str:
        self.counter += 1
        return f"__{prefix}{self.counter}"

    # how to reach the page from here
    @property
    def page(self) -> str:
        return "Page." if self.cls else ""

    def var(self, name: str) -> str:
        low = name.lower()
        if low in self.locals:
            return self.locals[low]
        if self.cls and low in self.cls_members:
            return self.cls_members[low]
        if low in self.unit.consts:
            return self.page + self.unit.consts[low]
        if low in self.unit.globals:
            return self.page + self.unit.globals[low]
        if self.proc.kind != "Main":
            self.locals[low] = cs_name(name)   # VBScript: an undeclared name in a procedure is a local variable
            return self.locals[low]
        self.unit.globals[low] = cs_name(name)
        return self.unit.globals[low]


class Expr:
    """Recursive descent over one statement's tokens."""

    def __init__(self, toks: list[Tok], scope: Scope):
        self.t = toks
        self.i = 0
        self.s = scope

    def peek(self, k: int = 0) -> Tok | None:
        return self.t[self.i + k] if self.i + k < len(self.t) else None

    def at(self, *words: str) -> bool:
        p = self.peek()
        return p is not None and p.low in words

    def take(self) -> Tok:
        tok = self.peek()
        if tok is None:
            raise TranslateError("unexpected end of statement")
        self.i += 1
        return tok

    def expect(self, text: str) -> Tok:
        tok = self.take()
        if tok.low != text.lower():
            raise TranslateError(f"expected {text}, found {tok.text}")
        return tok

    def done(self) -> bool:
        return self.i >= len(self.t)

    # precedence: Imp < Eqv < Xor < Or < And < Not < comparison < & < +- < Mod < \ < */ < unary - < ^
    def expr(self) -> str:
        return self._binary(0)

    LEVELS = [("imp", "VB.Imp"), ("eqv", "VB.Eqv"), ("xor", "VB.Xor"), ("or", "VB.Or"), ("and", "VB.And")]

    def _binary(self, level: int) -> str:
        if level == len(self.LEVELS):
            return self.not_()
        word, fn = self.LEVELS[level]
        left = self._binary(level + 1)
        while self.at(word):
            self.take()
            left = f"{fn}({left}, {self._binary(level + 1)})"
        return left

    def not_(self) -> str:
        if self.at("not"):
            self.take()
            return f"VB.Not({self.not_()})"
        return self.compare()

    CMP = {"=": "VB.Eq", "<>": "VB.Ne", "<": "VB.Lt", ">": "VB.Gt", "<=": "VB.Le", ">=": "VB.Ge", "=<": "VB.Le", "=>": "VB.Ge"}

    def compare(self) -> str:
        left = self.concat()
        while True:
            p = self.peek()
            if p is None:
                return left
            if p.kind == "op" and p.text in self.CMP:
                self.take()
                left = f"{self.CMP[p.text]}({left}, {self.concat()})"
            elif p.low == "is":
                self.take()
                if self.at("nothing"):
                    self.take()
                    left = f"VB.IsNothing({left})"
                else:
                    left = f"VB.Is({left}, {self.concat()})"
            else:
                return left

    def concat(self) -> str:
        parts = [self.addsub()]
        while self.peek() is not None and self.peek().text == "&":
            self.take()
            parts.append(self.addsub())
        return parts[0] if len(parts) == 1 else f"VB.Cat({', '.join(parts)})"

    def addsub(self) -> str:
        left = self.mod()
        while self.peek() is not None and self.peek().text in ("+", "-"):
            op = self.take().text
            left = f"VB.{'Add' if op == '+' else 'Sub'}({left}, {self.mod()})"
        return left

    def mod(self) -> str:
        left = self.idiv()
        while self.at("mod"):
            self.take()
            left = f"VB.Mod({left}, {self.idiv()})"
        return left

    def idiv(self) -> str:
        left = self.muldiv()
        while self.peek() is not None and self.peek().text == "\\":
            self.take()
            left = f"VB.IDiv({left}, {self.muldiv()})"
        return left

    def muldiv(self) -> str:
        left = self.unary()
        while self.peek() is not None and self.peek().text in ("*", "/"):
            op = self.take().text
            left = f"VB.{'Mul' if op == '*' else 'Div'}({left}, {self.unary()})"
        return left

    def unary(self) -> str:
        p = self.peek()
        if p is not None and p.text == "-":
            self.take()
            q = self.peek()
            if q is not None and q.kind in ("num", "hex") and not (self.peek(1) is not None and self.peek(1).text == "^"):
                return "-" + self.literal(self.take())
            return f"VB.Neg({self.unary()})"
        if p is not None and p.text == "+":
            self.take()
            return self.unary()
        return self.pow()

    def pow(self) -> str:
        left = self.postfix()
        while self.peek() is not None and self.peek().text == "^":
            self.take()
            left = f"VB.Pow({left}, {self.unary()})"
        return left

    def literal(self, tok: Tok) -> str:
        if tok.kind == "num":
            return tok.text if not tok.text.startswith(".") else "0" + tok.text
        if tok.kind == "hex":
            return "0x" + tok.text[2:].rstrip("&")
        if tok.kind == "str":
            return cs_string(tok.text[1:-1].replace('""', '"'))
        if tok.kind == "date":
            return f"VB.CDate({cs_string(tok.text[1:-1])})"
        raise TranslateError(f"not a literal: {tok.text}")

    def args(self) -> list[str]:
        """( a, , b ) -> ["a", "null", "b"]; the "(" is next."""
        self.expect("(")
        out: list[str] = []
        if self.peek() is not None and self.peek().text == ")":
            self.take()
            return out
        while True:
            if self.peek() is not None and self.peek().text in (",", ")"):
                out.append("null")
            else:
                out.append(self.expr())
            t = self.take()
            if t.text == ")":
                return out
            if t.text != ",":
                raise TranslateError(f"expected , or ) and found {t.text}")

    def postfix(self, statement: bool = False) -> str:
        """A primary and its .member / (args) chain. statement=True stops before a spaced "(" (VBScript call arguments)."""
        tok = self.peek()
        if tok is None:
            raise TranslateError("missing value")
        if tok.text == "(":
            self.take()
            inner = self.expr()
            self.expect(")")
            return self.chain(f"({inner})", [], statement)
        if tok.kind in ("num", "hex", "str", "date"):
            return self.literal(self.take())
        if tok.text == ".":
            if not self.s.with_stack:
                raise TranslateError(".member outside With")
            return self.chain(self.s.with_stack[-1], [], statement)
        if tok.kind != "id":
            raise TranslateError(f"unexpected {tok.text}")
        low = tok.low
        if low in ("true", "false"):
            self.take()
            return low
        if low == "nothing" or low == "empty":
            self.take()
            return "null"
        if low == "null":
            self.take()
            return "DBNull.Value"
        if low == "me":
            self.take()
            return self.chain("this", [], statement)
        if low == "new":
            self.take()
            name = self.take()
            if name.low not in self.s.unit.classes:
                raise TranslateError(f"New {name.text}: not a class of this page")
            return f"new {cs_name(self.s.unit.classes[name.low].name)}({'Page' if self.s.cls else 'this'})"
        if low in KEYWORDS:
            raise TranslateError(f"unexpected {tok.text}")
        self.take()
        return self.head(tok, statement)

    def call_args(self, statement: bool) -> list[str] | None:
        p = self.peek()
        if p is not None and p.text == "(" and not (statement and p.space):
            return self.args()
        return None

    def members(self, statement: bool) -> list[tuple[str, list[str] | None]]:
        out = []
        while self.peek() is not None and self.peek().text == "." and self.peek(1) is not None and self.peek(1).kind == "id":
            self.take()
            name = self.take().text
            out.append((name, self.call_args(statement)))
        return out

    def head(self, tok: Tok, statement: bool) -> str:
        low = tok.low
        s = self.s
        args = self.call_args(statement)
        P = s.page
        if low in INTRINSICS:
            return self.intrinsic(low, args, statement)
        if low == s.proc.name.lower() and s.proc.kind in ("Function", "PropertyGet") and args is None:
            return "__ret"   # the function's own return value
        if low == "createobject" and args is not None:
            return self.chain(self.create(args), [], statement)
        if low in BUILTINS and low not in s.locals and low not in s.unit.globals:
            if args is None:
                if low not in NO_ARG_BUILTINS:
                    raise TranslateError(f"{tok.text} needs arguments")
                args = []
            if low in ("eval", "execute"):
                s.unit.notes.append(f"{tok.text}: VBScript text run at run time cannot be translated (TODO).")
            return self.chain(f"VB.{BUILTINS[low]}({', '.join(args)})", [], statement)
        if low in CONSTANTS and low not in s.locals and low not in s.unit.globals:
            return self.chain(f"VB.{CONSTANTS[low]}", [], statement)
        if s.cls and low in s.cls_members:
            proc = next((p for p in s.cls.procs if p.name.lower() == low), None)
            name = s.cls_members[low]
            if proc and proc.kind in ("Function", "Sub"):
                return self.chain(f"{name}({', '.join(args or [])})", [], statement)
            base = name
            return self.chain(f"VB.Index({base}, {', '.join(args)})" if args else base, [], statement)
        if low in s.unit.procs and low not in s.locals:
            proc = s.unit.procs[low]
            if proc is s.proc and proc.kind in ("Function", "PropertyGet") and args is None:
                return "__ret"   # the function's own return value
            return self.chain(f"{P}{cs_name(proc.name)}({', '.join(args or [])})", [], statement)
        base = s.var(tok.text)
        if args is not None:
            return self.chain(f"VB.Index({base}, {', '.join(args)})" if args else base, [], statement)
        return self.chain(base, [], statement)

    def chain(self, base: str, _unused, statement: bool) -> str:
        out = base
        for name, args in self.members(statement):
            canon = self.s.unit.members.setdefault(name.lower(), name)
            self._com_member(base, canon, args)
            if args is not None:
                if canon in INDEXED_PROPS:
                    out = f"VB.Index({out}.{canon}, {', '.join(args)})" if args else f"{out}.{canon}"
                else:
                    out = f"{out}.{canon}({', '.join(args)})"
            elif canon in KNOWN_METHODS and not self._next_is_assign():
                out = f"{out}.{canon}()"
            else:
                out = f"{out}.{canon}"
            while self.peek() is not None and self.peek().text == "(" and not (statement and self.peek().space):
                out = f"VB.Index({out}, {', '.join(self.args())})"
        return out

    def _next_is_assign(self) -> bool:
        p = self.peek()
        return p is not None and p.text == "="

    def _com_member(self, base: str, member: str, args) -> None:
        prog = self.s.unit.com_vars.get(base.lower().removeprefix("page."))
        if prog:
            info = self.s.unit.com[prog]
            (info["methods"] if args is not None or self._statement_call_here() else info["props"]).add(member)

    def _statement_call_here(self) -> bool:
        return False

    def create(self, args: list[str]) -> str:
        if len(args) != 1 or not re.fullmatch(r'"[^"\\]+"', args[0]):
            self.s.unit.notes.append("CreateObject with a computed ProgID (TODO).")
            return f"{self.s.page}Asp.CreateObject({', '.join(args)})"
        progid = args[0][1:-1]
        shim = SHIM_PROGIDS.get(progid.lower())
        if shim:
            return shim.replace("(Asp)", f"({self.s.page}Asp)")
        info = self.s.unit.com.setdefault(progid, {"name": com_class(progid), "methods": set(), "props": set()})
        return f"{self.s.page}Asp.CreateObject({cs_string(progid)})" if info else ""

    def intrinsic(self, low: str, args: list[str] | None, statement: bool) -> str:
        P = self.s.page
        mem = self.members(statement)
        first = mem[0] if mem else None
        rest = mem[1:]
        fn, fa = (first[0].lower(), first[1]) if first else (None, None)

        def more(base: str) -> str:
            out = base
            for name, a in rest:
                canon = self.s.unit.members.setdefault(name.lower(), name)
                out = f"{out}.{canon}({', '.join(a)})" if a is not None else (f"{out}.{canon}()" if canon in KNOWN_METHODS else f"{out}.{canon}")
            return out

        if low == "request":
            if args is not None and first is None:
                return f"{P}Asp.Request({', '.join(args)})"
            if fn in ("form", "querystring", "cookies", "servervariables"):
                name = {"form": "Form", "querystring": "QueryString", "cookies": "Cookies", "servervariables": "ServerVariables"}[fn]
                if fa:
                    return more(f"{P}Asp.{name}({', '.join(fa)})")
                if name in ("Form", "QueryString"):
                    return more(f"{P}Asp.{name}()")
            if fn == "totalbytes":
                return f"{P}Asp.TotalBytes"
            raise TranslateError("Request." + (first[0] if first else "?") + " is not translated")
        if low == "response":
            m = {"write": "Write", "redirect": "Redirect", "end": "End", "clear": "Clear", "flush": "Flush", "addheader": "AddHeader",
                 "appendtolog": "AppendToLog"}
            if fn in m:
                if not statement and fn != "write":
                    raise TranslateError("Response." + first[0] + " used as a value")
                return f"{P}Asp.{m[fn]}({', '.join(fa or [])})"
            props = {"contenttype": "ContentType", "charset": "Charset", "status": "Status", "buffer": "Buffer", "expires": "Expires",
                     "expiresabsolute": "ExpiresAbsolute", "cachecontrol": "CacheControl"}
            if fn in props and fa is None:
                return f"{P}Asp.{props[fn]}"
            if fn == "cookies" and fa:
                return f"{P}Asp.Cookies({', '.join(fa)})"
            raise TranslateError("Response." + (first[0] if first else "?") + " is not translated")
        if low == "server":
            if fn in ("htmlencode", "urlencode", "urlpathencode") and fa:
                return f"VB.{ {'htmlencode': 'HTMLEncode', 'urlencode': 'URLEncode', 'urlpathencode': 'URLPathEncode'}[fn] }({', '.join(fa)})"
            if fn == "mappath" and fa:
                return f"{P}Asp.MapPath({', '.join(fa)})"
            if fn == "createobject" and fa:
                return self.chain(self.create(fa), [], statement)
            if fn in ("transfer", "execute") and fa:
                self.s.unit.notes.append(f"Server.{first[0]}: translated as a redirect or a TODO; check it.")
                return f"{P}Asp.{'Transfer' if fn == 'transfer' else 'Execute'}({', '.join(fa)})"
            if fn == "scripttimeout":
                return f"{P}Asp.ScriptTimeout"
            raise TranslateError("Server." + (first[0] if first else "?") + " is not translated")
        if low in ("session", "application"):
            obj = f"{P}Asp.{'Session' if low == 'session' else 'Application'}"
            if args is not None and first is None:
                return f"{obj}[{', '.join(args)}]"
            if args is not None:
                return more(f"{obj}[{', '.join(args)}]") if False else self._dyn(f"{obj}[{', '.join(args)}]", mem)
            if fn == "contents" and fa:
                return f"{obj}[{', '.join(fa)}]"
            if fn == "contents" and rest and rest[0][0].lower() in ("remove", "removeall"):
                return f"{obj}.{rest[0][0].title().replace('all', 'All')}({', '.join(rest[0][1] or [])})"
            if fn in ("abandon", "lock", "unlock", "remove", "removeall") :
                name = {"abandon": "Abandon", "lock": "Lock", "unlock": "Unlock", "remove": "Remove", "removeall": "RemoveAll"}[fn]
                return f"{obj}.{name}({', '.join(fa or [])})"
            if fn in ("sessionid", "timeout", "lcid", "codepage"):
                return f"{obj}.{ {'sessionid': 'SessionID', 'timeout': 'Timeout', 'lcid': 'LCID', 'codepage': 'CodePage'}[fn] }"
            raise TranslateError(f"{low.title()}." + (first[0] if first else "?") + " is not translated")
        if low == "err":
            base = f"{P}Err"
            if first is None:
                return f"{base}.Number"
            m = {"number": "Number", "description": "Description", "source": "Source"}
            if fn in m:
                return f"{base}.{m[fn]}"
            if fn == "clear":
                return f"{base}.Clear()"
            if fn == "raise":
                return f"{base}.Raise({', '.join(fa or [])})"
            raise TranslateError("Err." + first[0] + " is not translated")
        raise TranslateError(low)

    def _dyn(self, base: str, mem) -> str:
        out = base
        for name, a in mem:
            canon = self.s.unit.members.setdefault(name.lower(), name)
            out = f"{out}.{canon}({', '.join(a)})" if a is not None else f"{out}.{canon}"
        return out


# ---------------------------------------------------------------- statements

@dataclass
class Emit:
    lines: list[str] = field(default_factory=list)
    owners: list[int | None] = field(default_factory=list)   # per line: the statement id it came from (None: structure)
    todos: int = 0


class Translator:
    """One method body: statements to C# lines. drop: statement ids that did not compile (now TODO comments)."""

    def __init__(self, scope: Scope, drop: set[int], ids: dict[int, int]):
        self.s = scope
        self.drop = drop
        self.ids = ids          # id(item) -> statement id
        self.out = Emit()
        self.depth = 2
        self.blocks: list[dict] = []

    def line(self, text: str, owner: int | None = None):
        self.out.lines.append("    " * self.depth + text if text else "")
        self.out.owners.append(owner)

    def todo(self, vb: str, why: str, owner: int | None):
        self.out.todos += 1
        self.line(f"// TODO(DevAtlas): {why}: {vb.strip()[:300]}", owner)

    def simple(self, cs: str, owner: int | None):
        """A simple statement, wrapped while On Error Resume Next is on."""
        if self.s.oern:
            self.line(f"try {{ {cs} }} catch (Exception __e) {{ {self.s.page}Err.Set(__e); }}", owner)
        else:
            self.line(cs, owner)

    def run(self, body: list) -> Emit:
        for it in body:
            sid = self.ids.get(id(it))
            kind, text, _f, _line = it
            if kind == "html":
                if text:
                    self.line(f"{self.s.page}Asp.WriteLiteral({cs_verbatim(text)});", sid)
                continue
            if sid in self.drop:
                self.todo(text if kind == "vb" else f"<%= {text} %>", "did not compile", sid)
                continue
            try:
                if kind == "write":
                    self.simple(f"{self.s.page}Asp.Write({Expr(tokenize(text), self.s).expr()});", sid)
                else:
                    self.statement(text, sid)
            except TranslateError as e:
                self.todo(text, f"not translated ({e})", sid)
        while self.blocks:
            b = self.blocks.pop()
            self.depth -= 1
            self.line(b["close"])
            self.todo("", f"block not closed in the VBScript ({b['kind']})", None)
        return self.out

    def open(self, kind: str, head: str, close: str, owner, **extra):
        self.line(head, owner)
        self.depth += 1
        self.blocks.append({"kind": kind, "close": close, **extra})

    def close(self, kind: str | tuple, owner, text: str | None = None):
        kinds = (kind,) if isinstance(kind, str) else kind
        if not self.blocks or self.blocks[-1]["kind"] not in kinds:
            raise TranslateError(f"End of a {kinds[0]} block that is not open")
        b = self.blocks.pop()
        self.depth -= 1
        self.line(text if text is not None else b["close"], owner)
        return b

    def cond(self, toks: list[Tok]) -> str:
        e = Expr(toks, self.s)
        c = e.expr()
        if not e.done():
            raise TranslateError(f"unexpected {e.peek().text}")
        return f"VB.Cond({c})"

    def expr_all(self, toks: list[Tok]) -> str:
        e = Expr(toks, self.s)
        c = e.expr()
        if not e.done():
            raise TranslateError(f"unexpected {e.peek().text}")
        return c

    def statement(self, text: str, sid: int):
        toks = tokenize(text)
        if not toks:
            return
        w = toks[0].low
        w2 = toks[1].low if len(toks) > 1 else ""
        s = self.s
        # ---- blocks
        if w == "if":
            m = SINGLE_IF_RX.match(text)
            then_i = next((i for i, t in enumerate(toks) if t.low == "then"), None)
            if then_i is None:
                raise TranslateError("If without Then")
            if then_i < len(toks) - 1:   # single-line If
                rest = text[m.start(2):] if m else ""
                else_m = _split_else(rest)
                self.line(f"if ({self.cond(toks[1:then_i])})", sid)
                self.line("{", sid)
                self.depth += 1
                for part in split_colons(else_m[0]):
                    self.statement(part, sid)
                self.depth -= 1
                self.line("}", sid)
                if else_m[1] is not None:
                    self.line("else", sid)
                    self.line("{", sid)
                    self.depth += 1
                    for part in split_colons(else_m[1]):
                        self.statement(part, sid)
                    self.depth -= 1
                    self.line("}", sid)
                return
            self.line(f"if ({self.cond(toks[1:then_i])})", sid)
            self.open("if", "{", "}", sid)
            return
        if w == "elseif":
            then_i = next((i for i, t in enumerate(toks) if t.low == "then"), len(toks))
            self.close("if", sid)
            self.line(f"else if ({self.cond(toks[1:then_i])})", sid)
            self.open("if", "{", "}", sid)
            return
        if w == "else" and len(toks) == 1:
            self.close("if", sid)
            self.line("else", sid)
            self.open("if", "{", "}", sid)
            return
        if w == "end" and w2 == "if":
            self.close("if", sid)
            return
        if w == "for" and w2 == "each":
            in_i = next((i for i, t in enumerate(toks) if t.low == "in"), None)
            if in_i is None:
                raise TranslateError("For Each without In")
            target = self._target(toks[2:in_i])
            tv = s.tmp("e")
            self.line(f"foreach (var {tv} in VB.Each({self.expr_all(toks[in_i + 1:])}))", sid)
            self.open("for", "{", "}", sid)
            self.line(f"{target} = {tv};", sid)
            return
        if w == "for":
            eq = next((i for i, t in enumerate(toks) if t.text == "="), None)
            to = next((i for i, t in enumerate(toks) if t.low == "to"), None)
            if eq is None or to is None:
                raise TranslateError("For without = or To")
            st = next((i for i, t in enumerate(toks) if t.low == "step"), None)
            var = self._target(toks[1:eq])
            to_v, st_v = s.tmp("to"), s.tmp("step")
            self.line("{", sid)
            self.depth += 1
            self.line(f"var {to_v} = (object)({self.expr_all(toks[to + 1:st] if st else toks[to + 1:])});", sid)
            self.line(f"var {st_v} = (object)({self.expr_all(toks[st + 1:]) if st else '1'});", sid)
            self.line(f"for ({var} = {self.expr_all(toks[eq + 1:to])}; VB.ForTest({var}, {to_v}, {st_v}); {var} = VB.Add({var}, {st_v}))", sid)
            self.blocks.append({"kind": "outer", "close": "}"})
            self.open("for", "{", "}", sid)
            return
        if w == "next":
            self.close("for", sid)
            if self.blocks and self.blocks[-1]["kind"] == "outer":
                self.close("outer", sid)
            return
        if w == "do":
            if w2 == "while":
                self.line(f"while ({self.cond(toks[2:])})", sid)
                self.open("do", "{", "}", sid, post=False)
            elif w2 == "until":
                self.line(f"while (!{self.cond(toks[2:])})", sid)
                self.open("do", "{", "}", sid, post=False)
            else:
                self.line("do", sid)
                self.open("do", "{", "} while (true);", sid, post=True)
            return
        if w == "loop":
            b = self.blocks[-1] if self.blocks else None
            if b is None or b["kind"] != "do":
                raise TranslateError("Loop without Do")
            if w2 in ("while", "until"):
                c = self.cond(toks[2:])
                self.close("do", sid, f"}} while ({'!' if w2 == 'until' else ''}{c});")
            else:
                self.close("do", sid)
            return
        if w == "while":
            self.line(f"while ({self.cond(toks[1:])})", sid)
            self.open("while", "{", "}", sid)
            return
        if w == "wend":
            self.close("while", sid)
            return
        if w == "select" and w2 == "case":
            v = s.tmp("sel")
            self.line("{", sid)
            self.depth += 1
            self.line(f"var {v} = (object)({self.expr_all(toks[2:])});", sid)
            self.blocks.append({"kind": "select", "close": "}", "var": v, "cases": 0})
            return
        if w == "case":
            sel = next((b for b in reversed(self.blocks) if b["kind"] in ("select", "case")), None)
            if not self.blocks or self.blocks[-1]["kind"] not in ("select", "case"):
                raise TranslateError("Case outside Select Case")
            if self.blocks[-1]["kind"] == "case":
                self.close("case", sid)
            sel = self.blocks[-1]
            if w2 == "else":
                self.line("else" if sel["cases"] else "if (true)", sid)
            else:
                self.line(f"{'else if' if sel['cases'] else 'if'} ({self._case(toks[1:], sel['var'])})", sid)
            sel["cases"] += 1
            self.open("case", "{", "}", sid)
            return
        if w == "end" and w2 == "select":
            if self.blocks and self.blocks[-1]["kind"] == "case":
                self.close("case", sid)
            self.close("select", sid)
            return
        if w == "with":
            v = s.tmp("w")
            self.line("{", sid)
            self.depth += 1
            self.line(f"var {v} = {self.expr_all(toks[1:])};", sid)
            s.with_stack.append(v)
            self.blocks.append({"kind": "with", "close": "}"})
            return
        if w == "end" and w2 == "with":
            self.close("with", sid)
            s.with_stack.pop()
            return
        # ---- simple statements
        if w == "option" or w == "randomize" and len(toks) == 1:
            if w == "randomize":
                self.simple("VB.Randomize();", sid)
            return
        if w == "on" and w2 == "error":
            if len(toks) > 2 and toks[2].low == "resume":
                s.oern = True
                self.line("// On Error Resume Next: each statement below keeps going after an error, with the error in Err", sid)
                return
            if len(toks) > 3 and toks[2].low == "goto" and toks[3].text == "0":
                s.oern = False
                self.line("// On Error GoTo 0", sid)
                return
            raise TranslateError("On Error GoTo <label>")
        if w == "exit":
            what = w2
            if what in ("for", "do"):
                self.line("break;", sid)
            elif what in ("function", "property") and s.proc.kind in ("Function", "PropertyGet"):
                self.line("return __ret;", sid)
            elif what in ("sub", "function", "property"):
                self.line("return;", sid)
            else:
                raise TranslateError("Exit " + what)
            return
        if w in ("dim", "redim", "const", "public", "private") and not (w in ("public", "private") and w2 in ("function", "sub", "property")):
            self.declare(toks, sid)
            return
        if w == "erase":
            for name in [t for t in toks[1:] if t.kind == "id"]:
                v = s.var(name.text)
                self.simple(f"{v} = VB.Erase({v});", sid)
            return
        if w == "stop":
            return
        if w == "call":
            e = Expr(toks[1:], s)
            c = e.postfix()
            if not e.done():
                raise TranslateError(f"unexpected {e.peek().text}")
            self.simple(self._as_call(c) + ";", sid)
            return
        if w in ("goto",) or w.endswith(":"):
            raise TranslateError("GoTo")
        if w in ("set", "let"):
            toks = toks[1:]
        self.assign_or_call(toks, sid)

    def _case(self, toks: list[Tok], var: str) -> str:
        parts, cur, depth = [], [], 0
        for t in toks:
            if t.text == "(":
                depth += 1
            elif t.text == ")":
                depth -= 1
            if t.text == "," and depth == 0:
                parts.append(cur)
                cur = []
            else:
                cur.append(t)
        parts.append(cur)
        conds = []
        plain = []
        for p in parts:
            if p and p[0].low == "is":
                op = p[1].text
                if op not in Expr.CMP:
                    raise TranslateError("Case Is " + op)
                conds.append(f"VB.Cond({Expr.CMP[op]}({var}, {self.expr_all(p[2:])}))")
                continue
            to = next((i for i, t in enumerate(p) if t.low == "to"), None)
            if to is not None:
                conds.append(f"VB.Between({var}, {self.expr_all(p[:to])}, {self.expr_all(p[to + 1:])})")
            else:
                plain.append(self.expr_all(p))
        if plain:
            conds.insert(0, f"VB.CaseMatch({var}, {', '.join(plain)})")
        return " || ".join(conds)

    def _target(self, toks: list[Tok]) -> str:
        e = Expr(toks, self.s)
        c = e.postfix()
        if not e.done():
            raise TranslateError("loop variable")
        return c

    def declare(self, toks: list[Tok], sid: int):
        s = self.s
        w = toks[0].low
        i = 1
        preserve = False
        if w == "redim" and len(toks) > 1 and toks[1].low == "preserve":
            preserve = True
            i = 2
        if w == "const" or (w in ("public", "private") and len(toks) > 1 and toks[1].low == "const"):
            if toks[1].low == "const":
                i = 2
            items = _split_top(toks[i:])
            for it in items:
                if len(it) < 3 or it[1].text != "=":
                    raise TranslateError("Const")
                name = s.var(it[0].text) if s.proc.kind != "Main" else s.unit.globals.setdefault(it[0].low, cs_name(it[0].text))
                self.simple(f"{name} = {self.expr_all(it[2:])};", sid)
            return
        for it in _split_top(toks[i:]):
            if not it or it[0].kind != "id":
                raise TranslateError("Dim")
            low = it[0].low
            if s.proc.kind != "Main":
                s.locals.setdefault(low, cs_name(it[0].text))
                name = s.locals[low]
            else:
                name = s.var(it[0].text)
            if len(it) > 1 and it[1].text == "(":
                e = Expr(it[1:], s)
                dims = e.args()
                if w == "redim":
                    self.simple(f"{name} = VB.ReDim({name}, {'true' if preserve else 'false'}{''.join(', ' + d for d in dims)});", sid)
                elif dims:
                    self.simple(f"{name} = VB.NewArray({', '.join(dims)});", sid)

    def _as_call(self, c: str) -> str:
        """A value used as a statement: Index(...) on a procedure name or a member read become calls."""
        if c.startswith("VB.Index(") or not c.endswith(")"):
            if re.fullmatch(r"(Page\.)?[\w@]+", c):
                return c + "()"
            if re.search(r"\.\w+$", c):
                return c + "()"
            raise TranslateError("not a call")
        return c

    def assign_or_call(self, toks: list[Tok], sid: int):
        s = self.s
        e = Expr(toks, s)
        lhs_start = e.i
        first = e.peek()
        lhs = e.postfix(statement=True)
        if not e.done() and e.peek().text == "=":
            e.take()
            rhs = e.expr()
            if not e.done():
                raise TranslateError(f"unexpected {e.peek().text}")
            if re.search(r'"\s*(SELECT|INSERT|UPDATE|DELETE|EXEC)\b', rhs, re.I) and re.search(r"Asp\.(Request|Form|QueryString|Cookies)\(", rhs):
                self.line("// TODO(DevAtlas): SQL built from request values (SQL injection): use an AdoCommand with ? parameters", sid)
                self.out.todos += 1
                s.unit.notes.append("SQL built from request values; marked with a TODO.")
            self.simple(self._assign(toks[lhs_start:e.i], lhs, rhs, first) + ";", sid)
            return
        # a call: F a, b  |  obj.M a, b  |  F(a)  |  obj.M
        rest = toks[e.i:]
        args: list[str] = []
        if rest:
            for part in _split_top(rest):
                args.append(self.expr_all(part) if part else "null")
        self.simple(self._call(lhs, args, first) + ";", sid)

    def _call(self, c: str, args: list[str], first: Tok) -> str:
        out = self._call_text(c, args, first)
        m = re.match(r"(?:Page\.)?([\w@]+)\.(\w+)\(", out)
        if m and m.group(1).lower() in self.s.unit.com_vars:
            self.s.unit.com[self.s.unit.com_vars[m.group(1).lower()]]["methods"].add(m.group(2))
        return out

    def _call_text(self, c: str, args: list[str], first: Tok) -> str:
        s = self.s
        low = first.low
        # Response.Write "x", Session.Abandon, rs.MoveNext, MySub a, b
        if c.endswith("()") and args:
            return c[:-1] + ", ".join(args) + ")"
        if args:
            if re.fullmatch(r"(Page\.)?Asp\.\w+\(\)", c):
                return c[:-1] + ", ".join(args) + ")"
            if re.search(r"(^|\.)[\w@]+$", c):
                return f"{c}({', '.join(args)})"
            if c.startswith("VB.Index(") and c.endswith(")"):   # Sub (a), b  -> Sub(a, b)
                inner = c[len("VB.Index("):-1]
                head, _, a0 = inner.partition(", ")
                return f"{head}({a0}, {', '.join(args)})"
            raise TranslateError("call")
        if low in s.unit.procs or (s.cls and low in s.cls_members):
            if c.startswith("VB.Index("):
                inner = c[len("VB.Index("):-1]
                head, _, a0 = inner.partition(", ")
                return f"{head}({a0})"
            return c if c.endswith(")") else c + "()"
        if re.fullmatch(r"(Page\.)?Asp\.\w+\(.*\)", c) or c.endswith(")") and not c.startswith("VB.Index("):
            return c
        if re.search(r"\.\w+$", c):
            return c + "()"
        if c.startswith("VB.Index(") and "." in c.split("(", 1)[1].split(",")[0]:
            inner = c[len("VB.Index("):-1]
            head, _, a0 = inner.partition(", ")
            return f"{head}({a0})"
        raise TranslateError("not a statement")

    def _assign(self, toks: list[Tok], lhs: str, rhs: str, first: Tok) -> str:
        s = self.s
        low = first.low
        # function return value
        if low == s.proc.name.lower() and s.proc.kind in ("Function", "PropertyGet") and len(toks) == 1:
            return f"__ret = {rhs}"
        m = re.fullmatch(r"VB\.Index\((.+?), (.+)\)", lhs, re.S)
        if m and _balanced(m.group(1)):
            return f"VB.SetIndex({m.group(1)}, new object[] {{ {m.group(2)} }}, {rhs})"
        m = re.fullmatch(r"((?:Page\.)?Asp)\.Cookies\((.+)\)", lhs, re.S)
        if m:
            return f"{m.group(1)}.SetCookie({m.group(2)}, {rhs})"
        m = re.fullmatch(r"(.+)\.Item\((.+)\)", lhs, re.S)
        if m and _balanced(m.group(1)):
            return f"VB.SetIndex({m.group(1)}, new object[] {{ {m.group(2)} }}, {rhs})"
        if re.fullmatch(r"(Page\.)?Asp\.(ContentType|Charset|Status)", lhs):
            return f"{lhs} = VB.CStr({rhs})"
        if re.fullmatch(r"(Page\.)?Asp\.(ScriptTimeout|Session\.Timeout|Session\.LCID|Session\.CodePage)", lhs):
            return f"{lhs} = VB.CInt({rhs})"
        if lhs.endswith(")") and not lhs.endswith("]"):
            raise TranslateError("assignment to a call")
        # remember COM objects by variable, for their interfaces
        cm = re.fullmatch(r'(?:Page\.)?Asp\.CreateObject\("([^"]+)"\)', rhs)
        if cm:
            s.unit.com_vars[lhs.lower().removeprefix("page.")] = cm.group(1)
        return f"{lhs} = {rhs}"


def _balanced(s: str) -> bool:
    d = 0
    q = False
    for c in s:
        if c == '"':
            q = not q
        elif not q:
            d += c == "("
            d -= c == ")"
            if d < 0:
                return False
    return d == 0 and not q


def _split_top(toks: list[Tok]) -> list[list[Tok]]:
    parts, cur, depth = [], [], 0
    for t in toks:
        if t.text == "(":
            depth += 1
        elif t.text == ")":
            depth -= 1
        if t.text == "," and depth == 0:
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    parts.append(cur)
    return parts


def _split_else(rest: str) -> tuple[str, str | None]:
    """The then-part and else-part of a single-line If (Else outside strings)."""
    q = False
    for i in range(len(rest)):
        if rest[i] == '"':
            q = not q
        if not q and re.match(r"(?i)(^|\s)Else(\s|$)", rest[max(0, i - 1):i + 5]) and rest[i:i + 4].lower() == "else":
            return rest[:i].rstrip(), rest[i + 4:].strip()
    end_if = re.search(r"(?i)\s+End\s+If\s*$", rest)
    return (rest[:end_if.start()] if end_if else rest), None
