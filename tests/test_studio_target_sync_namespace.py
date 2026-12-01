"""On Linux a target's sync really starts inside its network namespace, not only on paper."""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from harness_core.studio import targets  # noqa: E402

# Exits 0 only when the loopback a fresh network namespace leaves down refuses the packet.
PROBE = ("import socket,sys; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)"
         "\ntry: s.sendto(b'x',('127.0.0.1',9))"
         "\nexcept OSError: sys.exit(0)"
         "\nsys.exit(42)")


class SyncNamespaceTests(unittest.TestCase):
    def test_an_unprivileged_user_starts_the_sync_isolated(self):
        """`unshare --net` alone is refused to every user but root, so the sync never ran."""
        if not sys.platform.startswith("linux"):
            return  # network namespaces are Linux only; macOS isolates with sandbox-exec
        unshare = shutil.which("unshare", path="/usr/sbin:/usr/bin:/sbin:/bin")
        allowed = unshare is not None and subprocess.run(
            [unshare, "--map-root-user", "--net", "true"], capture_output=True).returncode == 0
        if not allowed:
            # This host lets no unprivileged user hold a network namespace (no user namespaces,
            # or Ubuntu's AppArmor restriction on them), so the sync fails closed here instead;
            # test_studio_targets covers that refusal.
            return
        command = [sys.executable, "bin/harness", "sync"]
        prefix = targets._sync_command()[:-len(command)]
        probe = subprocess.run(prefix + [sys.executable, "-c", PROBE],
                               capture_output=True, text=True, check=False)
        self.assertEqual(probe.returncode, 0, probe.stderr)


if __name__ == "__main__":
    unittest.main()
