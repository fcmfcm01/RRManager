#!/usr/bin/env python

import os
import json
import sys
import subprocess
from pathlib import Path

path_root = Path(__file__).parents[1]
sys.path.append(str(path_root) + "/libs")
import libs.yaml as yaml

LOADER_SCRIPT = "/usr/bin/rr-loaderdisk.sh"
LOADER_LOCK = "/tmp/rr-loaderdisk.lock"
LOADER_MOUNTING = "/tmp/rr-loaderdisk.mounting"
LOADER_MARKER = "/usr/rr/.mountloader"
LOADER_USER_CONFIG = "/mnt/p1/user-config.yml"

# The loader-disk script fsck's and mount/unmounts three partitions on
# /dev/synoboot. On a healthy loader disk that costs ~100 ms, but on a disk
# that needs repair (or on a box whose IO is saturated) the very same script
# has been measured at 113 s and has been seen blocked in mount() for minutes.
# The DSM page gives every request 60 s (Ext.Ajax timeout) and reports the
# expiry as "Failed with status: -1", so this endpoint must never wait for it:
# kick the mount off in the background and report what is readable right now.
LOADER_LOCK_WAIT = 0
UMOUNT_TIMEOUT = 30


def run_loader_script(action, timeout=None, wait=True):
    """Run a loader-disk action through flock; never raise, never hang.

    Returns (ok, completed): ok is False for a non-zero exit or a timeout,
    completed is False when the action was skipped or killed by the timeout.
    """
    cmd = ["/usr/bin/flock", "-n", LOADER_LOCK, LOADER_SCRIPT, action]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        return proc.returncode == 0, True
    except subprocess.TimeoutExpired:
        return False, False
    except Exception:
        return False, False


def start_loader_mount():
    """Detach mountLoaderDisk so a slow fsck cannot hold the request open."""
    if loader_disk_ready():
        return False
    try:
        os.mkdir(LOADER_MOUNTING)
    except FileExistsError:
        return False
    except Exception:
        return False
    try:
        subprocess.Popen(
            [
                "/usr/bin/flock",
                "-n",
                LOADER_LOCK,
                LOADER_SCRIPT,
                "mountLoaderDisk",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
        return True
    except Exception:
        try:
            os.rmdir(LOADER_MOUNTING)
        except Exception:
            pass
        return False


def loader_disk_ready():
    if os.path.exists(LOADER_MARKER) or os.path.exists(LOADER_USER_CONFIG):
        # The background mount finished at some point: drop its guard.
        try:
            os.rmdir(LOADER_MOUNTING)
        except Exception:
            pass
        return True
    return False


# Function to read user configuration from a YAML file
def read_user_config():
    """Return the user config as a dict; an unreadable file is an empty dict.

    Never return an exception string: the UI treats this value as a mapping
    and a string takes the whole page down with an attribute error.
    """
    try:
        with open(LOADER_USER_CONFIG, "r") as file:
            data = yaml.safe_load(file)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def read_rrmanager_config(file_path):
    """Parse a KEY=VALUE config file.

    Always returns a dict: a missing/unreadable file or a malformed line must
    not abort the caller, since the UI calls these scripts synchronously and an
    exception here surfaces as HTTP 502 on the DSM page.
    """
    config = {}
    try:
        with open(file_path, "r") as file:
            for line in file:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                key, sep, value = line.partition("=")
                if not sep:
                    continue
                config[key.strip()] = value.strip().replace('"', "")
    except Exception:
        pass
    return config


def read_rrmanager_privilege(file_path):
    try:
        with open(file_path, "r") as file:
            return json.load(file)
    except IOError as e:
        # Handle I/O errors (e.g., file not found)
        return f"Error reading {file_path}: {e}"
    except json.JSONDecodeError as e:
        # Handle errors caused by incorrect JSON formatting
        return f"Error decoding JSON from {file_path}: {e}"
    except Exception as e:
        # Generic exception handler for any other unforeseen errors
        return "{}"


def read_rr_awaiting_update(file_name):
    if not file_name:
        # config.txt unreadable: nothing can be pending, do not build a path
        # from None and take the whole page down again.
        return "healthy"
    file_path = os.path.join("/tmp", file_name)
    try:
        with open(file_path, "r"):
            return "awaiting_reboot"
    except IOError:
        return "healthy"
    except Exception:
        return "healthy"


if __name__ == "__main__":
    user = (
        os.popen("/usr/syno/synoman/webman/modules/authenticate.cgi", "r")
        .read()
        .strip()
    )

    # Debug
    if not user:
        import getpass

        user = getpass.getuser()
        if user != "root":
            user = ""

    response = {}

    if user:
        response["status"] = "authenticated"
        response["user"] = user
        response["rr_version"] = read_rrmanager_config("/usr/rr/VERSION")
        # Do not wait: on a loader disk that needs repairing this alone has
        # taken 113 s. The next load picks the config up once the detached
        # mount has finished, and /usr/rr/.mountloader then short-circuits
        # every later call.
        if loader_disk_ready():
            response["loader_disk"] = "mounted"
        else:
            response["loader_disk"] = (
                "mounting" if start_loader_mount() else "unavailable"
            )
        response["user_config"] = read_user_config()
        response["rr_manager_config"] = read_rrmanager_config(
            "/var/packages/rr-manager/target/app/config.txt"
        )
        response["rr_manager_privilege"] = read_rrmanager_privilege(
            "/var/packages/rr-manager/conf/privilege"
        )
        response["rr_health"] = read_rr_awaiting_update(
            response["rr_manager_config"].get("RR_UPDATE_PROGRESS_FILE", "")
        )
    else:
        response["status"] = "not authenticated"

    print("Content-type: application/json\n")
    print(json.dumps(response, indent=4))
