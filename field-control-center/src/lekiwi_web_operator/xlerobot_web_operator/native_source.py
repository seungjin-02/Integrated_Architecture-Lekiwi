"""Prepare and verify a pinned copy of the native robot engine.

The pinned upstream tree is never patched in place. A hash
manifest records the supported boundary; the runner rechecks it before imports.
"""

import argparse
import hashlib
import json
from pathlib import Path
import shutil

UPSTREAM_COMMIT = "48f298c71dd54277e8086a58300703ffee1dbb8e"
EXPECTED = {
    "lekiwi_web_operator/http_server.py": "40d03969f6d95ca8354c099d37fef3bf82571e4d73ce6280f6924156525c25b7",
    "lekiwi_web_operator/robot.py": "888dbd8b5ea4d079f5296dea8e01606013a5ee1ffc071b482f729a3c02dd3ed0",
    "lekiwi_web_operator/robot_api.py": "0e7880c38c53dad73076a7cc631b2dbf1514b0ab17e78abd4877c1cccfe1c616",
    "lekiwi_web_operator/__main__.py": "068bd83f0f3f70afc11002fb4cc84680740f64f73abd0691d16a7bbacc314e9e",
}
PREVIOUS_NAVIGATION_CHANGES = {
    "lekiwi_web_operator/robot.py": "5539eabf6abe542d5edb51b382bc113ddac2fc6e41d50a69779f48620f054f47",
    "lekiwi_web_operator/ros_node.py": "1fa113124c3161e2b10cf71cf28ba653dbc0790b18127be8843548c261de7a88",
}
PROCESS_SOURCE = "lekiwi_web_operator/processes.py"
ORIGINAL_PROCESS_HASH = "0d9a6328ce8f2b4b2f19a0cb0e6e1bb210d10f95eff5125f02cbe75b225ccd66"
NAVIGATION_CHANGES = {
    **PREVIOUS_NAVIGATION_CHANGES,
    "lekiwi_web_operator/robot.py": "241935a230f22cc2b2904887408f1bc1c44eec3efcde1d75663c74d9e406f795",
    PROCESS_SOURCE: "0a84978b83db1e7e1a658ecd6c69f352ed8333125eefeec82442e5bb878e2c8e",
}
LIFECYCLE_CHANGES = {
    **NAVIGATION_CHANGES,
    "lekiwi_web_operator/robot.py": "7ef45d6fa8c83b4261bd569053ae97cff9143829ed9eba3c83383c5079879e45",
    "lekiwi_web_operator/ros_node.py": "ba48b360d525b51fb547249d4ffb79cb06421fc83c46f2e519bce4fe8daa2764",
}
GOAL_REPORTING_CHANGES = {
    **LIFECYCLE_CHANGES,
    "lekiwi_web_operator/ros_node.py": "6b82f26f74d9ad5c6ba88e8af253a57d5ea48293cd1905a99076e86e9c7fc39e",
}
SCAN_TIMING_CHANGES = {
    **GOAL_REPORTING_CHANGES,
    "lekiwi_web_operator/ros_node.py": "ca1f4b14f036014c922cc3882f409dcfec5cf753ee782ce71d29ebaa4f9887d1",
}
ROUNDTRIP_CHANGES = {
    **SCAN_TIMING_CHANGES,
    "lekiwi_web_operator/robot.py": "18cd1c6a86878863c6ebee2e57d0ef54ea9106c8799275f8e276b97955455fea",
    "lekiwi_web_operator/ros_node.py": "4566fb7a337fe8f5158c139afc9254ac362b8d9b2b644f94c334f11086af4fba",
}
ROUTE_PREVIEW_CHANGES = {
    **ROUNDTRIP_CHANGES,
    "lekiwi_web_operator/robot.py": "b07fbad479fbfd4bd78d7d66f7d77e06428356100ed7c973f897940c979c03d7",
    "lekiwi_web_operator/ros_node.py": "2b724babf73f691e0c691da19bfa434f993ad74acbb85f6add6da0d86f6c8794",
}
STRAIGHT_PREVIEW_CHANGES = {
    **ROUTE_PREVIEW_CHANGES,
    "lekiwi_web_operator/robot.py": "e728f409a5f759398541b1db651a5ab8b6006c78d8d3fa36f3e6e6127574a001",
}
COOPERATIVE_NAVIGATION_CHANGES = {'lekiwi_web_operator/processes.py': '0a84978b83db1e7e1a658ecd6c69f352ed8333125eefeec82442e5bb878e2c8e', 'lekiwi_web_operator/robot.py': 'e728f409a5f759398541b1db651a5ab8b6006c78d8d3fa36f3e6e6127574a001', 'lekiwi_web_operator/ros_node.py': '57722fada5110ae39689bcfdc496d6d78858216e8064b0e9d3b62d76a4fd4779'}
PREVIEW_ENDPOINT_CHANGES = {**COOPERATIVE_NAVIGATION_CHANGES, 'lekiwi_web_operator/robot.py': 'cb37445a1840a40e5b6c2f2c6af1c693dc1fb08279714d321b475ecb567ab56a'}
DIRECT_DISPLAY_CHANGES = {**PREVIEW_ENDPOINT_CHANGES, 'lekiwi_web_operator/robot.py': '464a8b68a6960ca9cece0a9572d5e00b0f825457fe3bb67020c0e093cfc062a4'}
PREWARM_NAVIGATION_CHANGES = {**DIRECT_DISPLAY_CHANGES, **{'lekiwi_web_operator/robot.py': '8b0fd7e037077146ea1ec72b660eecf7a83804800fef74aa96ea48c810333fb3', 'lekiwi_web_operator/ros_node.py': '46e8d612c6051cd544388b5b3721d7d882b278fcf0d47451e20d0012c026f0b3'}}
LIFECYCLE_CLIENT_GENERATION_CHANGES = {**PREWARM_NAVIGATION_CHANGES, **{'lekiwi_web_operator/ros_node.py': '5aa24710c908467b733ef355d2ba2f0314c15d82c0ca3a6449c69eea91339591'}}
MANIFEST = "xlerobot-hook-plan.json"

