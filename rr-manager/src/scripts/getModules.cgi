#!/usr/bin/env python

import os
import json
import sys
import glob
import shutil
import tarfile
import kmodule
import subprocess
import time
from pathlib import Path

path_root = Path(__file__).parents[1]
sys.path.append(str(path_root) + "/libs")
import libs.yaml as yaml


LOADER_SCRIPT = "/usr/bin/rr-loaderdisk.sh"
LOADER_LOCK = "/tmp/rr-loaderdisk.lock"
LOADER_MOUNTING = "/tmp/rr-loaderdisk.mounting"
LOADER_MARKER = "/usr/rr/.mountloader"
LOADER_USER_CONFIG = "/mnt/p1/user-config.yml"
LOADER_WAIT = 8

# fsck + mount of the three /dev/synoboot partitions takes ~100 ms on a healthy
# loader disk but has been measured at 113 s on one that needs repair, and the
# DSM page aborts the request at 60 s ("Failed with status: -1"). Never block on
# it: start the mount detached, wait only briefly, and read what is on disk.
def call_mount_loader_script(action, timeout=None, check=False):
    """Run a loader-disk action through flock; never raise, never hang."""
    try:
        proc = subprocess.run(
            ["/usr/bin/flock", "-n", LOADER_LOCK, LOADER_SCRIPT, action],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


def loader_disk_ready():
    if os.path.exists(LOADER_MARKER) or os.path.exists(LOADER_USER_CONFIG):
        try:
            os.rmdir(LOADER_MOUNTING)
        except Exception:
            pass
        return True
    return False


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
            ["/usr/bin/flock", "-n", LOADER_LOCK, LOADER_SCRIPT, "mountLoaderDisk"],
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


def ensure_loader_disk(wait_seconds=LOADER_WAIT):
    if loader_disk_ready():
        return True
    start_loader_mount()
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        time.sleep(0.25)
        if loader_disk_ready():
            return True
    return False


# Function to read user configuration from a YAML file
def read_user_config():
    """Return the user config as a dict; an unreadable file is an empty dict."""
    try:
        with open(LOADER_USER_CONFIG, "r") as file:
            data = yaml.safe_load(file)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


# Function to read manifests in subdirectories
def read_modules(modules_path, user_config, category):
    installed = user_config.get("addons", [])
    addons = []

    MS = glob.glob(os.path.join(modules_path, "*.tgz"))
    MS.sort()
    modules = {}
    TMP_PATH = "/tmp/modules"
    if os.path.exists(TMP_PATH):
        shutil.rmtree(TMP_PATH)
    for M in MS:
        M_name = os.path.splitext(os.path.basename(M))[0]
        M_modules = {}
        os.makedirs(TMP_PATH)
        with tarfile.open(M, "r") as tar:
            tar.extractall(TMP_PATH)
        KS = glob.glob(os.path.join(TMP_PATH, "*.ko"))
        KS.sort()
        for K in KS:
            K_name = os.path.splitext(os.path.basename(K))[0]
            K_info = kmodule.modinfo(K, basedir=os.path.dirname(K), kernel=None)[0]
            K_description = K_info.get("description", "")
            K_depends = K_info.get("depends", "")
            M_modules[K_name] = {"description": K_description, "depends": K_depends}
        modules[M_name] = M_modules
        if os.path.exists(TMP_PATH):
            shutil.rmtree(TMP_PATH)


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
        try:
            ensure_loader_disk()

            # Read user configuration
            user_config = read_user_config()
            if isinstance(user_config, dict):
                # Read manifests
                modules = read_modules(
                    os.path.join("/", "mnt", "p3", "modules"), user_config
                )

                # Construct the response
                response = {
                    "success": True,
                    "result": modules,
                    "userConfig": user_config,
                    "total": len(modules),
                }
            else:
                response = {"success": False, "error": "Error reading user-config.yml"}

        except Exception as e:
            response = {"success": False, "error": f"An exception occurred: {str(e)}"}
    else:
        response = {"status": "not authenticated"}

    print("Content-type: application/json\n")
    print(json.dumps(response, indent=4))
