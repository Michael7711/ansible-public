# Ansible for Linux

I use Ansible to provision command-line tools separately from user configuration. This repository shows the two workflows as reusable roles for Debian and Ubuntu workstations and utility hosts. It includes a fictional inventory and a small chezmoi release covering Zsh, Git and tmux.

| Workflow | Entry point | What it does |
| --- | --- | --- |
| CLI packages | [packages.yml](playbooks/packages.yml) | Resolves a package profile, previews the APT transaction and installs packages when explicitly enabled. |
| User configuration | [dotfiles.yml](playbooks/dotfiles.yml) | Verifies a reviewed bundle and applies it as an unprivileged user after a matching preview. |

## Read or try it

From the repository root, install Ansible Core in a Python 3.12 or newer virtual environment and inspect the fictional inventory.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
ansible-playbook -i inventories/example/hosts.yml playbooks/packages.yml --list-hosts
ansible-playbook -i inventories/example/hosts.yml playbooks/dotfiles.yml --list-hosts
```

The package playbook lists two fictional Linux hosts. The dotfiles playbook lists the workstation. The playbooks refuse to connect using the example inventory. For a real run, define your own inventory and select a disposable host with `--limit`.

[Role reference and test commands](docs/operations.md) covers package profiles, deployment approval, and the expected first-run and repeat-run results.

## Design and limitations

APT planning uses the target's current indexes and refuses transactions proposing upgrades or removals. APT solves the transaction again at install time. Run the package play during a window where other package managers will leave the indexes and installed state stable.

The dotfiles workflow packages plain files with stable archive metadata and verifies their SHA-256 digest before invoking chezmoi. An approval is tied to the package, destination and pre-apply file state. The workflow serialises overlapping runs for the same destination and preserves existing parent directory modes. A failed apply can leave a partial result. Inspect the files and preview again before retrying.

## Licence and attribution

The [example dotfiles licence](examples/LICENSE) applies to the Zsh, Git and tmux examples from Michael Cheung's curated dotfiles. The automation and documentation are available under the [MIT licence](LICENSE).
