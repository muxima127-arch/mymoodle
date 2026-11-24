"""mymoodle: CLI pessoal, só de leitura, sobre a API oficial Moodle Mobile Web Service."""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

import typer

from . import config
from .client import MoodleClient, iter_files, login_with_password
from .errors import MoodleError
from .sync import (
    apply_migration,
    build_plan,
    course_dir_names,
    human,
    plan_migration,
    slug,
    write_group_index,
    write_index,
)

app = typer.Typer(help=__doc__, no_args_is_help=True, add_completion=False)
auth_app = typer.Typer(help="Guardar ou apagar as credenciais.", no_args_is_help=True)
app.add_typer(auth_app, name="auth")


def _fail(e: Exception) -> None:
    typer.secho(f"Erro: {e}", fg=typer.colors.RED, err=True)
    raise typer.Exit(2)


def _client() -> MoodleClient:
    try:
        url, token = config.require_login()
    except MoodleError as e:
        _fail(e)
    return MoodleClient(url, token)


def _fmt(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%a %d/%m %H:%M")


def _active(courses: list[dict], include_all: bool) -> list[dict]:
    if include_all:
        return courses
    now = time.time()
    return [c for c in courses if not c.get("enddate") or c["enddate"] > now]


# --- auth -------------------------------------------------------------
@auth_app.command("login")
def auth_login(
    url: str = typer.Option(..., prompt="URL do Moodle", help="ex.: https://moodle.a-tua-faculdade.pt"),
    token: bool = typer.Option(
        False, "--token", help="Colar um token já obtido (prompt escondido) em vez de user+password."
    ),
) -> None:
    """Guarda URL (config) e token (Keychain). Nada é mostrado nem vai para o Git."""
    try:
        url = config.normalize_url(url)
        if token:
            tok = typer.prompt("Token", hide_input=True).strip()
        else:
            user = typer.prompt("Utilizador")
            pwd = typer.prompt("Password", hide_input=True)
            tok = login_with_password(url, user, pwd)
            del pwd
        with MoodleClient(url, tok) as c:
            info = c.site_info()  # valida antes de guardar
        config.store_token(url, tok)
        cfg = config.load()
        cfg["url"] = url
        config.save(cfg)
    except MoodleError as e:
        _fail(e)
    typer.secho(f"Ligado como {info.get('fullname')} em {info.get('sitename')}.", fg=typer.colors.GREEN)


@auth_app.command("logout")
def auth_logout() -> None:
    """Apaga o token do Keychain."""
    url = config.load().get("url")
    if url:
        config.delete_token(url)
    typer.echo("Token apagado.")


# --- leitura ------------------------------------------------------------
@app.command()
def whoami() -> None:
    """Quem sou e que funções o servidor me deixa chamar."""
    try:
        with _client() as c:
            info = c.site_info()
    except MoodleError as e:
        _fail(e)
    typer.echo(f"{info.get('fullname')} ({info.get('username')}) em {info.get('sitename')}")
    typer.echo(f"Moodle {info.get('release')}, userid {info.get('userid')}")
    funcs = sorted(f["name"] for f in info.get("functions", []))
    typer.echo(f"{len(funcs)} funções disponíveis para esta conta.")
    for wanted in (
        "core_enrol_get_users_courses",
        "core_course_get_contents",
        "core_calendar_get_calendar_events",
        "message_popup_get_popup_notifications",
    ):
        typer.echo(f"  {'sim' if wanted in funcs else 'NÃO'}  {wanted}")


@app.command()
def courses(all_: bool = typer.Option(False, "--all", help="Incluir cursos já terminados.")) -> None:
    """Lista as minhas disciplinas."""
    try:
        with _client() as c:
            userid = c.site_info()["userid"]
            rows = _active(c.courses(userid), all_)
    except MoodleError as e:
        _fail(e)
    for r in sorted(rows, key=lambda r: r.get("fullname", "")):
        typer.echo(f"{r['id']:>6}  {r.get('shortname', ''):<18} {r.get('fullname', '')}")
    typer.echo(f"{len(rows)} disciplinas.")


@app.command()
def deadlines(days: int = typer.Option(30, help="Janela em dias.")) -> None:
    """Prazos e eventos próximos."""
    now = int(time.time())
    try:
        with _client() as c:
            userid = c.site_info()["userid"]
            ids = [x["id"] for x in _active(c.courses(userid), False)]
            events = c.events(ids, now, now + days * 86400)
    except MoodleError as e:
        _fail(e)
    for e in sorted(events, key=lambda e: e.get("timestart", 0)):
        course = (e.get("course") or {}).get("shortname", "")
        typer.echo(f"{_fmt(e['timestart'])}  {course:<14} {e.get('name', '')}")
    if not events:
        typer.echo("Sem eventos na janela.")


@app.command()
def course(courseid: int) -> None:
    """Conteúdos de uma disciplina, por secção."""
    try:
        with _client() as c:
            contents = c.contents(courseid)
    except MoodleError as e:
        _fail(e)
    for section in contents:
        typer.secho(section.get("name") or "Secção", bold=True)
        for m in section.get("modules", []):
            typer.echo(f"  [{m.get('modname')}] {m.get('name')}")


@app.command()
def files(
    courseid: int,
    download: bool = typer.Option(False, "--download", help="Descarregar (por defeito só lista)."),
    dest: Path = typer.Option(None, help="Pasta de destino (por defeito a da config)."),
) -> None:
    """Lista ficheiros de uma disciplina. Só descarrega com --download."""
    try:
        with _client() as c:
            contents = c.contents(courseid)
            rows = list(iter_files(contents))
            for section, module, f in rows:
                typer.echo(
                    f"{slug(section.get('name', ''), 30):<30} {f['filename']}  ({human(int(f.get('filesize') or 0))})"
                )
            typer.echo(f"{len(rows)} ficheiros.")
            if download and rows:
                target = (dest or config.dest_dir()).expanduser()
                plan, _ = build_plan(c, [{"id": courseid, "fullname": f"curso-{courseid}"}], target)
                _run_downloads(c, plan)
    except MoodleError as e:
        _fail(e)


@app.command()
def notifications(limit: int = typer.Option(20)) -> None:
    """Notificações (se a função estiver aberta para alunos)."""
    try:
        with _client() as c:
            items = c.notifications(c.site_info()["userid"], limit)
    except MoodleError as e:
        _fail(e)
    for n in items:
        typer.echo(f"{_fmt(n['timecreated'])}  {n.get('subject', '')}")
    if not items:
        typer.echo("Sem notificações.")


# --- sync ---------------------------------------------------------------
def _run_downloads(c: MoodleClient, plan) -> None:
    todo = plan.to_download()
    ok = 0
    for f in todo:
        try:
            c.download(f.url, f.path, mtime=f.mtime)
            ok += 1
            typer.echo(f"  ok  {f.path.name}")
        except MoodleError as e:
            typer.secho(f"  falhou  {f.path.name}: {e}", fg=typer.colors.RED, err=True)
    typer.echo(f"{ok}/{len(todo)} descarregados.")


def _sync(
    course_ids: list[int] | None,
    all_: bool,
    dest: Path | None,
    max_mb: int,
    yes: bool,
    dry_run: bool,
    migrate: bool,
) -> None:
    target = (dest or config.dest_dir()).expanduser()
    try:
        with _client() as c:
            rows = c.courses(c.site_info()["userid"])
            rows = [r for r in rows if r["id"] in course_ids] if course_ids else _active(rows, all_)
            mig = plan_migration(target, {r["id"] for r in rows}) if migrate else None
            if mig and mig.old_dirs:
                typer.echo(
                    f"Arrumar pastas antigas: {len(mig.old_dirs)} pastas 'Nome (ID)' fundidas, "
                    f"{len(mig.moves)} ficheiros a mover, {mig.duplicates} repetidos, "
                    "pastas antigas vão para o Lixo."
                )
                if not dry_run:
                    left = apply_migration(mig)
                    for p in left:
                        typer.secho(f"  não consegui pôr no Lixo: {p}", fg=typer.colors.YELLOW, err=True)
            assume = {dst: src.stat().st_size for src, dst in mig.moves if src.exists()} if mig else None
            plan, contents = build_plan(
                c, rows, target, max_bytes=max_mb * 1024 * 1024, assume=assume
            )
            todo = plan.to_download()
            skipped = sum(1 for f in plan.files if f.status == "existe")
            big = [f for f in plan.files if f.status == "grande"]
            folders = len(set(course_dir_names(rows).values()))
            typer.echo(
                f"{len(rows)} cursos Moodle fundidos em {folders} disciplinas, {len(plan.files)} ficheiros: "
                f"{len(todo)} a descarregar ({human(plan.bytes_to_download)}), {skipped} já existem, "
                f"{len(big)} acima de {max_mb} MB."
            )
            typer.echo(f"Destino: {target}")
            if dry_run:
                for f in todo:
                    typer.echo(f"  {f.status:<9} {f.path.relative_to(target)}")
                return
            if todo and not yes and not typer.confirm("Descarregar?"):
                raise typer.Exit(1)
            _run_downloads(c, plan)
            names = course_dir_names(rows)
            groups: dict[str, list[dict]] = {}
            for r in rows:
                groups.setdefault(names[r["id"]], []).append(r)
            for dirname, group in groups.items():
                write_group_index(target, dirname, group, plan)
            typer.echo("Índices _indice.md atualizados.")
    except MoodleError as e:
        _fail(e)


@app.command()
def sync(
    course_ids: list[int] = typer.Option(None, "--course", help="Só estas disciplinas (repetível)."),
    all_: bool = typer.Option(False, "--all", help="Incluir cursos já terminados."),
    dest: Path = typer.Option(None, help="Pasta de destino (por defeito a da config)."),
    max_mb: int = typer.Option(200, help="Ignora ficheiros maiores que isto."),
    yes: bool = typer.Option(False, "--yes", help="Não pedir confirmação."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Só mostra o plano."),
) -> None:
    """Descarrega os ficheiros para dest/<disciplina>/<secção>/ + _indice.md (turmas com o mesmo nome fundidas)."""
    _sync(course_ids, all_, dest, max_mb, yes, dry_run, migrate=False)


@app.command()
def update(
    dest: Path = typer.Option(None, help="Pasta de destino (por defeito a da config)."),
    max_mb: int = typer.Option(200, help="Ignora ficheiros maiores que isto."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Só mostra o plano."),
) -> None:
    """Tudo de uma vez: todos os cursos (incl. terminados), fundidos por disciplina, sem perguntas.

    Funde também as pastas antigas 'Nome (ID)' (as originais vão para o Lixo, reversível).
    """
    _sync(None, True, dest, max_mb, True, dry_run, migrate=True)


@app.command("set-dest")
def set_dest(path: Path) -> None:
    """Define a pasta onde `sync` guarda tudo."""
    cfg = config.load()
    cfg["dest"] = str(path.expanduser().resolve())
    config.save(cfg)
    typer.echo(f"Destino: {cfg['dest']}")


if __name__ == "__main__":
    app()
