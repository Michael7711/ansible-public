# Role reference and tests

## Package profiles

The play targets `linux`. The role accepts Debian 13 and Ubuntu 24.04 or 26.04. The target needs Python 3.9 or newer and usable APT indexes. SSH host key verification is enabled in the supplied Ansible configuration. Install requires privilege escalation. Add `--ask-become-pass` when sudo requires a password.

| Variable | Default | Values |
| --- | --- | --- |
| `apt_packages_profile` | `standard` | `minimal` for the shell and common CLI tools, `standard` for additional interactive tools, or `terminal` for fzf, ripgrep, fd-find and eza. |
| `apt_packages_optional_profiles` | Empty list | `developer` for bat and git-delta, or `diagnostics` for btop and htop. |
| `apt_packages_extra` | Empty list | Individual tools from those optional profiles. |
| `apt_packages_apply` | `false` | Set to `true` to install packages when the simulation proposes additions. |

Use a local inventory with a `linux` group and replace `sandbox` with its host alias. Refresh APT indexes separately before running the play.

```sh
ansible-playbook -i inventories/local/hosts.yml playbooks/packages.yml --limit sandbox
ansible-playbook -i inventories/local/hosts.yml playbooks/packages.yml --limit sandbox \
  -e apt_packages_apply=true
```

The preview reports `changed=0` and displays the proposed installs. A converge with packages to add reports `changed=1`, then `changed=0` on repeat. Ansible `--check` always runs only the simulation. Both playbooks default to one host at a time. A selection matching multiple hosts also requires `-e allow_multiple_hosts=true`.

## Deploy a chezmoi release

The play targets `workstations` and runs as the user's Linux account. Install a trusted chezmoi executable on the target first and set `chezmoi_deploy_binary` if it is outside `/usr/local/bin/chezmoi`. The role defaults to the account's home. Set `chezmoi_deploy_home` to an existing absolute directory owned by that account to try it safely. Test the workflow with chezmoi 2.74.0.

Pack the five allowlisted source files into a new archive on the controller. Archive ordering, timestamps, ownership and modes are fixed. Build a new archive and review its contents after any source edit.

```sh
work=$(mktemp -d)
bundle="$work/dotfiles.bundle"
sha=$(python3 roles/chezmoi_deploy/files/release.py pack examples/chezmoi "$bundle")
ansible-playbook -i inventories/local/hosts.yml playbooks/dotfiles.yml --limit sandbox \
  -e "chezmoi_deploy_bundle=$bundle chezmoi_deploy_sha256=$sha"
```

Review the proposed destination paths and intended file contents. The preview lists additions and modifications and emits an approval when work is pending. It uses temporary target files and leaves the destination untouched. Copy the approval from this preview before applying.

```sh
approval=PASTE_APPROVAL_FROM_PREVIEW
ansible-playbook -i inventories/local/hosts.yml playbooks/dotfiles.yml --limit sandbox \
  -e "chezmoi_deploy_bundle=$bundle chezmoi_deploy_sha256=$sha" \
  -e "chezmoi_deploy_mode=apply chezmoi_deploy_approval=$approval"
```

The approval identifies the specific destination and file state. Preview again after a local edit or bundle change. Repeating the same apply after convergence reports `changed=0`. Ansible `--check` validates the role inputs and skips staging. Use the role's default `preview` mode to compute the actual plan.

The supported source consists of the exact regular files in [the sample](../examples/chezmoi). Extend the source-to-destination map and review the tests if the scope changes. The installed executable and reviewed bundle are trusted inputs. The filesystem lock coordinates this role's runs. Keep local editors and other configuration managers idle during apply.

## Verify idempotency

Run the integration suite from the repository root as a non-root user on a supported APT platform with indexes available. It uses a temporary destination and only runs read-only APT simulations on the controller. Set `CHEZMOI_BIN` to an absolute path if chezmoi is outside `PATH`.

```sh
python -m unittest discover -s tests -v
```

The suite checks the fictional inventory guard, target selection, APT planning and the no-op for an installed package. It runs the real chezmoi preview and apply twice and checks drift refusal, bundle integrity, parent modes and unmanaged files.

Use a fresh disposable VM with Python, usable APT indexes and a working Ansible connection for the mutating APT test. At least one package in the `terminal` profile must be absent.

```sh
sh tests/apt-converge.sh inventories/local/hosts.yml sandbox
```

The script requires `changed=1` on the first run and `changed=0` on the second. It expects working non-interactive privilege escalation or a root connection to the disposable guest.
