"""Planeia e executa a sincronização: uma pasta por disciplina, uma subpasta por secção."""

from __future__ import annotations

import re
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
    """Nome de pasta por curso; se dois cursos dão o mesmo nome, acrescenta o ID Moodle."""
    names = {c["id"]: course_dir_name(c) for c in courses}
    count: dict[str, int] = {}
    for n in names.values():
        count[n] = count.get(n, 0) + 1
    return {i: (f"{n} ({i})" if count[n] > 1 else n) for i, n in names.items()}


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
    client: MoodleClient, courses: list[dict], dest: Path, *, max_bytes: int | None = None
) -> tuple[Plan, dict[int, list[dict]]]:
    plan = Plan()
    all_contents: dict[int, list[dict]] = {}
    dest_resolved = dest.resolve()
    names = course_dir_names(courses)
    used: set[Path] = set()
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
            n = 2
            while target in used:  # mesmo nome na mesma pasta: não sobrepor
                target = target.with_name(f"{item_stem(item)} ({n}){Path(item.get('filename', '')).suffix}")
                n += 1
            used.add(target)
            size = int(item.get("filesize") or 0)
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


def item_stem(item: dict) -> str:
    return Path(slug(item.get("filename", "ficheiro"), 120)).stem


def human(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"
