import httpx
import pytest
from typer.testing import CliRunner

from mymoodle import cli
from mymoodle.client import MoodleClient
from mymoodle.sync import build_plan, slug, write_index

BASE = "https://moodle.test"
COURSE = {"id": 10, "fullname": "Algoritmos e Estruturas de Dados", "shortname": "AED"}
CONTENTS = [
    {"name": "Geral", "modules": []},
    {
        "name": "Semana 1: Listas/Filas",
        "modules": [
            {
                "name": "Slides 1",
                "modname": "resource",
                "contents": [
                    {"type": "file", "filename": "slides1.pdf", "filepath": "/", "filesize": 7,
                     "timemodified": 1_700_000_000, "fileurl": f"{BASE}/pluginfile.php/1/slides1.pdf"},
                    {"type": "file", "filename": "../../evil.sh", "filepath": "/../x/", "filesize": 3,
                     "fileurl": f"{BASE}/pluginfile.php/1/evil.sh"},
                ],
            },
            {"name": "Vídeo", "modname": "url",
             "contents": [{"type": "url", "fileurl": "https://youtu.be/abc"}]},
        ],
    },
]


def handler(req: httpx.Request) -> httpx.Response:
    body = req.content.decode()
    if "/webservice/pluginfile.php" in str(req.url):
        return httpx.Response(200, content=b"x" * 7, headers={"content-type": "application/pdf"})
    if "core_webservice_get_site_info" in body:
        return httpx.Response(200, json={"userid": 3, "fullname": "Aluno", "username": "a", "sitename": "T",
                                          "release": "4.5", "functions": [{"name": "core_course_get_contents"}]})
    if "core_enrol_get_users_courses" in body:
        return httpx.Response(200, json=[{**COURSE, "enddate": 0}, {"id": 99, "fullname": "Velha", "enddate": 5}])
    if "core_course_get_contents" in body:
        return httpx.Response(200, json=CONTENTS)
    return httpx.Response(200, json={"exception": "x", "errorcode": "accessexception", "message": ""})


@pytest.fixture
def client():
    return MoodleClient(BASE, "TOK", transport=httpx.MockTransport(handler))


def test_slug_is_safe():
    assert "/" not in slug("a/b\\c") and ".." not in slug("..") and slug("") == "sem-nome"


def test_plan_organizes_and_blocks_traversal(client, tmp_path):
    plan, _ = build_plan(client, [COURSE], tmp_path)
    paths = [str(f.path.relative_to(tmp_path)) for f in plan.files]
    assert paths[0] == "Algoritmos e Estruturas de Dados/01 - Semana 1 Listas Filas/slides1.pdf"
    for p in plan.files:
        assert tmp_path.resolve() in p.path.resolve().parents
    assert plan.links[0][3] == "https://youtu.be/abc"


def test_plan_skips_existing_same_size(client, tmp_path):
    plan, _ = build_plan(client, [COURSE], tmp_path)
    f = plan.files[0]
    f.path.parent.mkdir(parents=True)
    f.path.write_bytes(b"x" * 7)
    plan2, _ = build_plan(client, [COURSE], tmp_path)
    assert plan2.files[0].status == "existe"
    plan3, _ = build_plan(client, [COURSE], tmp_path, max_bytes=1)
    assert any(x.status == "grande" for x in plan3.files)


def test_write_index(client, tmp_path):
    plan, contents = build_plan(client, [COURSE], tmp_path)
    idx = write_index(tmp_path, COURSE, contents[10], plan).read_text()
    assert "Semana 1: Listas/Filas" in idx and "slides1.pdf" in idx and "https://youtu.be/abc" in idx


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("MYMOODLE_URL", BASE)
    monkeypatch.setenv("MYMOODLE_TOKEN", "TOK")
    monkeypatch.setattr(config_path(), "CONFIG_PATH", tmp_path / "cfg.json")
    monkeypatch.setattr(
        cli, "MoodleClient", lambda url, tok: MoodleClient(url, tok, transport=httpx.MockTransport(handler))
    )


def config_path():
    from mymoodle import config

    return config


def test_cli_courses_hides_finished(env):
    r = CliRunner().invoke(cli.app, ["courses"])
    assert r.exit_code == 0 and "Algoritmos" in r.output and "Velha" not in r.output


def test_cli_files_lists_without_downloading(env, tmp_path):
    r = CliRunner().invoke(cli.app, ["files", "10"])
    assert r.exit_code == 0 and "slides1.pdf" in r.output
    assert not any(tmp_path.glob("**/*.pdf"))


def test_cli_sync_dry_run_then_real(env, tmp_path):
    dest = tmp_path / "out"
    r = CliRunner().invoke(cli.app, ["sync", "--dest", str(dest), "--dry-run"])
    assert r.exit_code == 0 and "a descarregar" in r.output and not dest.exists()
    r = CliRunner().invoke(cli.app, ["sync", "--dest", str(dest), "--yes"])
    assert r.exit_code == 0, r.output
    assert (dest / "Algoritmos e Estruturas de Dados/01 - Semana 1 Listas Filas/slides1.pdf").read_bytes() == b"x" * 7
    assert (dest / "Algoritmos e Estruturas de Dados/_indice.md").exists()
    assert "TOK" not in r.output


def test_cli_without_login_fails_clearly(monkeypatch, tmp_path):
    monkeypatch.delenv("MYMOODLE_URL", raising=False)
    monkeypatch.delenv("MYMOODLE_TOKEN", raising=False)
    monkeypatch.setattr(config_path(), "CONFIG_PATH", tmp_path / "nada.json")
    r = CliRunner().invoke(cli.app, ["courses"])
    assert r.exit_code == 2 and "auth login" in r.output


