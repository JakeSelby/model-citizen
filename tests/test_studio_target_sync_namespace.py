"""A target's sync really starts without network access, not only on paper: a Linux network
namespace, or the macOS sandbox profile."""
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
        command = [sys.executable, "bin/harness", "sync"]
        if sys.platform == "darwin":
            # macOS isolates with sandbox-exec; the same probe must be refused under its profile.
            prefix = targets._sync_command()[:-len(command)]
            self.assertEqual(Path(prefix[0]).name, "sandbox-exec", prefix)
        elif sys.platform.startswith("linux"):
            try:
                prefix = targets._sync_command()[:-len(command)]
            except targets.TargetError:
                return  # no unshare: the sync fails closed; test_studio_targets covers that
            # The gate runs the production prefix itself, so it admits exactly the hosts where
            # the sync's own namespace mode can start.
            if subprocess.run(prefix + ["true"], capture_output=True).returncode != 0:
                # This host lets no unprivileged user hold a network namespace (no user
                # namespaces, or Ubuntu's AppArmor restriction on them), so the sync fails
                # closed here instead; test_studio_targets covers that refusal.
                return
        else:
            return  # the sync isolates only on macOS and Linux
        probe = subprocess.run(prefix + [sys.executable, "-c", PROBE],
                               capture_output=True, text=True, check=False)
        self.assertEqual(probe.returncode, 0, probe.stderr)


if __name__ == "__main__":
    unittest.main()
