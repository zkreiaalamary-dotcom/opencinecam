# SPDX-License-Identifier: Apache-2.0
"""Run from the Windows computer with an authorized USB device. No settings, root or deletion."""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
ADB = Path.home() / "AppData/Local/Android/Sdk/platform-tools/adb.exe"
ADB = str(ADB) if ADB.is_file() else shutil.which("adb")
LAB = "com.librestatic.opencinecam.puralab"
APP = "com.librestatic.opencinecam.pura"
ROOT = "files/research-lab"

def adb(*args, timeout=30, check=True):
    return subprocess.run([ADB, "-d", *args], check=check, timeout=timeout,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode("utf-8", "replace").strip()

def install(path, package):
    if not path.is_file():
        print("Not included:", path.name)
        return False
    digest = (BASE / (path.name + ".sha256")).read_text(encoding="ascii").strip().split()[0]
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest().lower() != digest.lower():
            raise ValueError("Package checksum does not match the local build")
    print("Installing", path.name, flush=True)
    result = adb("install", "-r", str(path), timeout=150)
    if "Success" not in result:
        raise RuntimeError(result)
    assert "package:" in adb("shell", "pm", "path", package)
    return True

def collect(folder, old, session=None):
    deadline = time.monotonic() + 420
    seen = set()
    while time.monotonic() < deadline:
        names = adb("shell", "run-as", LAB, "find", ROOT, "-type", "f", check=False).splitlines()
        pending = False
        for file in sorted(names):
            match = re.fullmatch(r"files/research-lab/([0-9]{12,15}-[a-f0-9-]{36})/(?:[0-9]+-[a-f0-9-]{36}/)?[A-Za-z0-9_-]+\.(?:json|mp4|jsonl)", file)
            if not match or file in old or file in seen:
                continue
            session = session or match[1]
            if match[1] != session:
                continue
            if file.endswith("clip.mp4") and file[:-8] + "result.json" not in names:
                continue
            if file.endswith(".jsonl") and f"{ROOT}/{session}/summary.json" not in names:
                continue
            dest = folder / file.removeprefix(ROOT + "/")
            dest.parent.mkdir(exist_ok=True, parents=True)
            if shutil.disk_usage(folder).free < 1500 * 1024**2:
                print("Low space. Files remain on phone.")
                return
            size = adb("shell", "run-as", LAB, "stat", "-c", "%s", file, check=False)
            if not size.isdigit() or int(size) > 750_000_000:
                pending = True
                continue
            if dest.is_file() and dest.stat().st_size == int(size):
                seen.add(file)
                continue
            tmp = dest.with_suffix(dest.suffix + ".partial")
            with tmp.open("wb") as dst:
                task = subprocess.run([ADB, "-d", "exec-out", "run-as", LAB, "cat", file],
                                      stdout=dst, timeout=240)
            if task.returncode == 0 and tmp.stat().st_size == int(size):
                tmp.replace(dest)
                seen.add(file)
                print("Received", dest.name, dest.stat().st_size, "bytes", flush=True)
            else:
                pending = True
        if not pending and session and f"{ROOT}/{session}/summary.json" in seen:
            print("Campaign ended. Keep the original phone files for review.")
            return
        time.sleep(4)
    print("Time limit reached. For an interrupted run, use Resume then Export in the app.")

def main():
    if not ADB:
        raise RuntimeError("Android SDK platform-tools not found")
    if adb("shell","getprop","ro.product.model") != "LMR-LX9":
        raise RuntimeError("Expected a single USB-connected LMR-LX9")
    folder = BASE / ("PuraSession-" + time.strftime("%Y%m%d-%H%M%S"))
    if "--resume" in sys.argv:
        previous = sorted(BASE.glob("PuraSession-*/*/run.json"))
        if not previous:
            raise RuntimeError("No previous session found")
        run = previous[-1]
        session = run.parent.name
        if not re.fullmatch(r"[0-9]{12,15}-[a-f0-9-]{36}", session):
            raise ValueError("Unexpected session name")
        print("Retrieving missing files from", session)
        collect(run.parent.parent, set(), session)
        return
    if "--app-only" in sys.argv or "--install" in sys.argv:
        if "--install" in sys.argv and not install(BASE / "PURA-CINEMA-Lab-R2.apk", LAB):
            raise RuntimeError("Missing Lab package")
        if not install(BASE / "PURA-CINEMA-R2.apk", APP):
            raise RuntimeError("Missing camera package")
        start = adb("shell", "am", "start", "-W", "-n", APP + "/com.librestatic.opencinecam.MainActivity")
        print(start)
        time.sleep(3)
        if "Status: ok" not in start or not adb("shell", "pidof", APP, check=False):
            raise RuntimeError("Activity start not confirmed")
        result = BASE / ("Pura-Installed-" + time.strftime("%Y%m%d-%H%M%S") + ".txt")
        apps = (LAB, APP) if "--install" in sys.argv else (APP,)
        result.write_text("LMR-LX9\n" + start + "\n" + "\n".join(
            name + " " + (BASE / (filename + ".sha256")).read_text().strip()
            for name, filename in ((LAB, "PURA-CINEMA-Lab-R2.apk"), (APP, "PURA-CINEMA-R2.apk"))
            if name in apps
        ), encoding="utf-8")
        return
    if not install(BASE / "PURA-CINEMA-Lab-R2.apk", LAB):
        return
    folder.mkdir()
    old = set(adb("shell", "run-as", LAB, "find", ROOT, "-type", "f", check=False).splitlines())
    print("Launching the lab. Only its CAMERA permission is requested.", flush=True)
    adb("shell", "pm", "grant", LAB, "android.permission.CAMERA")
    print(adb("shell", "am", "start", "-W", "-n", LAB + "/com.librestatic.opencinecam.MainActivity"))
    print("Tap the Direct HLG test on the phone. Keep it steady on a lit scene with some motion.")
    print("Leave this window open. Only this new Lab session is copied, locally, to", folder, flush=True)
    collect(folder, old)
    if (BASE / "PURA-CINEMA-R2.apk").is_file() and input("Install PURA CINEMA now? [y/N] ").strip().lower() == "y":
        if install(BASE / "PURA-CINEMA-R2.apk", APP):
            print(adb("shell", "am", "start", "-W", "-n", APP + "/com.librestatic.opencinecam.MainActivity"))

if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        print("ADB error", (exc.stderr or exc.stdout or b"").decode("utf-8", "replace"), file=sys.stderr)
        sys.exit(1)
