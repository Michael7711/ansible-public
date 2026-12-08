"""Exercise the normal playbook entry points with local, disposable data."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "roles/chezmoi_deploy/files/release.py"
FIXTURE = ROOT / "examples/chezmoi"


class Integration(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.env = os.environ | {
            "ANSIBLE_CONFIG": str(ROOT / "ansible.cfg"),
            "ANSIBLE_LOCAL_TEMP": str(self.root / "ansible"),
            "ANSIBLE_REMOTE_TEMP": str(self.root / "remote"),
            "ANSIBLE_NOCOLOR": "1",
        }
        self.inventory = self.root / "inventory.yml"
        self.inventory.write_text(json.dumps({
            "all": {"children": {
                "linux": {"children": {"workstations": {"hosts": {
                    "sandbox": {"ansible_connection": "local", "ansible_python_interpreter": "/usr/bin/python3"}
                }}}}
            }},
        }))

    def run_play(self, play, variables=None, *, extra=(), inventory=None, limit="sandbox", error=None):
        args = ["ansible-playbook", "-i", str(inventory or self.inventory), f"playbooks/{play}.yml"]
        if limit:
            args += ["--limit", limit]
        if variables:
            args += ["--extra-vars", json.dumps(variables)]
        result = subprocess.run(
            args + list(extra), cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=180,
        )
        output = result.stdout + result.stderr
        if error:
            self.assertNotEqual(result.returncode, 0, output)
            self.assertIn(error, output)
        else:
            self.assertEqual(result.returncode, 0, output)
        return output

    def test_fictional_inventory_stops_before_connection(self):
        for play in ("packages", "dotfiles"):
            with self.subTest(play=play):
                output = self.run_play(
                    play, inventory=ROOT / "inventories/example/hosts.yml", limit="workstation.example.com",
                    error="Supply your own inventory",
                )
                self.assertNotIn("UNREACHABLE!", output)

    def test_no_implicit_host_selection(self):
        self.run_play("packages", limit=None, error="Supply your own inventory")

    def test_multiple_hosts_require_opt_in(self):
        inventory = json.loads(self.inventory.read_text())
        hosts = inventory["all"]["children"]["linux"]["children"]["workstations"]["hosts"]
        hosts["second"] = hosts["sandbox"]
        self.inventory.write_text(json.dumps(inventory))
        self.run_play("packages", limit="sandbox,second", error="allow_multiple_hosts=true")

    def test_package_noop_on_an_installed_package(self):
        # python3 is a prerequisite of the target and is already installed.
        variables = {"apt_packages_profile": "test", "apt_packages_profiles": {"test": ["python3"]}}
        plan = self.run_play("packages", variables, extra=("--check",))
        self.assertIn("0 upgraded, 0 newly installed, 0 to remove", plan)
        self.assertRegex(plan, r"sandbox\s+:.*changed=0")
        for _ in range(2):
            result = self.run_play("packages", variables | {"apt_packages_apply": True})
            self.assertRegex(result, r"sandbox\s+:.*changed=0")
            self.assertIn("skipping: [sandbox]", result)

    def test_default_package_selection_preview(self):
        output = self.run_play("packages", {"apt_packages_profile": "standard"})
        self.assertRegex(output, r"sandbox\s+:.*changed=0")

    def test_optional_package_allowlist(self):
        self.run_play("packages", {"apt_packages_extra": ["made-up-package"]}, error="apt_packages_extra | difference")

    def release(self):
        self.home = self.root / "home"
        self.home.mkdir(mode=0o700)
        binary = os.environ.get("CHEZMOI_BIN") or shutil.which("chezmoi")
        self.assertIsNotNone(binary, "Install chezmoi or set CHEZMOI_BIN")
        self.bundle = self.root / "release.bundle"
        digest = subprocess.check_output(
            [sys.executable, str(HELPER), "pack", str(FIXTURE), str(self.bundle)], text=True,
        ).strip()
        return {
            "chezmoi_deploy_home": str(self.home), "chezmoi_deploy_binary": binary,
            "chezmoi_deploy_bundle": str(self.bundle), "chezmoi_deploy_sha256": digest,
        }

    def preview(self, variables):
        output = self.run_play("dotfiles", variables)
        self.assertRegex(output, r"sandbox\s+:.*changed=0")
        match = re.search(r'"approval": "([0-9a-f]{64})"', output)
        self.assertIsNotNone(match, output)
        return variables | {"chezmoi_deploy_mode": "apply", "chezmoi_deploy_approval": match[1]}

    def test_dotfiles_converge_and_preserve_unmanaged_paths(self):
        variables = self.release()
        config = self.home / ".config"
        config.mkdir(mode=0o700)
        sentinel = config / "unmanaged"
        sentinel.write_text("keep me\n")
        before = set(self.home.rglob("*"))
        checked = self.run_play("dotfiles", variables, extra=("--check",))
        self.assertRegex(checked, r"sandbox\s+:.*changed=0")
        apply = self.preview(variables)
        self.assertEqual(before, set(self.home.rglob("*")))
        first = self.run_play("dotfiles", apply)
        self.assertRegex(first, r"sandbox\s+:.*changed=1")
        second = self.run_play("dotfiles", apply)
        self.assertRegex(second, r"sandbox\s+:.*changed=0")
        self.assertEqual((self.home / ".zshrc").read_bytes(), (FIXTURE / "dot_zshrc").read_bytes())
        self.assertEqual((config / "tmux/tmux.conf").read_bytes(), (FIXTURE / "dot_config/tmux/tmux.conf").read_bytes())
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o700)
        self.assertEqual(sentinel.read_text(), "keep me\n")

    def test_preview_approval_rejects_drift(self):
        apply = self.preview(self.release())
        target = self.home / ".zshrc"
        target.write_text("local edit\n")
        self.run_play("dotfiles", apply, error="Preview approval differs")
        self.assertEqual(target.read_text(), "local edit\n")
        self.assertFalse((self.home / ".zprofile").exists())

    def test_bundle_digest_and_destination_symlink_are_refused(self):
        variables = self.release()
        self.run_play("dotfiles", variables | {"chezmoi_deploy_sha256": "0" * 64}, error="Bundle SHA-256 differs")
        outside = self.root / "outside"
        outside.mkdir()
        (self.home / ".config").symlink_to(outside, target_is_directory=True)
        self.run_play("dotfiles", variables, error="Unexpected type, owner or filesystem at .config")
        self.assertEqual(list(outside.iterdir()), [])

    def test_release_is_reproducible_and_rejects_extra_members(self):
        variables = self.release()
        second = self.root / "second.bundle"
        subprocess.run([sys.executable, str(HELPER), "pack", str(FIXTURE), str(second)], check=True, capture_output=True)
        self.assertEqual(self.bundle.read_bytes(), second.read_bytes())
        with tarfile.open(self.bundle, mode="a") as archive:
            archive.addfile(tarfile.TarInfo("source-extra"))
        modified = variables | {"chezmoi_deploy_sha256": hashlib.sha256(self.bundle.read_bytes()).hexdigest()}
        self.run_play("dotfiles", modified, error="Bundle must contain exactly")
        self.assertEqual(list(self.home.iterdir()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
