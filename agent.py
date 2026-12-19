"""Windows deployment interface. Emit one JSON result, never configuration values."""
import argparse
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PY = ROOT / ".venv/Scripts/python.exe"
ENV = ROOT / ".env"
MODULE = ROOT / "node_modules/@neteasecloudmusicapienhanced/api/module/scrobble_v1.js"
CABLE = "https://vb-audio.com/Cable/"


def run(args, timeout=30):
    return subprocess.run(args, cwd=ROOT, timeout=timeout, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)


def initialize():
    if not ENV.exists():
        with ENV.open("xb") as out:
            out.write((ROOT / ".env.example").read_bytes())


def install(ffmpeg, node):
    if ffmpeg and not shutil.which("ffmpeg"):
        if not shutil.which("winget"):
            return "winget_missing"
        if run(["winget", "install", "--exact", "--id", "Gyan.FFmpeg", "--source",
                "winget", "--silent", "--disable-interactivity"], 600).returncode:
            return "winget_failed"
    if not PY.exists():
        if PY.parents[1].exists():
            return "incomplete_venv"
        if run([sys.executable, "-m", "venv", ".venv"], 180).returncode:
            return "venv_failed"
    if run([PY, "-m", "pip", "install", "--disable-pip-version-check",
            "-r", "requirements.txt"], 900).returncode:
        return "pip_failed"
    if node:
        npm = shutil.which("npm.cmd")
        if not npm or run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
                          600).returncode or not MODULE.exists():
            return "npm_failed"
    initialize()
    return None


def config_errors(cfg):
    missing = [k for k in ("TS_QUERY_USERNAME", "TS_QUERY_PASSWORD", "TS_WEBQUERY_APIKEY",
                           "TS_AUDIO_CLIENT_NICKNAME", "TS_SERVER_HOST", "TS_WEBQUERY_HOST")
               if not (cfg.get(k) or "").strip()]
    for key in ("TS_QUERY_PORT", "TS_WEBQUERY_PORT"):
        value = cfg.get(key, "")
        if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 65535:
            missing.append(key)
    cid = cfg.get("TS_CHANNEL_ID", "").strip()
    if cid and (not cid.isascii() or not cid.isdecimal() or len(cid) > 10 or not int(cid)):
        missing.append("TS_CHANNEL_ID")
    if not cid and not cfg.get("TS_CHANNEL", "").strip():
        missing.append("TS_CHANNEL")
    for key, low, high in (("AUDIO_VOLUME", 0, 100), ("AUDIO_CHANNELS", 1, 2),
                           ("AUDIO_BLOCK_FRAMES", 240, 48000), ("MAX_TRACK_SECONDS", 1, 86400)):
        if key in cfg:
            try:
                if not low <= int(cfg[key]) <= high:
                    missing.append(key)
            except ValueError:
                missing.append(key)
    return missing


def query(cfg, endpoint):
    conn = http.client.HTTPConnection(cfg["TS_WEBQUERY_HOST"], int(cfg["TS_WEBQUERY_PORT"]), timeout=5)
    try:
        conn.request("GET", "/1/" + endpoint, headers={"X-API-Key": cfg["TS_WEBQUERY_APIKEY"]})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError()
        payload = json.loads(response.read(2_000_000))
        if payload["status"]["code"] != 0 or not isinstance(payload["body"], list):
            raise ValueError()
        return payload["body"]
    finally:
        conn.close()


def online(cfg):
    checks = {}
    try:
        with socket.create_connection((cfg["TS_SERVER_HOST"], int(cfg["TS_QUERY_PORT"])), 5) as sock:
            checks["ssh_banner"] = sock.recv(255).startswith(b"SSH-")
    except OSError:
        checks["ssh_banner"] = False
    try:
        channels = query(cfg, "channellist")
        clients = query(cfg, "clientlist")
        checks["webquery"] = True
        cid = cfg.get("TS_CHANNEL_ID", "").strip()
        targets = [str(c["cid"]) for c in channels if
                   (str(c["cid"]) == cid if cid else c["channel_name"] == cfg["TS_CHANNEL"])]
        checks["unique_channel"] = len(targets) == 1
        matches = [c for c in clients if c.get("client_nickname", "").casefold()
                   == cfg["TS_AUDIO_CLIENT_NICKNAME"].casefold()]
        checks["audio_client_in_channel"] = (len(matches) == 1 and len(targets) == 1
                                              and str(matches[0].get("cid")) == targets[0])
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        checks["webquery"] = False
    return checks


