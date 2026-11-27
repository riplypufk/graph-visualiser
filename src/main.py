from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
from src.graph import (
    GraphError,
    DependencyGraph,
    build_test_graph,
    build_real_dependency_graph,
    parse_test_repository,
    format_load_order,
    get_load_order,
)
from src.visualization import (
    format_ascii_tree,
    generate_plantuml,
    save_graph_png,
)
from src.dependencies import (
    DependencyError,
    get_direct_dependencies,
    load_repository_packages,
)

import yaml

EXIT_CONFIG_ERROR = 2
EXIT_GRAPH_ERROR = 3


REQUIRED_KEYS = {
    "package_name",
    "repository",
    "test_repository_mode",
    "package_version",
    "graph_image_file",
    "ascii_tree",
    "load_order"
}

PACKAGE_PATTERN = r"[A-Za-z0-9+_.-]+"
VERSION_PATTERN = r"[A-Za-z0-9+_.:~-]+"


@dataclass(frozen=True)
class Config:
    package_name: str
    repository: str
    test_repository_mode: bool
    package_version: str
    graph_image_file: str
    ascii_tree: bool
    load_order: bool


class ConfigError(Exception):
    """Ошибка чтения или проверки конфигурации."""


def validate_package_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        message = (
            "Параметр 'package_name' должен быть непустой строкой."
        )
        raise ConfigError(message)

    value = value.strip()

    if not re.fullmatch(PACKAGE_PATTERN, value):
        message = (
            "Параметр 'package_name' содержит недопустимые символы."
        )
        raise ConfigError(message)

    return value


def validate_version(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        message = (
            "Параметр 'package_version' должен быть непустой строкой."
        )
        raise ConfigError(message)

    value = value.strip()

    if not re.fullmatch(VERSION_PATTERN, value):
        message = (
            "Параметр 'package_version' содержит недопустимые символы."
        )
        raise ConfigError(message)

    return value


def validate_boolean(value: object, key: str) -> bool:
    if type(value) is not bool:
        raise ConfigError(
            f"Параметр '{key}' должен быть true или false."
        )

    return value


def validate_image_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        message = (
            "Параметр 'graph_image_file' не должен быть пустым."
        )
        raise ConfigError(message)

    value = value.strip()

    invalid_path = Path(value).name != value
    invalid_extension = not value.lower().endswith(".png")

    if invalid_path or invalid_extension:
        message = (
            "Параметр 'graph_image_file' должен быть именем PNG-файла."
        )
        raise ConfigError(message)

    return value


def validate_repository(
    value: object,
    test_mode: bool,
    config_dir: Path,
) -> str:
    if not isinstance(value, str) or not value.strip():
        message = "Параметр 'repository' должен быть непустой строкой."
        raise ConfigError(message)

    value = value.strip()

    if test_mode:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = (config_dir / path).resolve()

        validate_test_file(path)
        return str(path)

    validate_repository_url(value)
    return value


def validate_test_file(path: Path) -> None:
    if not path.exists():
        raise ConfigError(
            f"Тестовый файл репозитория не найден: {path}"
        )

    if not path.is_file():
        message = (
            "В параметре 'repository' требуется путь к файлу."
        )
        raise ConfigError(message)


def validate_repository_url(value: str) -> None:
    parsed = urlparse(value)
    valid_scheme = parsed.scheme in {"http", "https"}

    if not valid_scheme or not parsed.netloc:
        message = (
            "Параметр 'repository' должен быть HTTP(S) URL."
        )
        raise ConfigError(message)


def check_keys(data: dict) -> None:
    missing = REQUIRED_KEYS - data.keys()
    unknown = data.keys() - REQUIRED_KEYS
    errors = []

    errors.extend(
        f"Отсутствует параметр: {key}"
        for key in sorted(missing)
    )

    errors.extend(
        f"Неизвестный параметр: {key}"
        for key in sorted(unknown)
    )

    if errors:
        raise ConfigError("\n".join(errors))


def validate_config(data: object, config_dir: Path) -> Config:
    if not isinstance(data, dict):
        message = "YAML должен содержать набор ключей и значений."
        raise ConfigError(message)

    check_keys(data)

    test_mode = validate_boolean(
        data["test_repository_mode"],
        "test_repository_mode",
    )

    return Config(
        package_name=validate_package_name(data["package_name"]),
        repository=validate_repository(
            data["repository"],
            test_mode,
            config_dir,
        ),
        test_repository_mode=test_mode,
        package_version=validate_version(data["package_version"]),
        graph_image_file=validate_image_name(data["graph_image_file"]),
        ascii_tree=validate_boolean(
            data["ascii_tree"],
            "ascii_tree",
        ),
        load_order=validate_boolean(
                    data["load_order"],
                    "load_order",
                )
    )


def load_config(config_path: Path) -> Config:
    try:
        with open(config_path, "r", encoding="utf-8") as file:
            data = yaml.safe_load(file)

        return validate_config(data, config_path.parent)

    except OSError as error:
        raise ConfigError(
            f"Не удалось прочитать конфигурацию: {error}"
        ) from error
    except yaml.YAMLError as error:
        raise ConfigError(
            f"Ошибка разбора YAML: {error}"
        ) from error

def build_dependency_graph(config: Config) -> DependencyGraph:
    if config.test_repository_mode:
        return build_test_graph(
            root_package=config.package_name,
            repository_path=config.repository,
        )

    return build_real_dependency_graph(
        repository=config.repository,
        package_name=config.package_name,
        package_version=config.package_version,
    )


def print_dependency_graph(graph: DependencyGraph) -> None:
    print("Граф зависимостей:")

    for package, dependencies in graph.dependencies.items():
        if dependencies:
            print(
                f"{package} -> {' '.join(dependencies)}"
            )
        else:
            print(f"{package} ->")

def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path("config.yaml"),
        help="путь к YAML-конфигурации",
    )

    return parser.parse_args()


def main() -> int:
    args = parse_arguments()

    try:
        config = load_config(args.config)

    except ConfigError as error:
        print(
            f"Ошибка конфигурации:\n{error}",
            file=sys.stderr,
        )
        return EXIT_CONFIG_ERROR

    try:
        graph = build_dependency_graph(config)
        print_dependency_graph(graph)

        if config.load_order:
            load_order = get_load_order(graph, config.package_name)
            print(format_load_order(load_order))

        plantuml_code = generate_plantuml(graph)
        print("\nPlantUML:")
        print(plantuml_code)

        saved_image = save_graph_png(graph, config.graph_image_file)
        print(f"\nИзображение графа сохранено: {saved_image}")

        if config.ascii_tree:
            print("\nASCII-дерево зависимостей:")
            print(format_ascii_tree(graph, config.package_name))

    except GraphError as error:
        print(f"Ошибка графа: {error}", file=sys.stderr)
        return EXIT_GRAPH_ERROR


if __name__ == "__main__":
    raise SystemExit(main())