"""Preview a complete CESAR installation; never overwrite existing files."""

import argparse
import json
from pathlib import Path
import re


def native_agent(host, role, content, worker_model, supervisor_model):
    header, body = content.decode().split("\n---\n", 1)
    if host == "vscode":
        model = supervisor_model if role == "supervisor" else worker_model
        if model:
            header = "\n".join(
                f"model: {json.dumps(model)}" if line.startswith("model:") else line
                for line in header.splitlines()
            )
        return f".github/agents/{role}.agent.md", f"{header}\n---\n{body}".encode()
    if role == "supervisor":
        prompt = (
            "---\ndescription: CESAR native delegation\nargument-hint: <objective>\n---\n"
            + body
            + '\nUse Pi’s subagent tool with agentScope: "project", async: false, '
            "no parallel calls or forked history. Stay in the current parent session."
            "\n\nUser objective: $ARGUMENTS\n"
        )
        return ".pi/prompts/cesar.md", prompt.encode()
    tools = "read, grep, find, ls"
    if role == "production":
        tools += ", edit, write, bash"
    description = next(
        line for line in header.splitlines() if line.startswith("description:")
    )
    agent = f"---\nname: {role}\n{description}\nmodel: {json.dumps(worker_model)}\ntools: {tools}\n---\n{body}"
    return f".pi/agents/{role}.md", agent.encode()


def install(
    root,
    apply=False,
    *,
    mode="native",
    host="vscode",
    worker_model=None,
    supervisor_model=None,
):
    if mode not in ("native", "managed") or host not in ("vscode", "pi"):
        raise ValueError("unsupported mode or host")
    if mode == "managed" and (host != "vscode" or worker_model or supervisor_model):
        raise ValueError("managed mode uses runtime configuration, not native options")
    for model in (worker_model, supervisor_model):
        if model is not None and not re.fullmatch(r"[\w][\w. /():+-]{0,127}", model):
            raise ValueError("invalid model name")
    if host == "pi" and (
        supervisor_model
        or not worker_model
        or not re.fullmatch(r"[\w.-]+/[\w./-]+", worker_model)
    ):
        raise ValueError(
            "Pi uses the current parent; supply --worker-model provider/model"
        )
    root = root.resolve(strict=True)
    skill = Path(__file__).resolve().parents[1]
    base = skill.parents[1]
    github = base if base.name == ".github" else base / ".github"
    files = {}
    for role in ("supervisor", "production", "assurance"):
        source = github / f"agents/{role}.agent.md"
        if source.resolve() != source:
            raise ValueError(f"linked agent: {role}")
        content = source.read_bytes()
        if mode == "native":
            path, content = native_agent(
                host, role, content, worker_model, supervisor_model
            )
        else:
            path = f".github/agents/{role}.agent.md"
        files[path] = content
    if mode == "managed":
        for name in ("cesar.py", "providers.py"):
            source = github / "cesar" / name
            if source.resolve() != source:
                raise ValueError(f"linked runtime: {name}")
            files[f".github/cesar/{name}"] = source.read_bytes()
        for name in ("SKILL.md", "references/operator.md", "scripts/install.py"):
            source = skill / name
            if source.resolve() != source:
                raise ValueError(f"linked skill: {name}")
            files[f".github/skills/cesar-hybrid/{name}"] = source.read_bytes()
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
    for rel, content in files.items():
        target = root / rel
        if target.resolve() != target or target.is_symlink():
            raise ValueError(f"linked installation path: {rel}")
        if target.exists():
            if not target.is_file() or target.read_bytes() != content:
                raise ValueError(f"conflict: back up and compare {rel}")
        else:
            pending[target] = content
    if not pending:
        print("unchanged", root)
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
    parser.add_argument("--mode", choices=("native", "managed"), default="native")
    parser.add_argument("--host", choices=("vscode", "pi"), default="vscode")
    parser.add_argument("--worker-model")
    parser.add_argument("--supervisor-model")
    args = parser.parse_args()
    try:
        install(**vars(args))
    except (ValueError, OSError) as error:
        parser.error(str(error))
