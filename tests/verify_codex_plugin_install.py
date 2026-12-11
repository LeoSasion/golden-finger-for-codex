"""Verify the official Codex plugin install path against a temporary profile."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib


MARKETPLACE = "golden-finger-acceptance"
PLUGIN = f"golden-finger@{MARKETPLACE}"


def verify(codex: Path, package: Path) -> dict:
    manifest = json.loads((package / "build-manifest.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="gf-marketplace-") as temporary:
        root = Path(temporary).resolve()
        market, home, local = (root / name for name in ("market", "codex-home", "local"))
        home.mkdir()
        local.mkdir()
        env = {**os.environ, "CODEX_HOME": str(home), "USERPROFILE": str(root), "LOCALAPPDATA": str(local)}
        env.pop("CODEX_APP_TOOLS_PIPE_PATH", None)

        def run(*args):
            result = subprocess.run(args, cwd=root, env=env, capture_output=True, encoding="utf-8",
                                    timeout=40, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:
                program = Path(args[0]).name
                raise RuntimeError(f"{program} exited {result.returncode}: {result.stderr or result.stdout}")
            return result.stdout

        installed = json.loads(run(package / "bin/GoldenFingerSetup.exe", "install", package, "--root", market))
        assert installed["build_id"] == manifest["build_id"], "Setup installed a different build"
        plugin = Path(installed["plugin_directory"]).resolve(strict=True).relative_to(market).as_posix()
        catalog = market / ".agents/plugins/marketplace.json"
        catalog.parent.mkdir(parents=True)
        catalog.write_text(json.dumps({"name": MARKETPLACE, "plugins": [{
            "name": "golden-finger", "source": {"source": "local", "path": f"./{plugin}"},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}, "category": "Productivity",
        }]}), encoding="utf-8")

        registered = json.loads(run(codex, "plugin", "marketplace", "add", market, "--json"))
        assert registered["marketplaceName"] == MARKETPLACE
        active = json.loads(run(codex, "plugin", "add", PLUGIN, "--json"))
        cache = Path(active["installedPath"]).resolve(strict=True)
        assert active["pluginId"] == PLUGIN and active["version"] == manifest["version"]
        assert cache.is_relative_to(home / "plugins/cache"), "Codex installed outside the test plugin cache"
        with (home / "config.toml").open("rb") as stream:
            assert tomllib.load(stream)["plugins"][PLUGIN]["enabled"] is True

        mcp = json.loads((cache / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["golden_finger"]
        executable = (cache / mcp["command"]).resolve(strict=True)
        assert executable.is_relative_to(cache), "Cached plugin resolved a connector outside its own package"
        probe_path = root / "mcp-self-test.json"
        run(executable, "--self-test-output", probe_path)
        probe = json.loads(probe_path.read_text(encoding="utf-8"))
        assert probe["ok"] is True and probe["runtime_mode"] == "self-contained-exe"
        assert probe["mcp_version"] == manifest["version"] and probe["mcp_build_id"] == manifest["build_id"]
        assert probe["protocol"] == manifest["protocol"]

    return {"passed": True, "version": manifest["version"], "build_id": manifest["build_id"],
            "protocol": manifest["protocol"], "cached_connector_verified": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.codex.resolve(strict=True), args.package.resolve(strict=True))))
