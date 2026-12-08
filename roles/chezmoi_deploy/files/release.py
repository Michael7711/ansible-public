"""Package and deploy the plain-file chezmoi source used by this role."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile

FILES = {
    "dot_zshrc": ".zshrc",
    "dot_zprofile": ".zprofile",
    "dot_config/dotfiles/zsh/path.zsh": ".config/dotfiles/zsh/path.zsh",
    "dot_config/git/dotfiles.gitconfig": ".config/git/dotfiles.gitconfig",
    "dot_config/tmux/tmux.conf": ".config/tmux/tmux.conf",
}
PARENTS = sorted({
    str(parent) for name in FILES.values() for parent in PurePosixPath(name).parents
    if parent != PurePosixPath(".")
})
SOURCE_PARENTS = {str(parent) for name in FILES for parent in PurePosixPath(name).parents}
MAX_FILE = 65536
MAX_BUNDLE = 512 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_file(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Expected a bounded regular file")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("File grew beyond its allowed size")
        return data, info


def pack(source, bundle):
    for path in source.rglob("*"):
        name = path.relative_to(source).as_posix()
        if path.is_symlink() or not (name in FILES or name in SOURCE_PARENTS and path.is_dir()):
            raise ValueError(f"Unexpected source entry: {name}")
    contents = {name: read_file(source / name, MAX_FILE)[0] for name in sorted(FILES)}
    with bundle.open("xb") as output, tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in contents.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o644
            archive.addfile(entry, io.BytesIO(data))
    print(digest(bundle.read_bytes()))


def stage(bundle, expected, source):
    contents, _ = read_file(bundle, MAX_BUNDLE)
    if digest(contents) != expected:
        raise ValueError("Bundle SHA-256 differs from the reviewed digest")
    with tarfile.open(fileobj=io.BytesIO(contents), mode="r:") as archive:
        entries = archive.getmembers()
        if (len(entries) != len(FILES) or {entry.name for entry in entries} != FILES.keys()
                or any(entry.type != tarfile.REGTYPE or not 0 <= entry.size <= MAX_FILE for entry in entries)):
            raise ValueError("Bundle must contain exactly the allowed plain source files")
        for entry in entries:
            path = source / entry.name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(archive.extractfile(entry).read())


@contextmanager
def deployment_lock(home):
    if os.geteuid() == 0 or not home.is_absolute() or home.resolve() != home:
        raise ValueError("Use an absolute, real destination owned by a non-root account")
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid():
            raise ValueError("The destination must be owned by the target account")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another deployment is using this destination") from None
        yield info
    finally:
        os.close(fd)


def destination_state(home, device):
    state = {}
    for name in (*PARENTS, *FILES.values()):
        path = home / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            state[name] = None
            continue
        is_parent = name in PARENTS
        valid_type = stat.S_ISDIR(info.st_mode) if is_parent else stat.S_ISREG(info.st_mode)
        if not valid_type or info.st_uid != os.geteuid() or info.st_dev != device:
            raise ValueError(f"Unexpected type, owner or filesystem at {name}")
        content = None
        if not is_parent:
            data, opened = read_file(path, MAX_FILE)
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                raise ValueError(f"Destination changed while inspecting {name}")
            content = digest(data)
        state[name] = [stat.S_IMODE(info.st_mode), info.st_ino, content]
    return state


def chezmoi(binary, scratch, source, home, action):
    args = [
        str(binary), "--config=/dev/null", "--config-format=toml", f"--source={source}",
        f"--destination={home}", f"--cache={scratch / 'cache'}",
        f"--persistent-state={scratch / 'state.boltdb'}", "--no-tty", "--color=false",
        action, "--include=files",
    ]
    if action == "apply":
        args.append("--force")
    args.extend(str(home / name) for name in FILES.values())
    result = subprocess.run(
        args, cwd=scratch, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=60, umask=0o022, env={"HOME": str(scratch), "PATH": os.defpath, "LC_ALL": "C"},
    )
    if result.returncode:
        raise ValueError(f"chezmoi {action} failed (exit {result.returncode})")
    return result.stdout


def planned_files(status):
    changes = {}
    for line in status.splitlines():
        name = line[3:]
        if line[:3] not in {" A ", " M "} or name not in FILES.values() or name in changes:
            raise ValueError("Chezmoi reported a change outside the allowed plain files")
        changes[name] = "add" if line[1] == "A" else "modify"
    return changes


def deploy(mode, bundle, expected, home, binary, approval):
    if not binary.is_absolute() or not os.access(binary, os.X_OK) or not binary.is_file():
        raise ValueError("Supply an absolute path to an installed chezmoi executable")
    with deployment_lock(home) as info, tempfile.TemporaryDirectory() as directory:
        scratch = Path(directory)
        source = scratch / "source"
        stage(bundle, expected, source)
        before = destination_state(home, info.st_dev)
        changes = planned_files(chezmoi(binary, scratch, source, home, "status"))
        scope = [socket.gethostname(), os.geteuid(), str(home), info.st_dev, info.st_ino]
        reviewed = digest(json.dumps([scope, expected, before, changes], sort_keys=True).encode())
        if mode == "preview" or not changes:
            return {"changed": False, "files": changes, "approval": reviewed if changes else None}
        if approval != reviewed or before != destination_state(home, info.st_dev):
            raise ValueError("Preview approval differs from the current release or destination. Preview again.")
        # Create missing parents without allowing chezmoi to manage existing directory modes.
        for name in PARENTS:
            (home / name).mkdir(mode=0o755, exist_ok=True)
        chezmoi(binary, scratch, source, home, "apply")
        if planned_files(chezmoi(binary, scratch, source, home, "status")):
            raise ValueError("Destination still differs from the release after apply")
        return {"changed": True, "files": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    build = commands.add_parser("pack")
    build.add_argument("source", type=Path)
    build.add_argument("bundle", type=Path)
    for mode in ("preview", "apply"):
        operation = commands.add_parser(mode)
        operation.add_argument("bundle", type=Path)
        operation.add_argument("sha256")
        operation.add_argument("home", type=Path)
        operation.add_argument("binary", type=Path)
    args = parser.parse_args()
    try:
        if args.mode == "pack":
            pack(args.source, args.bundle)
        else:
            approval = sys.stdin.readline(128).strip() if args.mode == "apply" else None
            result = deploy(args.mode, args.bundle, args.sha256, args.home, args.binary, approval)
            print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, tarfile.TarError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
