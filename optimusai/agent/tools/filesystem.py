"""Outils fichiers : lecture, écriture, édition, listing, suppression."""
from __future__ import annotations

import shutil
from pathlib import Path

from .base import Tool, ToolContext


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


def _is_secret(path: Path) -> bool:
    return path.name.lower().startswith(".env")


class ReadFile(Tool):
    name = "read_file"
    description = ("Lit un fichier texte (numéroté). Utiliser offset/limit pour les gros fichiers. "
                   "Les fichiers .env sont refusés (clés secrètes).")
    parameters = _schema({"path": {"type": "string"},
                          "offset": {"type": "integer", "description": "ligne de départ (1 = début)"},
                          "limit": {"type": "integer", "description": "nombre de lignes (défaut 400)"}}, ["path"])
    read_only = True

    async def run(self, ctx: ToolContext, path: str, offset: int = 1, limit: int = 400) -> str:
        p = ctx.resolve_path(path)
        if _is_secret(p):
            raise PermissionError("les fichiers .env contiennent des clés secrètes et ne sont pas lus.")
        if not p.is_file():
            return f"Introuvable : {p}"
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        offset = max(1, int(offset))
        chunk = lines[offset - 1: offset - 1 + int(limit)]
        body = "\n".join(f"{offset + i:>5}\t{l}" for i, l in enumerate(chunk))
        more = len(lines) - (offset - 1 + len(chunk))
        return body + (f"\n...[{more} ligne(s) restante(s), utilisez offset={offset + len(chunk)}]" if more > 0 else "")


class ListDir(Tool):
    name = "list_dir"
    description = "Liste le contenu d'un dossier ([D] dossier, [F] fichier)."
    parameters = _schema({"path": {"type": "string"}}, [])
    read_only = True

    async def run(self, ctx: ToolContext, path: str = ".") -> str:
        p = ctx.resolve_path(path)
        if not p.is_dir():
            return f"Pas un dossier : {p}"
        items = sorted(p.iterdir(), key=lambda i: (not i.is_dir(), i.name.lower()))
        return "\n".join(("[D] " if i.is_dir() else "[F] ") + i.name for i in items) or "(vide)"


class WriteFile(Tool):
    name = "write_file"
    description = "Crée ou remplace un fichier (les dossiers parents sont créés)."
    parameters = _schema({"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"])

    async def run(self, ctx: ToolContext, path: str, content: str) -> str:
        p = ctx.resolve_path(path)
        if _is_secret(p):
            raise PermissionError("écriture des fichiers .env interdite.")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Fichier écrit : {p} ({len(content)} caractères)"


class EditFile(Tool):
    name = "edit_file"
    description = ("Remplace un texte exact dans un fichier. old_string doit être unique "
                   "(sinon fournir plus de contexte ou replace_all=true).")
    parameters = _schema({"path": {"type": "string"}, "old_string": {"type": "string"},
                          "new_string": {"type": "string"}, "replace_all": {"type": "boolean"}},
                         ["path", "old_string", "new_string"])

    async def run(self, ctx: ToolContext, path: str, old_string: str, new_string: str,
                  replace_all: bool = False) -> str:
        p = ctx.resolve_path(path)
        if not p.is_file():
            return f"Introuvable : {p}"
        text = p.read_text(encoding="utf-8")
        n = text.count(old_string)
        if n == 0:
            return "Échec : old_string introuvable (respectez exactement espaces et retours à la ligne)."
        if n > 1 and not replace_all:
            return f"Échec : old_string apparaît {n} fois ; ajoutez du contexte ou utilisez replace_all."
        p.write_text(text.replace(old_string, new_string) if replace_all else text.replace(old_string, new_string, 1),
                     encoding="utf-8")
        return f"Édité : {p} ({n if replace_all else 1} remplacement(s))"


class CreateDir(Tool):
    name = "create_dir"
    description = "Crée un dossier (et ses parents)."
    parameters = _schema({"path": {"type": "string"}}, ["path"])

    async def run(self, ctx: ToolContext, path: str) -> str:
        p = ctx.resolve_path(path)
        p.mkdir(parents=True, exist_ok=True)
        return f"Dossier créé : {p}"


class DeletePath(Tool):
    name = "delete_path"
    description = "Supprime un fichier ou un dossier. Toujours soumis à confirmation de l'utilisateur."
    parameters = _schema({"path": {"type": "string"}}, ["path"])

    async def run(self, ctx: ToolContext, path: str) -> str:
        p = ctx.resolve_path(path)
        if p == Path(p.anchor) or p == Path.home().resolve() or p == ctx.workspace.resolve():
            raise PermissionError("suppression de la racine, du dossier personnel ou du workspace interdite.")
        if not p.exists():
            return "Introuvable."
        ok, why = await ctx.approvals.request(ctx, "suppression", str(p), dangerous=True)
        if not ok:
            return why
        shutil.rmtree(p) if p.is_dir() else p.unlink()
        return f"Supprimé : {p}"
