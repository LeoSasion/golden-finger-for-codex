"""Run the Windows source, release, and optional Codex integration checks."""

import argparse
from importlib.util import find_spec
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Check an already built Windows package as well")
    parser.add_argument("--gui", action="store_true", help="Open, reopen, and close a temporary Golden Finger window")
    parser.add_argument("--codex", nargs="?", const="codex", metavar="EXE",
                        help="Run the isolated Codex checks, using Codex from PATH by default")
    options = parser.parse_args()
    if os.name != "nt":
        parser.error("Windows is required")
    if options.gui and options.package is None:
        parser.error("--gui requires --package")

    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("GOLDEN_FINGER_RELEASE_PACKAGE", None)
    if options.package is not None:
        package = options.package.resolve()
        if not (package / "build-manifest.json").is_file():
            parser.error(f"Missing build-manifest.json in {package}")
        env["GOLDEN_FINGER_RELEASE_PACKAGE"] = str(package)
        runtime = package / "bin" / "golden-finger.runtime"
        for variable, directory, marker in (("TCL_LIBRARY", "_tcl_data", "init.tcl"),
                                            ("TK_LIBRARY", "_tk_data", "tk.tcl")):
            if (runtime / directory / marker).is_file():
                env.setdefault(variable, str(runtime / directory))

    checks = [("Static checks", ["scripts/static_validate.py"]),
              ("Unit tests", ["-m", "unittest", "discover", "-s", "tests"])]
    if options.package is not None:
        (ROOT / "build").mkdir(exist_ok=True)
        checks += [
            ("Windows package", ["scripts/verify_windows_release.py", str(package)]),
            ("Packaged MCP roundtrip", ["tests/verify_mcp_release.py", "--package", str(package)]),
        ]
        if options.gui:
            checks.append(("Isolated GUI startup, reopen, and close", ["tests/verify_gui_startup.py", "--package", str(package),
                                                                      "--restart", "--output", "build/gui-startup-result.json"]))

    if options.codex:
        codex = shutil.which(options.codex)
        if codex is None:
            parser.error(f"Codex executable not found: {options.codex}")
        if options.package is not None:
            checks.append(("Codex marketplace install", ["tests/verify_codex_plugin_install.py", "--codex", codex,
                                                         "--package", str(package)]))
        cases = ["project-scope", "relay", "native", "async", "permission"]
        if find_spec("websockets"):
            cases.append("shared-native")
        else:
            print("Skipped App Server shared-native: optional websockets dependency unavailable", flush=True)
        checks.extend((f"App Server {case}", ["tests/verify_codex_question_routing.py", "--codex", codex,
                                             "--case", case]) for case in cases)

    failed = []
    for description, arguments in checks:
        print(f"\n{description}", flush=True)
        result = subprocess.run([sys.executable, *arguments], cwd=ROOT, env=env)
        if result.returncode:
            failed.append(description)
    print(f"\n{len(checks) - len(failed)}/{len(checks)} check groups passed", flush=True)
    if failed:
        print("Failed groups: " + ", ".join(failed), file=sys.stderr)
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