def test_cli_notifications_denied_is_normal(env):
    r = CliRunner().invoke(cli.app, ["notifications"])
    assert r.exit_code == 2 and "permissão" in r.output


def test_course_names_are_cleaned_and_merged():
    from mymoodle.sync import course_dir_names

    full = "Análise Matemática I [Engenharia Civil (ULP)] - 2026"
    a = {"id": 1, "fullname": full}
    b = {"id": 2, "fullname": full.replace("Civil", "Informática")}
    c = {"id": 3, "fullname": "Bases de Dados [Engenharia Informática (ULP)] - 2026"}
    names = course_dir_names([a, b, c])
    assert names[3] == "Bases de Dados"
    assert names[1] == names[2] == "Análise Matemática I"


def test_same_filename_in_same_section_is_not_overwritten(tmp_path):
    dup = {"type": "file", "filename": "a.pdf", "filepath": "/", "filesize": 1, "fileurl": f"{BASE}/x"}
    other = dict(dup, filesize=2)
    contents = [{"name": "S", "modules": [{"name": "m", "contents": [dup, other]}]}]
    c = MoodleClient(BASE, "T", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=contents)))
    plan, _ = build_plan(c, [{"id": 1, "fullname": "X"}], tmp_path)
    assert sorted(f.path.name for f in plan.files) == ["a (2).pdf", "a.pdf"]


def _course_client(files_by_course):
    def handler(request):
        cid = int(request.url.params.get("courseid") or dict(p.split("=") for p in request.content.decode().split("&"))["courseid"])
        return httpx.Response(200, json=files_by_course[cid])
    return MoodleClient(BASE, "T", transport=httpx.MockTransport(handler))


def _sec(filename, size):
    f = {"type": "file", "filename": filename, "filepath": "/", "filesize": size, "fileurl": f"{BASE}/{filename}/{size}"}
    return [{"name": "Aulas", "modules": [{"name": "m", "contents": [f]}]}]


def test_same_subject_courses_merge_and_identical_files_dedupe(tmp_path):
    data = {1: _sec("a.pdf", 10) + _sec("b.pdf", 5), 2: _sec("a.pdf", 10) + _sec("c.pdf", 7)}
    c = _course_client(data)
    full = "Análise Matemática I [Curso {}] - 2026"
    rows = [{"id": 1, "fullname": full.format("A")}, {"id": 2, "fullname": full.format("B")}]
    plan, _ = build_plan(c, rows, tmp_path)
    names = sorted(f.path.name for f in plan.files)
    assert names == ["a.pdf", "b.pdf", "c.pdf"]
    assert {f.course for f in plan.files} == {"Análise Matemática I"}


def test_same_name_different_size_across_courses_keeps_both(tmp_path):
    c = _course_client({1: _sec("a.pdf", 10), 2: _sec("a.pdf", 99)})
    rows = [{"id": 1, "fullname": "X [A] - 2026"}, {"id": 2, "fullname": "X [B] - 2026"}]
    plan, _ = build_plan(c, rows, tmp_path)
    assert sorted(f.path.name for f in plan.files) == ["a (2).pdf", "a.pdf"]


def test_migration_merges_legacy_id_folders(tmp_path):
    from mymoodle.sync import apply_migration, plan_migration

    (tmp_path / "Mat (1)" / "01 - Aulas").mkdir(parents=True)
    (tmp_path / "Mat (2)" / "01 - Aulas").mkdir(parents=True)
    (tmp_path / "Outra (abc)").mkdir()
    (tmp_path / "Mat (1)" / "01 - Aulas" / "a.pdf").write_bytes(b"x" * 10)
    (tmp_path / "Mat (2)" / "01 - Aulas" / "a.pdf").write_bytes(b"x" * 10)  # igual
    (tmp_path / "Mat (2)" / "01 - Aulas" / "b.pdf").write_bytes(b"y" * 3)
    (tmp_path / "Mat (2)" / "_indice.md").write_text("velho")
    mig = plan_migration(tmp_path, {1, 2})
    assert len(mig.old_dirs) == 2 and mig.duplicates == 1 and len(mig.moves) == 2
    for src, _dst in mig.moves:
        assert src.exists()
    import mymoodle.sync as sync_mod

    calls = []
    sync_mod.subprocess.run = lambda cmd, **kw: calls.append(cmd)
    assert apply_migration(mig) == []
    assert (tmp_path / "Mat" / "01 - Aulas" / "a.pdf").stat().st_size == 10
    assert (tmp_path / "Mat" / "01 - Aulas" / "b.pdf").exists()
    assert len(calls) == 2 and (tmp_path / "Outra (abc)").exists()


def test_same_file_in_different_sections_of_merged_courses_is_planned_once(tmp_path):
    def sec(name):
        f = {"type": "file", "filename": "a.pdf", "filepath": "/", "filesize": 10, "fileurl": f"{BASE}/a"}
        return [{"name": name, "modules": [{"name": "m", "contents": [f]}]}]

    c = _course_client({1: sec("Semana 1"), 2: sec("Semana 5")})
    rows = [{"id": 1, "fullname": "X [A] - 2026"}, {"id": 2, "fullname": "X [B] - 2026"}]
    plan, _ = build_plan(c, rows, tmp_path)
    assert len(plan.files) == 1


def test_identical_file_listed_twice_in_same_place_is_planned_once(tmp_path):
    dup = {"type": "file", "filename": "a.pdf", "filepath": "/", "filesize": 1, "fileurl": f"{BASE}/x"}
    contents = [{"name": "S", "modules": [{"name": "m", "contents": [dup, dict(dup)]}]}]
    c = MoodleClient(BASE, "T", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=contents)))
    plan, _ = build_plan(c, [{"id": 1, "fullname": "X"}], tmp_path)
    assert [f.path.name for f in plan.files] == ["a.pdf"]
