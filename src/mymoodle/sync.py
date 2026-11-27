"""Planeia e executa a sincronização: uma pasta por disciplina, uma subpasta por secção."""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .client import MoodleClient, iter_files
from .errors import MoodleError


def slug(text: str, maxlen: int = 60) -> str:
    """Nome seguro para pasta/ficheiro: sem separadores, sem '..', sem caracteres de controlo."""
    text = unicodedata.normalize("NFC", text or "").strip()
    text = re.sub(r"[\x00-\x1f/\\:*?\"<>|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return (text[:maxlen].strip(" .")) or "sem-nome"


def course_dir_name(course: dict) -> str:
    """'Nome [Curso (ULP)] - 2026' -> 'Nome'; sem esse sufixo usa o nome completo."""
    full = course.get("fullname") or course.get("shortname") or f"curso-{course['id']}"
    return slug(re.sub(r"\s*\[[^\]]*(?:\][^\]]*)*\]\s*-\s*\d{4}\s*$", "", full) or full)


def course_dir_names(courses: list[dict]) -> dict[int, str]:
    """Nome de pasta por curso. Cursos com o mesmo nome (turmas, anos) fundem-se na mesma pasta."""
    return {c["id"]: course_dir_name(c) for c in courses}


def section_dir_name(index: int, section: dict) -> str:
    return f"{index:02d} - {slug(section.get('name') or 'Secção')}"


def _relative_subdir(filepath: str) -> Path:
    parts = [slug(p) for p in (filepath or "/").split("/") if p and p != ".."]
    return Path(*parts) if parts else Path()


@dataclass
class PlannedFile:
    course: str
    section: str
    module: str
    path: Path
    url: str
    size: int
    mtime: int
    status: str = "novo"  # novo | atualizar | existe | grande


@dataclass
class Plan:
    files: list[PlannedFile] = field(default_factory=list)
    links: list[tuple[str, str, str, str]] = field(default_factory=list)  # curso, secção, nome, url

    def to_download(self) -> list[PlannedFile]:
        return [f for f in self.files if f.status in ("novo", "atualizar")]

    @property
    def bytes_to_download(self) -> int:
        return sum(f.size for f in self.to_download())


def build_plan(
    client: MoodleClient,
    courses: list[dict],
    dest: Path,
    *,
    max_bytes: int | None = None,
    assume: dict[Path, int] | None = None,
) -> tuple[Plan, dict[int, list[dict]]]:
    plan = Plan()
    all_contents: dict[int, list[dict]] = {}
    dest_resolved = dest.resolve()
    names = course_dir_names(courses)
    used: dict[Path, tuple[int, int]] = {}
    seen: dict[tuple[str, str, int], tuple[int, Path]] = {}  # (disciplina, nome, tamanho) -> (curso, pasta)
    for course in courses:
        try:
            contents = client.contents(course["id"])
        except MoodleError as e:
            raise MoodleError(f"{course.get('shortname', course['id'])}: {e}") from e
        all_contents[course["id"]] = contents
        cdir = names[course["id"]]
        for idx, section in enumerate(contents):
            sdir = section_dir_name(idx, section)
            for module in section.get("modules", []):
                for item in module.get("contents", []) or []:
                    if item.get("type") == "url" and item.get("fileurl"):
                        plan.links.append((cdir, sdir, module.get("name", ""), item["fileurl"]))
        for section, module, item in iter_files(contents):
            idx = contents.index(section)
            target = (
                dest / cdir / section_dir_name(idx, section)
                / _relative_subdir(item.get("filepath", "/"))
                / slug(item.get("filename", "ficheiro"), 120)
            )
            if dest_resolved not in target.resolve().parents:
                continue  # nunca escrever fora do destino
            size = int(item.get("filesize") or 0)
            key = (cdir, slug(item.get("filename", "ficheiro"), 120), size)
            if seen.setdefault(key, (course["id"], target.parent)) != (course["id"], target.parent):
                continue  # mesmo nome e tamanho já planeado noutra turma ou noutra secção
            n = 2
            duplicate = False
            while target in used:
                if used[target][0] == size:
                    duplicate = True  # mesmo nome e tamanho no mesmo sítio: é o mesmo ficheiro
                    break
                target = target.with_name(f"{item_stem(item)} ({n}){Path(item.get('filename', '')).suffix}")
                n += 1
            if duplicate:
                continue
            used[target] = (size, course["id"])
            pf = PlannedFile(
                course=cdir,
                section=section_dir_name(idx, section),
                module=module.get("name", ""),
                path=target,
                url=item["fileurl"],
                size=size,
                mtime=int(item.get("timemodified") or 0),
            )
            if max_bytes is not None and size > max_bytes:
                pf.status = "grande"
            elif assume and assume.get(target) == size:
                pf.status = "existe"  # vai existir depois de arrumar as pastas antigas
            elif target.exists():
                same = target.stat().st_size == size
                pf.status = "existe" if same else "atualizar"
            plan.files.append(pf)
    return plan, all_contents


def write_index(
    dest: Path, course: dict, contents: list[dict], plan: Plan, dirname: str | None = None
) -> Path:
    """Escreve `_indice.md` na pasta da disciplina com secções, ficheiros e ligações."""
    cdir = dest / (dirname or course_dir_name(course))
    cdir.mkdir(parents=True, exist_ok=True)
    files_by_section: dict[str, list[PlannedFile]] = {}
    for f in plan.files:
        if f.course == cdir.name:
            files_by_section.setdefault(f.section, []).append(f)
    lines = [f"# {course.get('fullname', course['id'])}", "", f"ID Moodle: {course['id']}", ""]
    for idx, section in enumerate(contents):
        sdir = section_dir_name(idx, section)
        lines.append(f"## {section.get('name') or 'Secção'}")
        for f in files_by_section.get(sdir, []):
            lines.append(f"- {f.module or f.path.name}: `{f.path.relative_to(cdir)}`")
        for c, s, name, url in plan.links:
            if c == cdir.name and s == sdir:
                lines.append(f"- {name}: {url}")
        lines.append("")
    path = cdir / "_indice.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_group_index(dest: Path, dirname: str, courses: list[dict], plan: Plan) -> Path:
    """Um `_indice.md` por pasta de disciplina, com todas as turmas/anos Moodle fundidos."""
    cdir = dest / dirname
    cdir.mkdir(parents=True, exist_ok=True)
    lines = [f"# {dirname}", "", "Cursos Moodle fundidos nesta pasta:"]
    lines += [f"- {c.get('fullname', c['id'])} (ID {c['id']})" for c in courses]
    lines.append("")
    sections = sorted({f.section for f in plan.files if f.course == dirname}
                      | {s for c, s, _n, _u in plan.links if c == dirname})
    for sdir in sections:
        lines.append(f"## {sdir}")
        for f in sorted((f for f in plan.files if f.course == dirname and f.section == sdir),
                        key=lambda f: str(f.path)):
            lines.append(f"- {f.module or f.path.name}: `{f.path.relative_to(cdir)}`")
        for c, s, name, url in dict.fromkeys(plan.links):
            if c == dirname and s == sdir:
                lines.append(f"- {name}: {url}")
        lines.append("")
    path = cdir / "_indice.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


_LEGACY = re.compile(r"^(?P<name>.+) \((?P<id>\d+)\)$")


@dataclass
class Migration:
    old_dirs: list[Path] = field(default_factory=list)
    moves: list[tuple[Path, Path]] = field(default_factory=list)  # origem, destino
    duplicates: int = 0  # ficheiros iguais (nome e tamanho) que já existem no destino


def plan_migration(dest: Path, course_ids: set[int]) -> Migration:
    """Pastas antigas 'Nome (ID)' cujo ID é um curso do utilizador: funde-as em 'Nome'."""
    mig = Migration()
    if not dest.is_dir():
        return mig
    taken: dict[Path, int] = {}
    for old in sorted(p for p in dest.iterdir() if p.is_dir()):
        m = _LEGACY.match(old.name)
        if not m or int(m["id"]) not in course_ids:
            continue
        mig.old_dirs.append(old)
        for src in sorted(p for p in old.rglob("*") if p.is_file() and p.name != "_indice.md"):
            target = dest / m["name"] / src.relative_to(old)
            size = src.stat().st_size
            if target.exists() and target.stat().st_size == size or taken.get(target) == size:
                mig.duplicates += 1
                continue
            n = 2
            while target.exists() or target in taken:
                target = target.with_name(f"{target.stem} ({n}){target.suffix}")
                n += 1
            taken[target] = size
            mig.moves.append((src, target))
    return mig


def apply_migration(mig: Migration) -> list[Path]:
    """Move os ficheiros únicos e manda as pastas antigas para o Lixo (reversível). Devolve as que não foi possível pôr no Lixo."""
    for src, target in mig.moves:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(target))
    left: list[Path] = []
    for old in mig.old_dirs:
        try:
            subprocess.run(["trash", str(old)], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            left.append(old)
    return left


def item_stem(item: dict) -> str:
    return Path(slug(item.get("filename", "ficheiro"), 120)).stem


def human(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"
