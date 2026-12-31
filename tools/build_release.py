#!/usr/bin/env python3
"""Build a standalone HA install archive from a pinned, verified upstream archive."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import zipfile

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = "custom_components/voip_stack/"
VERSION = "1.0.6"
UPSTREAM_VERSION = "2026.12.2"


def blob_sha(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def verified(path, data, entry):
    if len(data) != entry["size"] or blob_sha(data) != entry["sha"]:
        raise ValueError(f"Upstream content mismatch: {path}")
    return data


def safe_relative(path):
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or "\\" in path:
        raise ValueError(f"Unsafe path: {path}")
    return pure


def from_directory(directory, entries):
    base = directory.resolve()
    component = base / COMPONENT
    if not component.is_dir():
        candidates = [p for p in base.iterdir() if p.is_dir() and (p / COMPONENT).is_dir()]
        if len(candidates) != 1:
            raise ValueError("Select the extracted upstream repository root.")
        base = candidates[0].resolve()
    for entry in entries:
        path = entry["path"]
        candidate = base / safe_relative(path)
        if candidate.is_symlink() or not candidate.resolve().is_relative_to(base):
            raise ValueError(f"Unsafe source file: {path}")
        yield path, verified(path, candidate.read_bytes(), entry)


def from_zip(archive, entries):
    with zipfile.ZipFile(archive) as source:
        paths = {i.filename: i for i in source.infolist()}
        if len(paths) != len(source.infolist()):
            raise ValueError("Duplicate archive member names")
        root_candidates = [n[:-len(COMPONENT + "manifest.json")] for n in paths
                           if n.endswith(COMPONENT + "manifest.json")]
        if len(root_candidates) != 1:
            raise ValueError("Expected one upstream integration manifest.")
        prefix = root_candidates[0]
        if prefix:
            safe_relative(prefix)
        for entry in entries:
            path = entry["path"]
            safe_relative(path)
            info = paths.get(prefix + path)
            if info is None or info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"Missing/unsafe source file: {path}")
            if info.file_size != entry["size"]:
                raise ValueError(f"Unexpected size for {path}")
            yield path, verified(path, source.read(info), entry)


def write_archive(output, content):
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=9) as target:
            for path, data in sorted(content.items()):
                safe_relative(path)
                info = zipfile.ZipInfo(path, date_time=(2026, 12, 31, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                target.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        with zipfile.ZipFile(temporary) as target:
            if target.testzip() is not None:
                raise ValueError("Output archive CRC verification failed")
        temporary.replace(output)
    finally:
        if temporary.exists():
            temporary.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--upstream-zip", type=Path)
    source.add_argument("--upstream-dir", type=Path)
    parser.add_argument("--output", type=Path,
                        default=ROOT / "dist" / f"lokio-ha-sip-{VERSION}-install.zip")
    args = parser.parse_args()
    base = json.loads((ROOT / "upstream-manifest.json").read_text())
    entries = base["files"]
    if base["tag"] != "v" + UPSTREAM_VERSION:
        parser.error("Unexpected upstream manifest version")
    if len({item["path"] for item in entries}) != len(entries) or any(
        not item["path"].startswith(COMPONENT) for item in entries):
        parser.error("Invalid upstream manifest")
    try:
        content = dict(from_zip(args.upstream_zip, entries) if args.upstream_zip
                       else from_directory(args.upstream_dir, entries))
        manifest = json.loads(content[COMPONENT + "manifest.json"])
        if manifest.get("version") != UPSTREAM_VERSION:
            raise ValueError("Unexpected upstream component version")
        local_manifest_bytes = (ROOT / COMPONENT / "manifest.json").read_bytes()
        local_manifest = json.loads(local_manifest_bytes)
        metadata_keys = {"name", "version", "documentation", "issue_tracker", "codeowners"}
        if {k: v for k, v in manifest.items() if k not in metadata_keys} != {
            k: v for k, v in local_manifest.items() if k not in metadata_keys
        }:
            raise ValueError("Local manifest changes non-metadata integration settings")
        if local_manifest.get("version") != VERSION or local_manifest.get("domain") != "voip_stack":
            raise ValueError("Unexpected local release metadata")
        content[COMPONENT + "manifest.json"] = local_manifest_bytes
        for name in ("icon.png", "icon@2x.png"):
            brand_path = COMPONENT + "brand/" + name
            content[brand_path] = (ROOT / brand_path).read_bytes()
        overlay = ROOT / "package" / COMPONENT
        modifications = [p for p in overlay.rglob("*")
                         if p.is_file() and p.suffix in {".js", ".py", ".json"}
                         and "__pycache__" not in p.parts]
        if len(modifications) != 27:
            raise ValueError(f"Expected 27 overlay files, got {len(modifications)}")
        for path in modifications:
            name = COMPONENT + path.relative_to(overlay).as_posix()
            content[name] = path.read_bytes()
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md",
                     "README.upstream.md", "TECHNICAL_SPEC.md", "CHANGELOG.md", "hacs.json"):
            content[name] = (ROOT / name).read_bytes()
        for path in (ROOT / "licenses").glob("*"):
            if path.is_file():
                content["licenses/" + path.name] = path.read_bytes()
        for path in (ROOT / "examples").glob("*.yaml"):
            content["examples/" + path.name] = path.read_bytes()
        write_archive(args.output, content)
        print(f"Built {args.output} ({len(entries)} upstream files, {len(modifications)} overlays)")
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Build failed: {exc}\n")


if __name__ == "__main__":
    main()
