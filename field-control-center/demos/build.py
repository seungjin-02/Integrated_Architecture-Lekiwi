"""Generate standalone HTML demos from the release's web assets."""

import base64
from functools import partial
import json
from pathlib import Path
import posixpath
import re
import runpy


def data_uri(content_type, content):
    encoded = base64.b64encode(content).decode("ascii")
    return f"data:{content_type};base64,{encoded}"


def rewrite_import(match, *, route, assets):
    target = posixpath.normpath(posixpath.join(
        posixpath.dirname(route), match[2].split("?")[0]))
    if target not in assets:
        raise ValueError(f"Unknown mobile asset: {target}")
    return "from " + json.dumps("field-demo" + target)


def mobile_page(release):
    operator = release / "lekiwi_web_operator"
    assets = runpy.run_path(str(operator / "xlerobot_web_operator/web_assets.py"))["FILES"]
    web = operator / "web/mobile"
    modules = {}
    for route, filename in assets.items():
        if not filename.endswith(".js"):
            continue
        code = (web / filename).read_text(encoding="utf-8")
        if route == "/mobile.js":
            for live_url, demo_url in (
                ("'/api/maps/preview?name='+encodeURIComponent(name)", "window.demoMapImage"),
                ("a.href='/api/maps/export?name='+encodeURIComponent(name)", "a.href=window.demoExportMap(name)"),
            ):
                if code.count(live_url) != 1:
                    raise ValueError(f"Unexpected map URL in {filename}: {live_url}")
                code = code.replace(live_url, demo_url)
        code = re.sub(r"""\bfrom\s+(['"])(\.[^'"]+)\1""",
                      partial(rewrite_import, route=route, assets=assets), code)
        modules["field-demo" + route] = data_uri("text/javascript", code.encode("utf-8"))

    html = (web / assets["/"]).read_text(encoding="utf-8")
    css = (web / assets["/mobile.css"]).read_text(encoding="utf-8")
    simulation = Path(__file__).with_name("simulation.js").read_text(encoding="utf-8")
    policy = ("default-src 'none'; script-src 'unsafe-inline' data:; style-src 'unsafe-inline'; "
              "img-src data: blob:; connect-src 'none'; form-action 'none'; base-uri 'none'")
    html = html.replace("<head>", f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">', 1)
    html = html.replace("/mobile/icon.svg", data_uri("image/svg+xml", (web / assets["/icon.svg"]).read_bytes()))
    html = html.replace("<strong>XLeRobot 제어센터</strong>", "<strong>XLeRobot 제어센터</strong><small>오프라인 시뮬레이션</small>", 1)
    modules_json = json.dumps({"imports": modules})
    scripts = (f'<script>{simulation}</script><script type="importmap">{modules_json}</script>'
               '<script type="module">import "field-demo/mobile.js";</script>')
    for expression, inline in (
        (r'<link rel="stylesheet" href="/mobile/mobile\.css[^"]*">', f"<style>{css}</style>"),
        (r'<script type="module" src="/mobile/mobile\.js[^"]*"></script>', scripts),
    ):
        html, count = re.subn(expression, lambda _: inline, html)
        if count != 1:
            raise ValueError(f"Expected one entry point matching {expression}")
    return html


def build_demos(release, destination):
    mobile = mobile_page(release)
    (destination / "xlerobot-field-control-center-demo.html").write_text(mobile, encoding="utf-8", newline="\n")
    pc = runpy.run_path(str(release / "pc-operations/build_offline.py"))["build"]
    (destination / "xlerobot-operations-offline.html").write_bytes(pc())
