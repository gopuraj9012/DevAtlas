"""Migration assistant phase 5.4: classic ASP (VBScript) translated into a .NET 10 Razor Pages project."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from migration_assistant import ai as ai_mod
from migration_assistant import classic, runner
from migration_assistant import vbscript as vbs

FIXTURE = Path(__file__).parent / "fixtures" / "classic_shop"
SITE = [{"path": "ShopAsp", "kind": "Classic ASP site"}]


def _vb(code: str, procs: str = "") -> str:
    """Main of a snippet, translated."""
    items = [("vb", t, "t.asp", n) for t, n in vbs.statements(procs + "\n" + code)]
    prog = vbs.structure(items)
    unit = vbs.Unit({p.name.lower(): p for p in prog.procs}, {c.name.lower(): c for c in prog.classes}, {})
    scope = vbs.Scope(unit, prog.main, None)
    em = vbs.Translator(scope, set(), {id(it): n for n, it in enumerate(prog.main.body)}).run(prog.main.body)
    return "\n".join(x.strip() for x in em.lines)


def test_statements_split():
    st = vbs.statements('a = 1 : b = "x:y" \' comment\nc = a & _\n  b\nIf a = 1 Then b = 2 : c = 3 Else c = 4\nRem old\n', 1)
    assert [s for s, _ in st] == ['a = 1', 'b = "x:y"', "c = a & b", "If a = 1 Then b = 2 : c = 3 Else c = 4"]
    assert [n for _, n in st] == [1, 1, 2, 4]


def test_expressions():
    cs = _vb('x = "a" & y & 1 + 2 * 3\nz = Not x Is Nothing And y <> "q"\nw = -2 ^ 2 Mod 3\nv = Len(Trim(Request.Form("n"))) >= 3\nu = #1/2/2003#\nt = &HFF')
    assert 'x = VB.Cat("a", y, VB.Add(1, VB.Mul(2, 3)));' in cs
    assert 'z = VB.And(VB.Not(VB.IsNothing(x)), VB.Ne(y, "q"));' in cs
    assert "w = VB.Mod(VB.Neg(VB.Pow(2, 2)), 3);" in cs
    assert 'v = VB.Ge(VB.Len(VB.Trim(Asp.Form("n"))), 3);' in cs
    assert 'u = VB.CDate("1/2/2003");' in cs and "t = 0xFF;" in cs


def test_control_flow():
    cs = _vb('For i = 10 To 1 Step -2\n If i = 4 Then Exit For\nNext\nFor Each k In d.Keys\n Response.Write k\nNext\n'
             'Do Until rs.EOF\n rs.MoveNext\nLoop\nDo\n n = n + 1\nLoop While n < 3\n'
             'Select Case n\n Case 1, 2: a = 1\n Case 3 To 5\n a = 2\n Case Is > 9\n a = 3\n Case Else\n a = 4\nEnd Select\n'
             'With rs\n .MoveFirst\n x = .Fields("Id").Value\nEnd With\nOn Error Resume Next\nx = 1 / 0\nOn Error GoTo 0')
    assert "for (i = 10; VB.ForTest(i, __to1, __step2); i = VB.Add(i, __step2))" in cs and "var __step2 = (object)(-2);" in cs and "break;" in cs
    assert "foreach (var __e3 in VB.Each(d.Keys))" in cs and "k = __e3;" in cs
    assert "while (!VB.Cond(rs.EOF))" in cs and "rs.MoveNext();" in cs and "} while (VB.Cond(VB.Lt(n, 3)));" in cs
    assert "if (VB.CaseMatch(__sel4, 1, 2))" in cs and "else if (VB.Between(__sel4, 3, 5))" in cs and "else if (VB.Cond(VB.Gt(__sel4, 9)))" in cs
    assert "__w5.MoveFirst();" in cs and 'x = VB.Index(__w5.Fields, "Id").Value;' in cs
    assert "try { x = VB.Div(1, 0); } catch (Exception __e) { Err.Set(__e); }" in cs


def test_intrinsics_and_objects():
    cs = _vb('Set conn = Server.CreateObject("ADODB.Connection")\nconn.Open "dsn"\nSet rs = conn.Execute("SELECT 1")\nx = rs("Name")\n'
             'Session("u") = Request("name")\nApplication.Lock\nResponse.Cookies("c") = "v"\nResponse.ContentType = "text/plain"\n'
             'Set d = CreateObject("Scripting.Dictionary")\nd("k") = 1\nd.Item("j") = 2\nSet m = Server.CreateObject("Acme.Thing")\nm.Go 1, 2\n'
             'Response.Redirect "a.asp"\nx = Server.MapPath("/data")\nResponse.End\nsql = "SELECT * FROM t WHERE id=" & Request.QueryString("id")')
    assert "conn = new AdoConnection(Asp);" in cs and 'conn.Open("dsn");' in cs and 'x = VB.Index(rs, "Name");' in cs
    assert 'Asp.Session["u"] = Asp.Request("name");' in cs and "Asp.Application.Lock();" in cs and 'Asp.SetCookie("c", "v");' in cs
    assert 'Asp.ContentType = VB.CStr("text/plain");' in cs and 'VB.SetIndex(d, new object[] { "k" }, 1);' in cs and 'VB.SetIndex(d, new object[] { "j" }, 2);' in cs
    assert 'm = Asp.CreateObject("Acme.Thing");' in cs and "m.Go(1, 2);" in cs
    assert 'Asp.Redirect("a.asp");' in cs and 'x = Asp.MapPath("/data");' in cs and "Asp.End();" in cs
    assert "// TODO(DevAtlas): SQL built from request values" in cs


def test_procedures_and_unknowns():
    cs = _vb("Call Show(1)\nShow 2\nx = Twice(3)\nGoTo done\nx = Eval(\"1+1\")",
             "Function Twice(n)\n Twice = n * 2\nEnd Function\nSub Show(v)\n Response.Write v\nEnd Sub")
    assert "Show(1);" in cs and "Show(2);" in cs and "x = Twice(3);" in cs
    assert "// TODO(DevAtlas): not translated (GoTo): GoTo done" in cs
    assert 'x = VB.Eval("1+1");' in cs


def test_read_items_inlines_includes():
    files = {"a.asp": '<!--#include file="inc/x.inc"-->\n<p><%= v %></p>\n<!--#include virtual="/inc/y.inc"--><!--#include file="nope.inc"-->',
             "inc/x.inc": "<% v = 1 %>", "inc/y.inc": "<b>y</b>"}
    notes: list = []
    items = classic.read_items("a.asp", files, (), notes)
    assert [(k, t) for k, t, _f, _l in items][:4] == [("vb", "v = 1"), ("html", "\n<p>"), ("write", "v"), ("html", "</p>\n")]
    assert ("html", "<b>y</b>", "inc/y.inc", 1) in items and any("nope.inc" in n for n in notes)


def _base(tmp_path) -> Path:
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    return base


def _ok(project):
    return True, [], ""


def test_generate_site(tmp_path):
    base = _base(tmp_path)
    ch, notes, rep = classic.translate_sites(base, SITE, builder=_ok)
    new = base / "src.net10/ShopAsp"
    site = rep["sites"][0]
    assert site["build_ok"] and site["todos"] == 1 and site["com"] == ["Corner.Mailer"]                  # the one TODO: SQL from the query string
    assert sorted(p["route"] for p in site["pages"]) == ["/admin/report.asp", "/contact.asp", "/default.asp", "/login.asp", "/products.asp", "/thanks.asp"]
    assert (new / "Pages/admin/report.cshtml").read_text(encoding="utf-8").startswith('@page "/admin/report.asp"\n@model ShopAsp.Pages.Admin.ReportModel')
    contact = (new / "Pages/contact.cshtml.cs").read_text(encoding="utf-8")
    assert "public class ContactModel : AspPageModel" in contact and "public IActionResult OnPost() => Run(Main);" in contact
    assert "// DevAtlas: Main from contact.asp line 1 (rules)" in contact and "// DevAtlas: FormatPrice from includes/common.inc line 5 (rules)" in contact
    assert "try { mailer.Send(email, d.Item(topic)); } catch (Exception __e) { Err.Set(__e); }" in contact
    report = (new / "Pages/admin/report.cshtml.cs").read_text(encoding="utf-8")
    assert "private sealed class Counter" in report and "get => PropGet_Total();" in report and "c = new Counter(this);" in report
    assert "count_ = VB.Add(count_, n);" in report and "RequireLogin();" in report
    assert "TODO(DevAtlas): SQL built from request values" in (new / "Pages/products.cshtml.cs").read_text(encoding="utf-8")
    g = (new / "GlobalAsa.cs").read_text(encoding="utf-8")
    assert "public sealed class GlobalAsa : IAspGlobal" in g and 'Asp.Application["Visits"] = VB.Add(Asp.Application["Visits"], 1);' in g
    com = (new / "Com/ICornerMailer.cs").read_text(encoding="utf-8")
    assert "dynamic Subject { get; set; }" in com and "dynamic Send(params object[] args);" in com and "class CornerMailerStub : ICornerMailer" in com
    prog = (new / "Program.cs").read_text(encoding="utf-8")
    assert 'o.Conventions.AddPageRoute("/default", "");' in prog and "AddTransient<IAspGlobal, GlobalAsa>()" in prog
    assert 'new ComObjects().Add<ICornerMailer>("Corner.Mailer")' in prog and "app.UseSession();" in prog
    assert (new / "wwwroot/css/site.css").is_file() and not (new / "wwwroot/global.asa").exists() and (new / classic.RUNTIME_FILE).is_file()
    assert 'Include="Dapper"' in (new / "ShopAsp.csproj").read_text(encoding="utf-8")
    assert classic.translate_sites(base, SITE, builder=_ok)[0] == []                                        # twice: nothing changes


def _fake_build(new: Path, page_file: str, needle: str, calls: list):
    """Fails on the line containing `needle` until it is gone."""
    def build(project):
        calls.append(1)
        lines = (new / page_file).read_text(encoding="utf-8").split("\n")
        errs = [{"file": page_file, "line": i, "code": "CS1503", "message": "bad"} for i, l in enumerate(lines, 1) if needle in l and "TODO" not in l]
        return not errs, errs, ""
    return build


def test_compile_loop_drops_statements_then_stubs(tmp_path):
    base = _base(tmp_path)
    new = base / "src.net10/ShopAsp"
    calls: list = []
    ch, notes, rep = classic.translate_sites(base, SITE, builder=_fake_build(new, "Pages/thanks.cshtml.cs", 'Asp.Session["LastTopic"]', calls))
    assert rep["sites"][0]["build_ok"] and len(calls) == 2
    t = (new / "Pages/thanks.cshtml.cs").read_text(encoding="utf-8")
    assert '// TODO(DevAtlas): did not compile: <%= Session("LastTopic") %>' in t
    # an error on a method's own line: the method becomes a stub with its VBScript
    ch, notes, rep = classic.translate_sites(base, SITE, builder=_fake_build(new, "Pages/thanks.cshtml.cs", "private dynamic Greeting(dynamic name)", []))
    t = (new / "Pages/thanks.cshtml.cs").read_text(encoding="utf-8")
    assert "// DevAtlas: Greeting from includes/common.inc line 13 (stub)" in t and '// Greeting = "Hello, " & Server.HTMLEncode(name)' in t
    assert "Greeting" in next(p for p in rep["sites"][0]["pages"] if p["page"] == "thanks.asp")["stubs"]


def test_ai_only_when_given(tmp_path, monkeypatch):
    base = _base(tmp_path)
    new = base / "src.net10/ShopAsp"
    sent: list = []

    def fake(cfg, system, prompt, max_tokens=0):
        sent.append(prompt)
        return "```csharp\nprivate dynamic Greeting(dynamic name)\n{\n    dynamic __ret = null;\n    __ret = VB.Cat(\"Hi \", name);\n    return __ret;\n}\n```", {"model": "fake-2"}

    monkeypatch.setattr(ai_mod, "complete", fake)
    builder = _fake_build(new, "Pages/thanks.cshtml.cs", "private dynamic Greeting(dynamic name)", [])
    classic.translate_sites(base, SITE, None, builder=builder)
    assert sent == []

    def builder2(project):   # the stub needs to happen first, then AI code compiles
        text = (new / "Pages/thanks.cshtml.cs").read_text(encoding="utf-8")
        if "Greeting from includes/common.inc line 13 (rules)" in text:
            i = text.split("\n").index("    private dynamic Greeting(dynamic name)") + 1
            return False, [{"file": "Pages/thanks.cshtml.cs", "line": i, "code": "CS1", "message": "x"}], ""
        return True, [], ""

    ch, notes, rep = classic.translate_sites(base, SITE, {"provider": "anthropic"}, builder=builder2)
    assert len(sent) == 1 and "Greeting = \"Hello, \" & Server.HTMLEncode(name)" in sent[0] and "VB.Cat" in sent[0]
    t = (new / "Pages/thanks.cshtml.cs").read_text(encoding="utf-8")
    assert "// DevAtlas: Greeting from includes/common.inc line 13 (AI (fake-2))" in t and '__ret = VB.Cat("Hi ", name);' in t
    assert next(p for p in rep["sites"][0]["pages"] if p["page"] == "thanks.asp")["ai"] == ["Greeting"]


def test_runner_step(tmp_path):
    base = _base(tmp_path)
    state: dict = {}
    res = runner.apply_steps("t-ca", base, "", SITE, ["sdk_style", "classic_asp"], [], None, state)
    assert res[0]["notes"] == [] and state["net10_targets"] == ["src.net10/ShopAsp/ShopAsp.csproj"]
    assert state["classic_asp"]["sites"][0]["site"] == "ShopAsp" and state["classic_asp"]["ai"] is False


def test_classic_build_and_run(tmp_path):
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("dotnet SDK not installed")
    if not re.search(r"^10\.", subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True).stdout, re.M):
        pytest.skip(".NET 10 SDK not installed")
    base = _base(tmp_path)
    ch, notes, rep = classic.translate_sites(base, SITE)
    site = rep["sites"][0]
    if not site["build_ok"] and any(e["code"].startswith("NU1") for e in site["errors"]):
        pytest.skip("NuGet restore failed (offline?)")
    assert site["build_ok"] and site["todos"] == 1, notes
    proj = base / "src.net10/ShopAsp/ShopAsp.csproj"
    out = subprocess.run([dotnet, "build", str(proj), "-nologo"], capture_output=True, text=True, timeout=600)
    assert out.returncode == 0 and " warning " not in out.stdout.replace("0 Warning(s)", ""), out.stdout[-3000:]
    from tests.webapp import serve
    with serve(proj) as c:
        r = c.get("/")
        assert r.status_code == 200 and "<title>Home - Corner Shop</title>" in r.text and "<h1>Hello, guest</h1>" in r.text
        assert '<li class="even">Tea</li>' in r.text and '<li class="odd">Coffee</li>' in r.text
        assert "Letters: 13; shipping $4.50; WELC; a+b+c" in r.text and "Visits: 1" in r.text      # global.asa ran
        assert "<h1>Hello, &lt;Ann&gt;</h1>" in c.get("/default.asp?name=<Ann>").text
        r = c.post("/contact.asp", data={"name": "", "email": "bad", "topic": "order"})
        assert r.status_code == 200 and "<li>Name is required.</li>" in r.text and "<li>Enter a valid email.</li>" in r.text
        assert '<option value="order">An order</option>' in r.text
        r = c.post("/contact.asp", data={"name": "Ann", "email": "a@b.c", "topic": "order"})    # the COM stub fails under On Error Resume Next
        assert r.status_code == 302 and r.headers["location"] == "thanks.asp?topic=order"
        assert '<p class="thanks">Thanks, Ann. Topic: orders.</p>' in c.get("/thanks.asp").text      # Session across pages
        assert "<p>Report for Ann: 5</p>" in c.get("/admin/report.asp").text                       # VBScript class, include by virtual path
        assert c.get("/css/site.css").status_code == 200
    with serve(proj) as c:
        r = c.get("/admin/report.asp")                                                            # not logged in: the include's guard redirects
        assert r.status_code == 302 and r.headers["location"].startswith("login.asp?back=")
