#!/usr/bin/env python3
"""Encrypted, integrity-protected production backup files using OpenSSL AES-256-CBC.

The passphrase file stays outside the repository and backup destination. Keys are
derived with PBKDF2-HMAC-SHA256; ciphertext integrity is verified with HMAC-SHA256
before decryption, and the decrypted plaintext digest is verified afterwards.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

FORMAT = "imkerverein-backup-v1"
CIPHER = "aes-256-cbc"
KDF = "pbkdf2-hmac-sha256"
ITERATIONS = 200_000
SALT_BYTES = 16
IV_BYTES = 16
KEY_BYTES = 32
CHUNK = 1024 * 1024


def fail(message: str) -> None:
    raise SystemExit(f"backup crypto error: {message}")


def _read_passphrase(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        fail("passphrase file must be a regular non-symlink file")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        fail("passphrase file must not be accessible by group or others")
    size = path.stat().st_size
    if size < 16 or size > 4096:
        fail("passphrase file size is outside the accepted range")
    passphrase = path.read_bytes().rstrip(b"\r\n")
    if len(passphrase) < 16:
        fail("passphrase must contain at least 16 bytes")
    return passphrase


def _derive_keys(passphrase: bytes, salt: bytes, iterations: int) -> tuple[bytes, bytes]:
    material = hashlib.pbkdf2_hmac("sha256", passphrase, salt, iterations, dklen=KEY_BYTES * 2)
    return material[:KEY_BYTES], material[KEY_BYTES:]


def _digests(path: Path, mac_key: bytes) -> tuple[str, str]:
    plain = hashlib.sha256()
    mac = hmac.new(mac_key, digestmod=hashlib.sha256)
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            plain.update(chunk)
            mac.update(chunk)
    return mac.hexdigest(), plain.hexdigest()


def _openssl_encrypt(input_path: Path, output_path: Path, enc_key: bytes, iv: bytes) -> None:
    result = subprocess.run(
        [
            "openssl", "enc", "-aes-256-cbc", "-nosalt",
            "-K", enc_key.hex(), "-iv", iv.hex(),
            "-in", str(input_path), "-out", str(output_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        fail("OpenSSL encryption failed")


def _openssl_decrypt(input_path: Path, output_path: Path, enc_key: bytes, iv: bytes) -> None:
    result = subprocess.run(
        [
            "openssl", "enc", "-d", "-aes-256-cbc", "-nosalt",
            "-K", enc_key.hex(), "-iv", iv.hex(),
            "-in", str(input_path), "-out", str(output_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        fail("OpenSSL decryption failed")


def _decrypt_digest(input_path: Path, enc_key: bytes, iv: bytes) -> str:
    process = subprocess.Popen(
        [
            "openssl", "enc", "-d", "-aes-256-cbc", "-nosalt",
            "-K", enc_key.hex(), "-iv", iv.hex(), "-in", str(input_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdout is not None
    digest = hashlib.sha256()
    try:
        while chunk := process.stdout.read(CHUNK):
            digest.update(chunk)
        _, stderr = process.communicate()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    if process.returncode != 0:
        fail("OpenSSL decryption failed during verification")
    return digest.hexdigest()


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
        temp_name = handle.name
    os.replace(temp_name, path)


def _load_manifest(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        fail("manifest must be a regular non-symlink file")
    try:
        raw = path.read_bytes()
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        fail(f"invalid manifest: {exc}")
    if not isinstance(data, dict):
        fail("invalid manifest")
    expected_keys = {
        "format", "cipher", "kdf", "iterations", "salt", "iv",
        "hmac_sha256", "ciphertext_sha256", "plaintext_sha256",
    }
    if set(data) != expected_keys:
        fail("manifest fields do not match the expected format")
    if data["format"] != FORMAT or data["cipher"] != CIPHER or data["kdf"] != KDF:
        fail("unsupported backup format")
    if type(data["iterations"]) is not int or not 100_000 <= data["iterations"] <= 10_000_000:
        fail("invalid key derivation iterations")
    for field, size in (("salt", SALT_BYTES), ("iv", IV_BYTES)):
        value = data[field]
        if not isinstance(value, str) or len(value) != size * 2:
            fail(f"invalid {field}")
        try:
            bytes.fromhex(value)
        except ValueError:
            fail(f"invalid {field} encoding")
    for field in ("hmac_sha256", "ciphertext_sha256", "plaintext_sha256"):
        value = data[field]
        if not isinstance(value, str) or len(value) != 64:
            fail(f"invalid {field}")
        try:
            bytes.fromhex(value)
        except ValueError:
            fail(f"invalid {field} encoding")
    return raw


def _validate_input(path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        fail("input must be a regular non-symlink file")


def encrypt(passphrase_file: Path, input_path: Path, output_path: Path, manifest_path: Path) -> None:
    _validate_input(input_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    passphrase = _read_passphrase(passphrase_file)
    salt = secrets.token_bytes(SALT_BYTES)
    iv = secrets.token_bytes(IV_BYTES)
    enc_key, mac_key = _derive_keys(passphrase, salt, ITERATIONS)
    temp_cipher = None
    try:
        with tempfile.NamedTemporaryFile(dir=output_path.parent, delete=False) as handle:
            temp_cipher = Path(handle.name)
        _openssl_encrypt(input_path, temp_cipher, enc_key, iv)
        hmac_hex, cipher_sha = _digests(temp_cipher, mac_key)
        plain_sha = hashlib.sha256()
        with input_path.open("rb") as stream:
            while chunk := stream.read(CHUNK):
                plain_sha.update(chunk)
        manifest = {
            "format": FORMAT,
            "cipher": CIPHER,
            "kdf": KDF,
            "iterations": ITERATIONS,
            "salt": salt.hex(),
            "iv": iv.hex(),
            "hmac_sha256": hmac_hex,
            "ciphertext_sha256": cipher_sha,
            "plaintext_sha256": plain_sha.hexdigest(),
        }
        _atomic_write_json(manifest_path, manifest)
        os.replace(temp_cipher, output_path)
    finally:
        if temp_cipher is not None and temp_cipher.exists():
            temp_cipher.unlink()


def _open_cipher(manifest_path: Path, passphrase_file: Path):
    _load_manifest(manifest_path)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    passphrase = _read_passphrase(passphrase_file)
    salt = bytes.fromhex(data["salt"])
    iv = bytes.fromhex(data["iv"])
    enc_key, mac_key = _derive_keys(passphrase, salt, data["iterations"])
    return data, enc_key, mac_key, iv


def verify(passphrase_file: Path, input_path: Path, manifest_path: Path) -> None:
    _validate_input(input_path)
    data, enc_key, mac_key, iv = _open_cipher(manifest_path, passphrase_file)
    hmac_hex, cipher_sha = _digests(input_path, mac_key)
    if not hmac.compare_digest(hmac_hex, data["hmac_sha256"]):
        fail("ciphertext authentication failed")
    if not hmac.compare_digest(cipher_sha, data["ciphertext_sha256"]):
        fail("ciphertext checksum mismatch")
    plain_sha = _decrypt_digest(input_path, enc_key, iv)
    if not hmac.compare_digest(plain_sha, data["plaintext_sha256"]):
        fail("plaintext checksum mismatch")


def decrypt(passphrase_file: Path, input_path: Path, manifest_path: Path, output_path: Path) -> None:
    _validate_input(input_path)
    data, enc_key, mac_key, iv = _open_cipher(manifest_path, passphrase_file)
    hmac_hex, cipher_sha = _digests(input_path, mac_key)
    if not hmac.compare_digest(hmac_hex, data["hmac_sha256"]):
        fail("ciphertext authentication failed")
    if not hmac.compare_digest(cipher_sha, data["ciphertext_sha256"]):
        fail("ciphertext checksum mismatch")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_output = None
    try:
        with tempfile.NamedTemporaryFile(dir=output_path.parent, delete=False) as handle:
            temp_output = Path(handle.name)
        _openssl_decrypt(input_path, temp_output, enc_key, iv)
        plain_sha = hashlib.sha256()
        with temp_output.open("rb") as stream:
            while chunk := stream.read(CHUNK):
                plain_sha.update(chunk)
        if not hmac.compare_digest(plain_sha.hexdigest(), data["plaintext_sha256"]):
            fail("plaintext checksum mismatch")
        os.replace(temp_output, output_path)
    finally:
        if temp_output is not None and temp_output.exists():
            temp_output.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("encrypt", "decrypt", "verify"):
        command = sub.add_parser(name)
        command.add_argument("--passphrase-file", type=Path, required=True)
        command.add_argument("--input", type=Path, required=True)
        command.add_argument("--manifest", type=Path, required=True)
        if name != "verify":
            command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.action == "encrypt":
        encrypt(args.passphrase_file, args.input, args.output, args.manifest)
    elif args.action == "decrypt":
        decrypt(args.passphrase_file, args.input, args.manifest, args.output)
    else:
        verify(args.passphrase_file, args.input, args.manifest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