def audio(sd, output, channels):
    devices = sd.query_devices()
    checks = {"cable_input": False, "cable_output": False}
    if output is not None and 0 <= output < len(devices):
        device = devices[output]
        name = device["name"].lower()
        if "cable" in name and "input" in name and device["max_output_channels"] >= channels:
            sd.check_output_settings(device=output, samplerate=48000, channels=channels, dtype="int16")
            checks["cable_input"] = True
    for device in devices:
        name = device["name"].lower()
        if device["max_input_channels"] and "cable" in name and "output" in name:
            checks["cable_output"] = True
    return checks


def check(live):
    checks = {"windows": os.name == "nt", "python": sys.version_info >= (3, 10),
              "venv": PY.is_file(), "env": ENV.is_file(), "ffmpeg": False}
    info = {"node_helper": bool(shutil.which("node") and MODULE.is_file())}
    if shutil.which("ffmpeg"):
        result = run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                      "anullsrc=r=48000:cl=stereo", "-t", "0.05", "-f", "s16le", "pipe:1"])
        checks["ffmpeg"] = result.returncode == 0 and len(result.stdout) == 9600
    if checks["venv"] and checks["windows"]:
        try:
            from dotenv import load_dotenv
            import aiohttp, asyncssh, yt_dlp, numpy, pyncm, sounddevice
            checks["dependencies"] = run([PY, "-m", "pip", "check"]).returncode == 0
        except (ImportError, OSError):
            checks["dependencies"] = False
        if checks["dependencies"]:
            if checks["env"]:
                load_dotenv(ENV, encoding="utf-8-sig")
            info["invalid_keys"] = config_errors(os.environ)
            checks["config"] = not info["invalid_keys"]
            sys.path.insert(0, str(ROOT / "bot"))
            try:
                from audio import player
                checks.update(audio(sounddevice, player._find_output_device(), player.OUT_CHANNELS))
            except Exception:
                checks["audio_probe"] = False
            if live and checks["config"] and checks["env"]:
                checks.update(online(os.environ))
    fixes = {
        "windows": "use_windows", "python": "install_python_3.12", "venv": "install",
        "dependencies": "install", "ffmpeg": "install --ffmpeg", "env": "init",
        "config": "configure_private_env", "cable_input": CABLE, "cable_output": CABLE,
        "audio_probe": "check_audio_settings", "webquery": "check_http_query",
        "ssh_banner": "check_ssh_query", "unique_channel": "set_TS_CHANNEL_ID",
        "audio_client_in_channel": "join_voice_client_to_target_channel",
    }
    return {"ok": all(checks.values()), "checks": checks, "info": info,
            "next": list(dict.fromkeys(fixes[k] for k, value in checks.items() if not value))}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("check", "init", "install", "verify"))
    parser.add_argument("--ffmpeg", action="store_true")
    parser.add_argument("--node", action="store_true")
    args = parser.parse_args()
    if args.action != "install" and (args.ffmpeg or args.node):
        raise ValueError()
    if args.action == "init":
        initialize()
        return {"ok": True, "next": ["check"]}
    if args.action == "install":
        if os.name != "nt" or sys.version_info < (3, 10):
            return {"ok": False, "error": "windows_python_required"}
        error = install(args.ffmpeg, args.node)
        return {"ok": not error, "error": error, "next": ["check"]}
    if PY.is_file() and Path(sys.prefix).resolve() != PY.parents[1].resolve():
        child = run([PY, "-B", "-X", "utf8", ROOT / "agent.py", args.action], 90)
        if child.returncode not in (0, 2):
            raise RuntimeError()
        return json.loads(child.stdout)
    return check(args.action == "verify")


if __name__ == "__main__":
    try:
        result = main()
    except Exception as exc:
        result = {"ok": False, "error": type(exc).__name__}
    print(json.dumps({"schema": 1, **result}, ensure_ascii=True))
    sys.exit(0 if result["ok"] else 2)
