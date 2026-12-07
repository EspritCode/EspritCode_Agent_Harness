"""Skills : dossiers d'instructions (SKILL.md) chargés à la demande par l'agent."""
from __future__ import annotations

import re
from pathlib import Path

from ..config import HOME

BUNDLED = Path(__file__).resolve().parent.parent / "skills"


def parse_skill(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    name, desc, body = path.parent.name, "", text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip() == "name":
                    name = v.strip()
                elif k.strip() == "description":
                    desc = v.strip()
        body = m.group(2)
    return {"name": name, "description": desc, "body": body.strip(), "path": str(path)}


def discover_skills(workspace: Path) -> dict[str, dict[str, str]]:
    """Ordre de priorité croissant : livrées < globales (~/.optimusai) < workspace."""
    skills: dict[str, dict[str, str]] = {}
    for root in (BUNDLED, HOME / "skills", workspace / "skills"):
        if root.is_dir():
            for f in sorted(root.glob("*/SKILL.md")):
                s = parse_skill(f)
                skills[s["name"]] = s
    return skills
