import hashlib


def calculate_sha256(file_bytes: bytes) -> str:
    """
    Generate a SHA-256 fingerprint for a document.
    """

    checksum = hashlib.sha256(file_bytes).hexdigest()

    return checksum