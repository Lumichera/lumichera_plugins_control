from __future__ import annotations

ITEM_ID_MAX_LEN = 128
# 仅允许字母/数字/_/-/.，且禁止 "."、".." 及包含 ".."
ITEM_ID_PATTERN = r"(?!\.\.?$)(?!.*\.\.)[A-Za-z0-9_.\-]{1,128}"
ITEM_ID_HINT = "最长 128 位，仅允许 A-Z a-z 0-9 _ - .，禁止 . / .. 及包含 .."


def is_valid_item_id(value: str) -> bool:
    """与 expand-manifest-spec.md 一致的标识校验。"""
    if not value or len(value) > ITEM_ID_MAX_LEN:
        return False
    if value in {".", ".."} or ".." in value:
        return False
    for char in value:
        if "a" <= char <= "z" or "A" <= char <= "Z" or "0" <= char <= "9":
            continue
        if char in {"_", "-", "."}:
            continue
        return False
    return True
