"""Preview a complete CESAR installation; never overwrite existing files."""

import argparse
from pathlib import Path


def install(root, apply=False):
    root = root.resolve(strict=True)
    skill = Path(__file__).resolve().parents[1]
    base = skill.parents[1]
    github = base if base.name == ".github" else base / ".github"
    files = {
        **{
            f"agents/{role}.agent.md": github / f"agents/{role}.agent.md"
            for role in ("supervisor", "production", "assurance")
        },
        **{
            f"cesar/{name}": github / "cesar" / name
            for name in ("cesar.py", "providers.py")
        },
        **{
            f"skills/cesar-hybrid/{name}": skill / name
            for name in (
                "SKILL.md",
                "example.json",
                "references/operator.md",
                "scripts/install.py",
            )
        },
    }
    for rel in (
        "AGENTS.md",
        ".agent-memory",
        ".github/copilot-instructions.md",
        ".github/agents",
    ):
        if (root / rel).exists():
            print("retain and review", rel)
    dest = root / ".github"
    for legacy in (
        "agents/cesar.agent.md",
        "agents/reviewer.agent.md",
        "skills/cesar-hybrid/scripts/cesar.py",
        "skills/cesar-hybrid/scripts/providers.py",
    ):
        if (dest / legacy).exists():
            raise ValueError(
                f"review and archive legacy file before migration: {legacy}"
            )
    pending = {}
    for rel, source in files.items():
        target = dest / rel
        if (
            target.resolve() != target
            or target.is_symlink()
            or source.resolve() != source
        ):
            raise ValueError(f"linked installation path: {rel}")
        content = source.read_bytes()
        if target.exists():
            if not target.is_file() or target.read_bytes() != content:
                raise ValueError(f"conflict: back up and compare {rel}")
        else:
            pending[target] = content
    if not pending:
        print("unchanged", dest)
    for target, content in pending.items():
        print("install" if apply else "would install", target)
        if apply:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                out.write(content)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        install(args.root, args.apply)
    except (ValueError, OSError) as error:
        parser.error(str(error))
