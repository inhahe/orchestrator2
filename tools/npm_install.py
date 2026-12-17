"""Install the JS suites' dependencies where the project's node_modules is.

The project's ``node_modules`` is a directory junction to
``%LOCALAPPDATA%\\orchestrator2-node_modules\\node_modules``, on the fast
drive (design.md section 10).  ``npm install`` run in the project does not
install through a junction: it removes it ("Removing non-directory") and
makes a real folder in its place, back on the slow drive.  This runs npm
where the junction points instead -- with the project's package.json and
package-lock.json copied there, and the lock brought back if npm changed it
-- and makes the junction if it is missing, or if npm replaced it with a
folder (which is deleted: it is regenerable).

    python tools/npm_install.py [npm install arguments...]

``ORCH2_NODE_MODULES_HOME`` names another directory to keep it in.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def home() -> Path:
    """The directory whose node_modules the project's junction points to."""
    given = os.environ.get("ORCH2_NODE_MODULES_HOME")
    if given:
        return Path(given)
    return Path(os.environ["LOCALAPPDATA"]) / "orchestrator2-node_modules"


def main(argv: list[str]) -> int:
    where = home()
    where.mkdir(parents=True, exist_ok=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copy2(ROOT / name, where / name)
    npm = shutil.which("npm") or "npm"
    code = subprocess.call([npm, "install", "--no-audit", "--no-fund", *argv], cwd=where)
    if code:
        return code
    # What npm changed (a package added: both) is the project's.
    for name in ("package.json", "package-lock.json"):
        data = (where / name).read_bytes()
        if data != (ROOT / name).read_bytes():
            (ROOT / name).write_bytes(data)
            print(f"{name} changed: copied back to the project")
    link, target = ROOT / "node_modules", where / "node_modules"
    if os.path.isjunction(link):
        if os.path.normcase(os.readlink(link)).endswith(os.path.normcase(str(target))):
            return 0
        print(f"{link} points elsewhere ({os.readlink(link)}): pointing it here")
        os.rmdir(link)                  # the junction alone, not what it points to
    elif link.is_dir():
        print(f"{link} is a folder, not the junction: deleting it")
        shutil.rmtree(link)
    elif link.exists():
        print(f"{link} is in the way of the junction")
        return 1
    import _winapi
    _winapi.CreateJunction(str(target), str(link))
    print(f"{link} -> {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
