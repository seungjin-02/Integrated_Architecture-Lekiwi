"""Prepare and verify the native modules bundled with the field control center."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil

MANIFEST = "xlerobot-hook-plan.json"
FINGERPRINTS = {
    "lekiwi_web_operator/__main__.py": "b9516924952eddff034366c6f83d5f6ea4d0b551dbcb0122baec440de3924746",
    "lekiwi_web_operator/follower_calibration.py": "e938b3a854b3b9a80ee12ad4835a881c952aae177c577538ea866effc5813628",
    "lekiwi_web_operator/http_server.py": "a24539116132611dd0c27ac013e7f3dc26d5cb24dc4715db8ff30f018ecae117",
    "lekiwi_web_operator/hub.py": "b3f0e465f471693e6445e592c11a82ace2e0c865c32e7f515c9b7cc8b609fd90",
    "lekiwi_web_operator/pick_motion_proxy.py": "89fb901acb39d617800cb7d954e55ed61b31bebfef63d67619fb068511cf2fef",
    "lekiwi_web_operator/processes.py": "948aef06e0f04910d708985226648e253d4928037bb02f373d193b6e04079566",
    "lekiwi_web_operator/robot.py": "604057ecd449c5fff56f99ba1cddb90a1988b69e684bb979e6e309d164b378b1",
    "lekiwi_web_operator/robot_api.py": "0e7880c38c53dad73076a7cc631b2dbf1514b0ab17e78abd4877c1cccfe1c616",
    "lekiwi_web_operator/ros_node.py": "4662b537c7e3ac4c425f24f8b897f903134611468008bc92e1b2c3087cadf18c",
    "lekiwi_web_operator/system_info.py": "cb34b810479d45ae87343fd0a4ea1a84ffa34ec002616f95bb76aa9d09e96ec2"
}


def source_digest(source, name):
    target = source / name
    if target.is_symlink() or not target.is_file() or not target.resolve().is_relative_to(source):
        raise ValueError("Unsupported native source layout")
    if target.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Unsupported native source size")
    return hashlib.sha256(target.read_bytes()).hexdigest()


def verify_source(source):
    source = Path(source).resolve(strict=True)
    for name, expected in FINGERPRINTS.items():
        if source_digest(source, name) != expected:
            raise ValueError(f"Native source fingerprint differs: {name}")
    return source


def verify_prepared(source):
    source = verify_source(source)
    path = source / MANIFEST
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
        raise ValueError("Prepare an explicit native source copy")
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan != {"schema_version": 1, "fingerprints": FINGERPRINTS}:
        raise ValueError("Invalid native hook plan")
    return source


def prepare_copy(source, output):
    source = verify_source(source)
    requested = Path(output).absolute()
    # Do not recurse into source, replace a live tree, or follow linked parents.
    for component in (requested, *requested.parents):
        if component.is_symlink() or getattr(component, "is_junction", lambda: False)():
            raise ValueError("Linked output paths are not supported")
    output = requested.resolve()
    if (
        output.exists()
        or output.is_relative_to(source)
        or source.is_relative_to(output)
    ):
        raise ValueError("Output must be a new directory outside the source tree")
    for target in source.rglob("*"):
        if ".git" in target.relative_to(source).parts:
            continue
        if target.is_symlink() or getattr(target, "is_junction", lambda: False)():
            raise ValueError("Linked native source content is not copied")
    shutil.copytree(
        source,
        output,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", MANIFEST),
    )
    plan = {"schema_version": 1, "fingerprints": FINGERPRINTS}
    (output / MANIFEST).write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    verify_prepared(output)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        required=True,
        help="Inspected upstream source directory (read only)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New explicit copy directory; never the original",
    )
    args = parser.parse_args(argv)
    try:
        output = prepare_copy(args.source, args.output)
    except (OSError, ValueError, json.JSONDecodeError):
        parser.exit(
            1,
            "Native copy preparation failed; check target and supported source fingerprint.\n",
        )
    print(f"Prepared native source: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
