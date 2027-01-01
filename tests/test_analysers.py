"""Tests for the connected analysers. Those that are not installed are skipped, except in the CI."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from test_review import change, needs, repo  # noqa: F401

from clawdigger import analysers, cli, syntax
from clawdigger.settings import PACKS

PAGE = """<!doctype html>
<html lang="en"><head><title>x</title>
<style>
a { colr: red }
</style></head><body>
<button onclick="x()">x</button>
<script>
let a = 0;
debugger;
</script></body></html>
"""
SCRIPT = "for f in $(ls *.txt); do rm \"$f\"; done"
WORKFLOW = f"""on: push
jobs:
  a:
    runs-on: my-own-runner
    steps:
      - run: |
          echo hi
          {SCRIPT}
      - run: {SCRIPT}
      - run: echo $HOME
"""


def messages(repo: Path, name: str, files: dict[str, str]) -> list[tuple[str, int, str]]:  # noqa: F811
    chosen = [analyser for analyser in analysers.ANALYSERS if analyser.name == name]
    needs(chosen[0].needs or chosen[0].command[0])
    reports = analysers.run(change(repo, files), chosen, packs=tuple(PACKS))
    assert [report.state for report in reports] == ["ran"] * len(reports)
    return [(m.path, m.line, m.rule) for report in reports for m in report.messages]


def test_scripts_and_styles_inside_html(repo: Path) -> None:  # noqa: F811
    """@relation(REV-003, scope=function)"""
    assert messages(repo, "biome", {"a.html": PAGE}) == [
        ("a.html", 4, "lint/correctness/noUnknownProperty"), ("a.html", 9, "lint/suspicious/noDebugger")]


def test_html_template_is_not_a_syntax_error(repo: Path) -> None:  # noqa: F811
    """@relation(REV-003, scope=function)"""
    broken = "<div>\n</span>\n"
    assert messages(repo, "biome", {"a.html": broken}) == [("a.html", 2, "syntax")]
    assert messages(repo, "biome", {"b.html": "{% if a %}" + broken + "{% endif %}"}) == []


def test_configuration_file_of_the_pull_request_is_checked_but_not_used(repo: Path) -> None:  # noqa: F811
    """@relation(REV-018, scope=function)"""
    needs("biome")
    needs("oxlint")
    files = {"a.html": PAGE, "biome.json": '{"linter": {"enabled": false}}', "a.vue": "<script>\ndebugger;\n</script>\n",
             ".oxlintrc.json": '{"rules": {"no-debugger": "off"}}'}
    reports = {r.tool: r for r in analysers.run(change(repo, files))}
    assert reports["syntax"].files == 2
    for name, count in (("biome", 2), ("oxlint", 1)):
        assert len(reports[name].messages) == count


def test_script_block_of_vue(repo: Path) -> None:  # noqa: F811
    """@relation(REV-003, scope=function)"""
    assert messages(repo, "oxlint", {"a.vue": "<script>\ndebugger;\n</script>\n"}) == [
        ("a.vue", 2, "eslint(no-debugger)")]


def test_shell_in_workflows(repo: Path) -> None:  # noqa: F811
    """@relation(REV-003, scope=function)"""
    needs("shellcheck")
    path = ".github/workflows/a.yml"
    # The unquoted $HOME is only a note and is left out.
    assert messages(repo, "actionlint", {path: WORKFLOW}) == [(path, 8, "SC2045"), (path, 9, "SC2045")]


def test_zsh_is_read_but_not_run(repo: Path, tmp_path: Path) -> None:  # noqa: F811
    """@relation(REV-017, scope=function)"""
    mark = tmp_path / "mark"
    good = f"#!/bin/zsh\ntouch {mark}\nfor f (*.txt(N)) {{ x=$(touch {mark}) }}\n"
    files = {"good.zsh": good, "bad.zsh": "a=1\n}\n", ".zshrc": "a=1\nb=2\n}\n", "tool": "#!/usr/bin/env zsh\n}\n"}
    assert sorted(messages(repo, "zsh", files)) == [(".zshrc", 3, "syntax"), ("bad.zsh", 2, "syntax"),
                                                    ("tool", 2, "syntax")]
    assert not mark.exists()


def test_first_line_decides_which_shell(repo: Path) -> None:  # noqa: F811
    """@relation(REV-003, scope=function)"""
    snapshot = change(repo, {"a.sh": "#!/bin/zsh\n", "b": "#!/usr/bin/env bash\n", "c.sh": "a=1\n", "d": "text\n"})
    files = {report.tool: report.files for report in analysers.run(snapshot)}
    assert files == {"zsh": 1, "shellcheck": 2}


def test_syntax_error_outside_the_changed_lines_is_kept(repo: Path) -> None:  # noqa: F811
    """@relation(REV-003, scope=function)"""
    good = '{\n "a": [\n  1\n ],\n "b": 2\n}\n'
    assert messages(repo, "syntax", {"a.json": good, "[x].json": good}) == []
    broken = good.replace(" ],\n", "")
    assert messages(repo, "syntax", {"a.json": broken, "[x].json": broken}) == [
        ("[x].json", 4, "syntax"), ("a.json", 4, "syntax")]


def test_file_that_was_broken_before_is_not_reported(repo: Path) -> None:  # noqa: F811
    """@relation(REV-003, scope=function)"""
    broken = '{\n "a": 1\n "b": 2,\n "c": 3\n}\n'
    assert messages(repo, "syntax", {"a.json": broken}) == [("a.json", 3, "syntax")]
    assert messages(repo, "syntax", {"a.json": broken.replace("3\n", "4\n")}) == []


@pytest.mark.parametrize(("path", "text", "line"), [
    ("a.json", '{"a": 1,}', 1),
    ("a.json", '\ufeff{"a": "// no comment"}', None),
    ("a.json", '// comment\n{"a": "x,]", /* b */ "c": [1,],}', None),
    ("a.json", '// comment\n{"a": 1\n"b": 2}', 3),
    ("tsconfig.json", '{"a": 1,}', None),
    ("a.json", "[" * 200_000, 1),
    ("a.yaml", "a: 1\nb: [1, 2\nc: 3\n", 3),
    ("a.yaml", "a: !custom 1\n---\nb: &x [1]\nc: *x\n", None),
    ("a.yaml", "{{ if .Values.a }}\na: b\n{{ end }}\n", None),
    ("a.yml", "a: ${{ b }}\nb: [\n", 3),
    ("a.xml", "<a>\n<b>\n</a>\n", 3),
    ("a.xml", "<a x:b='1'/>", 1),
    ("a.svg", "<svg xmlns='http://www.w3.org/2000/svg'/>", None),
])
def test_syntax_of_data_files(path: str, text: str, line: int | None) -> None:
    """@relation(REV-003, scope=function)"""
    error = syntax.check(path, text.encode())
    assert (error and error[0]) == line


def test_external_entity_is_not_opened(tmp_path: Path) -> None:
    """@relation(REV-017, scope=function)"""
    missing = (tmp_path / "missing").as_uri()
    text = f'<!DOCTYPE a [<!ENTITY x SYSTEM "{missing}">]>\n<a>&x;</a>\n'
    assert syntax.check("a.xml", text.encode()) is None


ENTITY = "entity a is port ({}); end entity;\n"


@pytest.mark.parametrize(("text", "line"), [
    ("library ieee;\nuse work.unknown.all;\n" + ENTITY.format("x : in missing_type"), None),  # other files are missing
    (ENTITY.format("sequence : in bit"), None),  # a reserved word since VHDL-2008
    ("entity a is end;\narchitecture r of a is begin\n  process (all) begin end process;\nend;\n", None),  # only since 2008
    ("entity a is\nend entity;\narchitecture r of a is begin\n  process begin\n    null\n  end process;\nend;\n", 5),
])
def test_syntax_of_vhdl(repo: Path, text: str, line: int | None) -> None:  # noqa: F811
    """@relation(REV-062, scope=function)"""
    assert messages(repo, "ghdl", {"a.vhd": text}) == ([("a.vhd", line, "syntax")] if line else [])


def test_analysers_of_additional_rules_have_to_be_switched_on(repo: Path) -> None:  # noqa: F811
    """@relation(REV-060, scope=function)"""
    snapshot = change(repo, {"a.vhd": "x\n", "a.ino": "int x;\n"})

    def tools(*packs: str) -> list[str]:
        return [report.tool for report in analysers.run(snapshot, check=lambda *_: [], packs=packs)]

    assert (tools(), tools("vhdl"), tools("arduino", "embedded")) == ([], ["ghdl"], ["cppcheck"])


ASYNC = "async fn a(m: &Mutex<i32>) {{ let mut g = m.lock().unwrap(); {} }}"


@pytest.mark.parametrize(("code", "rule"), [
    ("fn a(m: &Mutex<i32>) { let _ = m.lock().unwrap(); }", "lock-dropped-at-once"),
    ("fn a(m: &Mutex<i32>) { let _guard = m.lock().unwrap(); }", None),
    (ASYNC.format("b().await; *g = 1;"), "lock-held-across-await"),
    (ASYNC.format("if *g > 0 { b().await?; }"), "lock-held-across-await"),
    (ASYNC.format("*g = 1; drop(g); b().await;"), None),
    (ASYNC.format("b().await; drop(g);"), "lock-held-across-await"),
    (ASYNC.format("tokio::spawn(async { b().await }); *g = 1;"), None),
    ("fn a() -> Result<()> { f.read(&mut b)?; Ok(()) }", "io-amount-ignored"),
    ("async fn a() { f.write(&b).await.unwrap(); }", "io-amount-ignored"),
    ("fn a() { let _ = f.write(&b)?; }", "io-amount-ignored"),
    ("fn a() -> Result<()> { let n = f.read(&mut b)?; f.write_all(&b)?; register.write(|w| w.on()); Ok(()) }", None),
    ("fn a() { for line in reader.lines().flatten() {} }", "lines-skip-errors"),
    ("fn a() { for line in reader.lines().map_while(Result::ok) {} }", None),
    ("fn a() { File::options().write(true).create(true).open(p)?; }", "old-content-kept"),
    ("fn a() { File::options().write(true).create(true).truncate(true).open(p)?; }", None),
    ("async fn a() { std::thread::sleep(d); }", "blocking-sleep-in-async"),
    ("async fn a() { spawn_blocking(|| thread::sleep(d)).await; }", None),
    ("fn a() { thread::sleep(d); }", None),
    ("fn a() { Client::builder().danger_accept_invalid_certs(true).build() }", "certificate-not-checked"),
    ('fn a() { Command::new("sh").arg("-c").arg(format!("ls {x}")).status(); }', "shell-command-from-text"),
    ('fn a() { Command::new("sh").args(["-c", &format!("ls {x}")]).status(); }', "shell-command-from-text"),
    ('fn a() { Command::new("sh").args(["-c", "ls"]).status(); }', None),
    ('fn a() { Command::new("ls").arg(format!("--sort={x}")).status(); }', None),
    ("fn a() -> u8 { unsafe { MaybeUninit::uninit().assume_init() } }", "uninitialised-value"),
    ("fn a() { for i in 0..v.len() - 1 {} }", "length-minus-one-in-range"),
    ("impl Drop for A { fn drop(&mut self) { self.f.flush().unwrap(); } }", "panic-in-drop"),
    ("impl A { fn drop(&mut self) { self.f.flush().unwrap(); } }", None),
    ("fn a() { dbg!(x); }", "unfinished-code"),
])
def test_rules_for_rust(repo: Path, code: str, rule: str | None) -> None:  # noqa: F811
    """@relation(REV-077, scope=function)"""
    assert messages(repo, "ast-grep", {"a.rs": f"// a\n{code}\n"}) == ([("a.rs", 2, rule)] if rule else [])


def test_change_inside_a_long_call(repo: Path) -> None:  # noqa: F811
    """@relation(REV-077, scope=function)"""
    code = "fn a() {{\n    let c = Client::builder()\n        .a(1)\n{}        .build();\n    dbg!(1);\n    dbg!(1);\n}}\n"
    line = "        .danger_accept_invalid_certs(true)\n"
    found = [("a.rs", 2, "certificate-not-checked"), ("a.rs", 6, "unfinished-code"), ("a.rs", 7, "unfinished-code")]
    assert messages(repo, "ast-grep", {"a.rs": code.format(line)}) == found  # once, although it has three lines
    change(repo, {"b.rs": code.format("")})
    assert messages(repo, "ast-grep", {"b.rs": code.format(line)}) == [("b.rs", 4, "certificate-not-checked")]


HANDLER = "func a(w http.ResponseWriter, r *http.Request) {{ {} }}"
LOCK = "func a() error {{ m.Lock(); if x {{ {} }}; m.Unlock(); return nil }}"
MAC = "func a() bool {{ h := hmac.New(sha256.New, key); h.Write(b); {} }}"


@pytest.mark.parametrize(("code", "rule"), [
    ("var c = tls.Config{InsecureSkipVerify: true}", "certificate-not-checked"),
    ("func a() { c.TLSClientConfig.InsecureSkipVerify = true }", "certificate-not-checked"),
    ("var c = tls.Config{InsecureSkipVerify: false}", None),
    ("var c = tls.Config{InsecureSkipVerify: true, VerifyConnection: check}", None),
    ("func a() { c.InsecureSkipVerify = true; c.VerifyConnection = check }", None),
    ('func a() { http.ListenAndServe(":80", nil) }', "server-without-time-limit"),
    ("func a() { (&http.Server{ReadHeaderTimeout: t}).ListenAndServe() }", None),
    ("func a() { http.Get(url) }", "request-without-time-limit"),
    ("func a() { http.DefaultClient.Post(url, kind, body) }", "request-without-time-limit"),
    ("func a() { client.Get(url); http.DefaultClient.Do(request.WithContext(ctx)) }", None),
    ("func a() { for _, p := range all { f, _ := os.Open(p); defer f.Close() } }", "defer-in-loop"),
    ("func a() { for { m.Lock(); defer m.Unlock(); b() } }", "defer-in-loop"),
    ("func a() { for { ctx, cancel := context.WithCancel(b); defer cancel(); c(ctx) } }", "defer-in-loop"),
    ("func a() { for _, p := range all { func() { f, _ := os.Open(p); defer f.Close() }() } }", None),
    ("func a() { for { f, _ := os.Open(p); defer f.Close(); return } }", None),
    ("func a() { for _, p := range all { f := b(p); defer f.Close(); files = append(files, f) } }", None),
    ("func a() { r, err := client.Do(q); defer r.Body.Close(); if err != nil { return } }", "close-before-error-check"),
    ("func a() { c, err := net.Dial(n, p); defer c.Close(); if err != nil { return } }", "close-before-error-check"),
    ("func a() { c, err := net.Dial(n, p); if err != nil { return }; defer c.Close() }", None),
    ("func a() { f, err := os.Open(p); defer f.Close(); if err != nil { return } }", None),  # harmless with nil
    ('func a() { exec.Command("sh", "-c", "ls "+x).Run() }', "shell-command-from-text"),
    ('func a() { exec.CommandContext(ctx, "/bin/bash", "-c", fmt.Sprintf("ls %s", x)).Run() }', "shell-command-from-text"),
    ('func a() { exec.Command("sh", "-c", "ls "+"-l").Run() }', None),
    ('func a() { exec.Command("ls", "-c", "--sort="+x).Run() }', None),
    ('func a() { exec.Command("cmd", "/c", "mklink", "/"+kind, link, target).Run() }', None),
    ("func a() { db.Query(\"SELECT a FROM b WHERE c = '\" + x + \"'\") }", "sql-value-from-text"),
    ("func a() { q := fmt.Sprintf(`SELECT a FROM b WHERE c = '%s'`, x); db.Exec(q) }", "sql-value-from-text"),
    ('func a() { db.Query("SELECT a FROM b WHERE c = ?", x) }', None),
    ('func a() { db.Query(fmt.Sprintf("SELECT %s FROM %s WHERE c = $%d", columns, table, n), x) }', None),
    ('func a() { db.Query("SELECT a FROM b WHERE c = " + strconv.Itoa(n)) }', None),
    ('func a() { db.Exec("INSERT INTO b VALUES (\'" + x + "\')") }', "sql-value-from-text"),
    ('func a() { log.Print(fmt.Sprintf("Update of the user \'%s\'", x)) }', None),
    (MAC.format("return bytes.Equal(h.Sum(nil), given)"), "mac-compared-with-equal"),
    (MAC.format("return hex.EncodeToString(h.Sum(nil)) == given"), "mac-compared-with-equal"),
    (MAC.format("sum := h.Sum(nil); return bytes.Equal(given, sum)"), "mac-compared-with-equal"),
    (MAC.format("sum := h.Sum(nil); return len(sum) == len(given) && hmac.Equal(given, sum)"), None),
    ("func a() bool { h := sha256.New(); return bytes.Equal(h.Sum(nil), given) }", None),
    ("func newToken() string { for i := range b { b[i] = letters[rand.Intn(len(letters))] }; return string(b) }",
     "predictable-secret"),
    ("func a() { password := fmt.Sprint(rand.Int63()) }", "predictable-secret"),
    ("func a() { token, err := rand.Int(rand.Reader, limit); pause := rand.Intn(9) }", None),
    (LOCK.format("return err"), "lock-held-at-return"),
    (LOCK.format("m.Unlock(); return err"), None),
    ("func a() error { m.Lock(); defer m.Unlock(); if x { return err }; return nil }", None),
    ("func a() { m.Lock(); if x { f = func() int { return 1 } }; m.Unlock() }", None),
    (HANDLER.format("b, err := io.ReadAll(r.Body)"), "request-body-without-limit"),
    (HANDLER.format("r.Body = http.MaxBytesReader(w, r.Body, 9); b, err := io.ReadAll(r.Body)"), None),
    (HANDLER.format("b, err := io.ReadAll(io.LimitReader(r.Body, 9))"), None),
    ("func a(r *http.Response) { b, err := io.ReadAll(r.Body) }", None),  # the server was chosen by the program
    ("func a() { go func() { wg.Add(1); defer wg.Done(); b() }(); wg.Wait() }", "waitgroup-add-too-late"),
    ("func a() { wg.Add(1); go func() { defer wg.Done(); b() }(); wg.Wait() }", None),
    ("func a() { go func() { defer wg.Done(); wg.Add(1); go b() }(); wg.Wait() }", None),
    (HANDLER.format('if err != nil { http.Error(w, "x", 500) }; b()'), "goes-on-after-http-error"),
    (HANDLER.format('if err != nil { http.Error(w, "x", 500); return }; b()'), None),
    (HANDLER.format('if err != nil { http.Error(w, "x", 500) } else { b() }; c()'), None),
    (HANDLER.format('b(); if err != nil { http.Error(w, "x", 500) }'), None),
    (HANDLER.format('b(); if err != nil { http.Error(w, "x", 500) }; return'), None),
    (HANDLER.format('if err != nil { http.Error(w, "x", 500); // x\n }; b()'), "goes-on-after-http-error"),
    ("func a() { ctx, _ := context.WithCancel(b) }", "cancel-thrown-away"),
    ("func a() { ctx, cancel := context.WithCancel(b); defer cancel() }", None),
    ("func a() { ctx, _ := context.WithTimeout(b, t) }", None),  # ends without help
])
def test_rules_for_go(repo: Path, code: str, rule: str | None) -> None:  # noqa: F811
    """@relation(REV-104, scope=function)"""
    found = messages(repo, "ast-grep", {"a.go": f"package a\n{code}\n".replace("; ", "\n")})
    assert [name for _path, _line, name in found] == ([rule] if rule else [])


def test_every_rule_for_go_has_a_case() -> None:
    """@relation(REV-104, scope=function)"""
    cases = {rule for mark in test_rules_for_go.pytestmark for _code, rule in mark.args[1]} - {None}
    assert cases == set(re.findall(r"^id: (.+)$", Path(analysers.GO_RULES).read_text(encoding="utf-8"), re.MULTILINE))


def test_go_file_cannot_switch_off_its_rules(repo: Path) -> None:  # noqa: F811
    """@relation(REV-018, REV-104, scope=function)"""
    code = "// Code generated by x. DO NOT EDIT.\npackage a\n// ast-grep-ignore\nvar c = tls.Config{InsecureSkipVerify: true} //nolint // #nosec\n"
    assert messages(repo, "ast-grep", {"a.go": code}) == [("a.go", 4, "certificate-not-checked")]


def test_rules_for_go_leave_out_what_tests_may_do(repo: Path) -> None:  # noqa: F811
    """@relation(REV-104, scope=function)"""
    code = "package a\nfunc a() { http.Get(url) }\nfunc b() { go func() { wg.Add(1); defer wg.Done() }() }\n"
    assert messages(repo, "ast-grep", {"b/a_test.go": code}) == [("b/a_test.go", 3, "waitgroup-add-too-late")]


def test_every_analyser_has_a_sample_for_the_check_of_the_image() -> None:
    """@relation(DEL-004, scope=function)"""
    assert [analyser.name for analyser in analysers.ANALYSERS if not any(map(analyser.applies, cli._SAMPLES))] == []
