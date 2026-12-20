import re
from collections.abc import Iterable
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from unicodedata import category


def _words(text: str) -> str:
    # Preserve Unicode spellings, including combining marks in Indian languages.
    normalized = "".join(
        char if char.isalnum() or category(char).startswith("M") else " "
        for char in text.casefold()
    )
    return f" {' '.join(normalized.split())} "


@dataclass(frozen=True)
class PromptNode:
    text: str
    always: bool
    keywords: tuple[str, ...]
    requires: tuple[str, ...]


@dataclass(frozen=True)
class ObjectGraph:
    heading: str
    nodes: dict[str, PromptNode]

    @classmethod
    def read(cls, path: Path) -> "ObjectGraph":
        try:
            return cls.parse(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ValueError(f"Invalid ObjectGraph in {path.name}: {error}") from error

    @classmethod
    def parse(cls, source: str) -> "ObjectGraph":
        header, *sections = re.split(
            r"(?m)^::(meta|index|node\[[\w-]+\])[ \t]*$", source
        )
        if header.strip():
            raise ValueError("Expected an ObjectGraph section.")

        meta = {}
        index = {}
        bodies = {}
        seen = set()
        for section, body in zip(sections[::2], sections[1::2], strict=True):
            if section in seen:
                raise ValueError(f"Duplicate section {section!r}.")
            seen.add(section)
            if section == "meta":
                for line in body.strip().splitlines():
                    key, separator, value = line.partition(":")
                    if not separator or not key.strip() or not value.strip():
                        raise ValueError(f"Invalid metadata line {line!r}.")
                    meta[key.strip()] = value.strip()
            elif section == "index":
                for line in body.strip().splitlines():
                    if not line.strip() or line.lstrip().startswith("#"):
                        continue
                    fields = [field.strip() for field in line.split("|")]
                    if len(fields) != 5:
                        raise ValueError(f"Invalid index row {line!r}.")
                    name, node_type, scope, confidence, keywords = fields
                    if (
                        not re.fullmatch(r"[\w-]+", name)
                        or name in index
                        or not node_type
                        or scope not in {"all", "always"}
                        or not 0 <= float(confidence) <= 1
                    ):
                        raise ValueError(f"Invalid index row {line!r}.")
                    terms = tuple(
                        term
                        for keyword in (name, *keywords.split(","))
                        if (term := _words(keyword)).strip()
                    )
                    index[name] = (scope == "always", terms)
            else:
                bodies[section.removeprefix("node[").removesuffix("]")] = body

        if not meta.get("title") or not index or index.keys() != bodies.keys():
            raise ValueError(
                "A title and matching index rows and node definitions are required."
            )

        nodes = {}
        for name, (always, keywords) in index.items():
            body = re.fullmatch(
                r"::(?:dense|steps)[ \t]*\n(.*?)(?:\n::edges[ \t]*\n(.*?))?\n::end",
                bodies[name].strip(),
                re.DOTALL,
            )
            if not body or not body[1].strip() or re.search(r"(?m)^::", body[1]):
                raise ValueError(f"Invalid body for node {name!r}.")
            requires = []
            for line in (body[2] or "").splitlines():
                edge = re.fullmatch(r"->\[:requires\]\s+([\w-]+)", line.strip())
                if not edge or edge[1] not in index:
                    raise ValueError(f"Invalid dependency in node {name!r}: {line!r}.")
                requires.append(edge[1])
            nodes[name] = PromptNode(body[1].strip(), always, keywords, tuple(requires))

        try:
            dependencies = {name: node.requires for name, node in nodes.items()}
            TopologicalSorter(dependencies).prepare()
        except CycleError as error:
            raise ValueError(f"Cyclic node dependencies: {error.args[1]}.") from error

        return cls(f"{meta.get('heading', '#')} {meta['title']}", nodes)

    def render(self, queries: Iterable[str] = ()) -> str:
        """Render always-on nodes and the first matching query's dependency closure."""
        selected = {name for name, node in self.nodes.items() if node.always}
        for query in queries:
            normalized = _words(query)
            matches = {
                name
                for name, node in self.nodes.items()
                if not node.always and any(term in normalized for term in node.keywords)
            }
            if matches:
                selected.update(matches)
                break

        pending = list(selected)
        while pending:
            for dependency in self.nodes[pending.pop()].requires:
                if dependency not in selected:
                    selected.add(dependency)
                    pending.append(dependency)

        texts = (node.text for name, node in self.nodes.items() if name in selected)
        return "\n\n".join((self.heading, *texts))
