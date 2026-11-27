from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import urllib.error
import urllib.request
import zlib

from src.graph import DependencyGraph, GraphError

PLANTUML_SERVER_BASE = "https://www.plantuml.com/plantuml/png"
PLANTUML_TIMEOUT_SECONDS = 15
PLANTUML_ALPHABET = (
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"
)
STANDARD_ALPHABET = (
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
)
PLANTUML_TRANSLATION = str.maketrans(STANDARD_ALPHABET, PLANTUML_ALPHABET)

ZLIB_COMPRESSION_LEVEL = 9
ZLIB_HEADER_BYTES = 2
ZLIB_CHECKSUM_BYTES = 4

FIRST_BYTE_INDEX = 0
SECOND_BYTE_INDEX = 1
THIRD_BYTE_INDEX = 2

DEFLATE_BLOCK_SIZE = 3
DEFAULT_BYTE_VALUE = 0
FIRST_BYTE_SHIFT = 2
FIRST_BYTE_MASK = 0x3
SECOND_BYTE_SHIFT = 4
SECOND_BYTE_MASK = 0xF
THIRD_BYTE_SHIFT = 6
SIX_BIT_MASK = 0x3F
MIN_CHUNK_FOR_THIRD_CHAR = 2
MIN_CHUNK_FOR_FOURTH_CHAR = 3

LAST_ITEM_OFFSET = 1
TREE_BRANCH_MIDDLE = "├── "
TREE_BRANCH_LAST = "└── "
TREE_INDENT_MORE = "│   "
TREE_INDENT_LAST = "    "


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _strip_zlib_wrapper(compressed: bytes) -> bytes:
    end_index = len(compressed) - ZLIB_CHECKSUM_BYTES
    return compressed[ZLIB_HEADER_BYTES:end_index]


def _encode_plantuml(text: str) -> str:
    compressed = zlib.compress(
        text.encode("utf-8"),
        level=ZLIB_COMPRESSION_LEVEL,
    )
    raw_deflate = _strip_zlib_wrapper(compressed)

    encoded_chars: list[str] = []
    for index in range(0, len(raw_deflate), DEFLATE_BLOCK_SIZE):
        chunk = raw_deflate[index : index + DEFLATE_BLOCK_SIZE]
        b1 = chunk[FIRST_BYTE_INDEX]
        b2 = (
            chunk[SECOND_BYTE_INDEX]
            if len(chunk) >= MIN_CHUNK_FOR_THIRD_CHAR
            else DEFAULT_BYTE_VALUE
        )
        b3 = (
            chunk[THIRD_BYTE_INDEX]
            if len(chunk) >= MIN_CHUNK_FOR_FOURTH_CHAR
            else DEFAULT_BYTE_VALUE
        )

        c1 = b1 >> FIRST_BYTE_SHIFT
        c2 = ((b1 & FIRST_BYTE_MASK) << SECOND_BYTE_SHIFT) | (
            b2 >> SECOND_BYTE_SHIFT
        )
        c3 = ((b2 & SECOND_BYTE_MASK) << FIRST_BYTE_SHIFT) | (
            b3 >> THIRD_BYTE_SHIFT
        )
        c4 = b3 & SIX_BIT_MASK

        encoded_chars.append(PLANTUML_ALPHABET[c1])
        encoded_chars.append(PLANTUML_ALPHABET[c2])
        if len(chunk) >= MIN_CHUNK_FOR_THIRD_CHAR:
            encoded_chars.append(PLANTUML_ALPHABET[c3])
        if len(chunk) >= MIN_CHUNK_FOR_FOURTH_CHAR:
            encoded_chars.append(PLANTUML_ALPHABET[c4])

    return "".join(encoded_chars)


def generate_plantuml(graph: DependencyGraph) -> str:
    lines = [
        "@startuml",
        "left to right direction",
        "skinparam shadowing false",
        "skinparam componentStyle rectangle",
    ]

    if not graph.dependencies:
        lines.append("@enduml")
        return "\n".join(lines)

    referenced_targets: set[str] = set()
    for deps in graph.dependencies.values():
        referenced_targets.update(deps)

    for package, deps in graph.dependencies.items():
        safe_package = _escape_label(package)
        if not deps and package not in referenced_targets:
            lines.append(f"[{safe_package}]")
        for dep in deps:
            safe_dep = _escape_label(dep)
            lines.append(f'"{safe_package}" --> "{safe_dep}"')

    lines.append("@enduml")
    return "\n".join(lines)


def _render_png_via_cli(plantuml_text: str, output_path: Path) -> bool:
    plantuml_bin = shutil.which("plantuml")
    if not plantuml_bin:
        return False

    puml_path = output_path.with_suffix(".puml")
    puml_path.write_text(plantuml_text, encoding="utf-8")

    try:
        completed = subprocess.run(
            [plantuml_bin, "-tpng", str(puml_path)],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        raise GraphError(f"Ошибка запуска PlantUML CLI: {error}") from error

    if completed.returncode != 0:
        stderr_msg = completed.stderr.strip() or completed.stdout.strip()
        raise GraphError(
            f"PlantUML завершился с ошибкой "
            f"(код {completed.returncode}): {stderr_msg}"
        )

    if not output_path.exists():
        raise GraphError(
            f"PlantUML не создал ожидаемый PNG-файл '{output_path}'."
        )
    return True


def _render_png_via_server(plantuml_text: str, output_path: Path) -> None:
    encoded = _encode_plantuml(plantuml_text)
    url = f"{PLANTUML_SERVER_BASE}/{encoded}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "alpine-dep-visualizer/1.0"},
    )
    try:
        with urllib.request.urlopen(
            request,
            timeout=PLANTUML_TIMEOUT_SECONDS,
        ) as resp:
            png_bytes = resp.read()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise GraphError(
            f"Не удалось получить PNG с сервера PlantUML: {error}"
        ) from error

    if not png_bytes:
        raise GraphError("Сервер PlantUML вернул пустой ответ.")

    output_path.write_bytes(png_bytes)


def save_graph_png(graph: DependencyGraph, image_file: str) -> Path:
    output_path = Path(image_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    plantuml_text = generate_plantuml(graph)

    if _render_png_via_cli(plantuml_text, output_path):
        return output_path

    _render_png_via_server(plantuml_text, output_path)
    return output_path


def format_ascii_tree(graph: DependencyGraph, root_package: str) -> str:
    if root_package not in graph.dependencies:
        return root_package

    lines = [root_package]

    def _walk(node: str, prefix: str, ancestors: set[str]) -> None:
        deps = list(graph.dependencies.get(node, ()))
        last_index = len(deps) - LAST_ITEM_OFFSET
        for idx, dep in enumerate(deps):
            is_last = idx == last_index
            connector = TREE_BRANCH_LAST if is_last else TREE_BRANCH_MIDDLE
            indent = TREE_INDENT_LAST if is_last else TREE_INDENT_MORE
            next_prefix = prefix + indent

            if dep in ancestors:
                lines.append(f"{prefix}{connector}{dep} (cycle)")
                continue

            lines.append(f"{prefix}{connector}{dep}")
            _walk(dep, next_prefix, ancestors | {dep})

    _walk(root_package, "", {root_package})
    return "\n".join(lines)