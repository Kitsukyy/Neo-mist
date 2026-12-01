"""Install the packaged NVIDIA NIM profile without replacing user settings."""
from __future__ import annotations

import argparse
import os
import sys
from importlib.resources import files
from pathlib import Path

CONFIG_FILES = ("settings.json", "constitution.json", "personality.json")


def install_profile(destination: Path | None = None) -> Path:
    target = (destination or Path.home() / ".config" / "neo-mist-nvidia").expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.mkdir(mode=0o700)
    created: list[Path] = []
    try:
        source = files("mist").joinpath("defaults", "nvidia")
        for name in CONFIG_FILES:
            path = target / name
            data = source.joinpath(name).read_bytes()
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            created.append(path)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
        return target
    except BaseException:
        for path in created:
            try:
                path.unlink()
            except OSError:
                pass
        try:
            target.rmdir()
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install the packaged NVIDIA NIM configuration")
    parser.add_argument("--config-dir", type=Path,
                        help="New destination (default: ~/.config/neo-mist-nvidia)")
    args = parser.parse_args(argv)
    try:
        target = install_profile(args.config_dir)
    except FileExistsError:
        print("A configuração de destino já existe; nenhum arquivo foi alterado.", file=sys.stderr)
        return 2
    except OSError:
        print("Não foi possível instalar a configuração NVIDIA.", file=sys.stderr)
        return 2
    print(f"Configuração NVIDIA criada em {target}.")
    print("A chave permanece em ~/.config/neo-mist/.env.")
    print(f"Inicie com: mist-desktop --config-dir {target} --allow-external")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