FIELD_TRANSPORT_CHANGES = {
    **LIFECYCLE_CLIENT_GENERATION_CHANGES,
    "lekiwi_web_operator/__main__.py": "992d16c036f904052b0c16d911d68f06bebbe3972a2577c507efd71dc16d9141",
    "lekiwi_web_operator/hub.py": "fc39d224a8cb78336fc80d5542c83459d6ce123db88d31c81e339e31d172ec55",
    "lekiwi_web_operator/system_info.py": "428ab783875d973fe4738bfa55508168a029191bdbaa4ae9f997f84969b82361",
}
FIELD_DELIVERY_CHANGES = {
    **FIELD_TRANSPORT_CHANGES,
    "lekiwi_web_operator/hub.py": "108f4c6f999ed11b0eff76cd8f2a70abc9dba011cad76e69430b286c49efddda",
    PROCESS_SOURCE: "c786e2c0209d80d5afcb9d7f0d6721c0121405c62194a423ac911f0c23ace502",
}


def source_digest(source, name):
    target = source / name
    if target.is_symlink() or not target.is_file() or not target.resolve().is_relative_to(source):
        raise ValueError("Unsupported native source layout")
    if target.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Unsupported native source size")
    return hashlib.sha256(target.read_bytes()).hexdigest()


def source_contract(source):
    actual = {name: source_digest(source, name) for name in EXPECTED.keys() | NAVIGATION_CHANGES.keys()}
    field = {**EXPECTED, **FIELD_TRANSPORT_CHANGES}
    if actual["lekiwi_web_operator/__main__.py"] == field["lekiwi_web_operator/__main__.py"]:
        for name in field.keys() - actual.keys():
            actual[name] = source_digest(source, name)
        for changes in (FIELD_DELIVERY_CHANGES, FIELD_TRANSPORT_CHANGES):
            if actual == {**EXPECTED, **changes}:
                return actual, sorted(changes)
        raise ValueError("Field control-center fingerprint differs")
    for changes in (LIFECYCLE_CLIENT_GENERATION_CHANGES, PREWARM_NAVIGATION_CHANGES, DIRECT_DISPLAY_CHANGES, PREVIEW_ENDPOINT_CHANGES, COOPERATIVE_NAVIGATION_CHANGES, STRAIGHT_PREVIEW_CHANGES, ROUTE_PREVIEW_CHANGES, ROUNDTRIP_CHANGES, SCAN_TIMING_CHANGES, GOAL_REPORTING_CHANGES, LIFECYCLE_CHANGES, NAVIGATION_CHANGES):
        navigation = {**EXPECTED, **changes}
        if all(actual[name] == digest for name, digest in navigation.items()):
            return navigation, sorted(changes)
    if actual[PROCESS_SOURCE] == ORIGINAL_PROCESS_HASH:
        previous = {**EXPECTED, **PREVIOUS_NAVIGATION_CHANGES}
        if all(actual[name] == digest for name, digest in previous.items()):
            return previous, sorted(PREVIOUS_NAVIGATION_CHANGES)
        if all(actual[name] == digest for name, digest in EXPECTED.items()):
            return EXPECTED, []
    raise ValueError("Native source fingerprint differs; review the integration first")


def verify_source(source):
    source = Path(source).resolve(strict=True)
    source_contract(source)
    return source


def verify_prepared(source):
    source = Path(source).resolve(strict=True)
    expected, changes = source_contract(source)
    path = source / MANIFEST
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
        raise ValueError("Prepare an explicit native source copy")
    plan = json.loads(path.read_text(encoding="utf-8"))
    if (
        plan.get("schema_version") != 1
        or plan.get("fingerprints") != expected
        or plan.get("modified_native_files") != changes
    ):
        raise ValueError("Invalid native hook plan")
    return source


def prepare_copy(source, output):
    source = Path(source).resolve(strict=True)
    expected, changes = source_contract(source)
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
    # The prepared copy keeps the selected, reviewed source variant intact.
    plan = {
        "schema_version": 1,
        "inspected_upstream_commit": UPSTREAM_COMMIT,
        "fingerprints": expected,
        "modified_native_files": changes,
        "integration": "python3 -m xlerobot_web_operator --native-source <this-copy>",
        "scope": "Pinned native engine files used by the control center",
    }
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
