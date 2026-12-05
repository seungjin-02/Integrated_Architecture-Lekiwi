"""Assemble the field control center from this checkout. Requires Python 3.10+."""

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory


PROJECT = Path(__file__).resolve().parent
RELEASE = "xlerobot-field-control-center"
DEMOS = ("xlerobot-field-control-center-demo.html", "xlerobot-operations-offline.html")


def relative_file(name):
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or path.as_posix() != name
            or ".." in path.parts or "\\" in name or ":" in name):
        raise ValueError(f"Invalid relative file in sources.tsv: {name!r}")
    return path


def read_source(root, name):
    path = root / relative_file(name)
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"Invalid source file: {name}")
    return path.read_bytes()


def assemble(project, output):
    project = project.resolve(strict=True)
    output = Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Choose a new output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".field-build-", dir=output.parent) as temp:
        staging = Path(temp) / "bundle"
        release = staging / RELEASE
        hashes = {}
        for row in (project / "sources.tsv").read_text(encoding="utf-8").splitlines():
            if not row or row.startswith("#"):
                continue
            name, repository_source, newline, mode, expected = row.split("\t")
            target = release / relative_file(name)
            if name == "SHA256SUMS" or name in hashes or mode not in {"644", "755"}:
                raise ValueError(f"Invalid file entry: {name}")
            if repository_source == "-":
                if newline != "raw" or expected != "-":
                    raise ValueError(f"Invalid overlay entry: {name}")
                data = read_source(project / "src", name)
            else:
                data = read_source(project.parent, repository_source)
                if newline in {"crlf", "lf"}:
                    data = data.replace(b"\r\n", b"\n")
                    if newline == "crlf":
                        data = data.replace(b"\n", b"\r\n")
                elif newline != "raw":
                    raise ValueError(f"Unknown newline mode: {newline}")
                if not re.fullmatch("[0-9a-f]{64}", expected):
                    raise ValueError(f"Invalid shared source hash: {repository_source}")
            digest = hashlib.sha256(data).hexdigest()
            if expected != "-" and digest != expected:
                raise ValueError(f"Shared source differs from reviewed release: {repository_source}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(int(mode, 8))
            hashes[name] = digest
        checksum = "".join(f"{hashes[name]}  {name}\n" for name in sorted(hashes))
        (release / "SHA256SUMS").write_bytes(checksum.encode("utf-8"))
        for name in DEMOS:
            (staging / name).write_bytes(read_source(project / "demos", name))
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"Output appeared during build: {output}")
        staging.rename(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for the release and both demos")
    args = parser.parse_args()
    try:
        output = assemble(PROJECT, args.output)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Assembly failed: {exc}\n")
    print(f"Created {output / RELEASE}")


if __name__ == "__main__":
    main()
