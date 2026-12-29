"""受限 SemVer 2.0.0 解析、发布版本约束、闭区间运算与平台标识校验。

与主程序 ``lumichera_service/src/core/app/compat.go`` 及官方 Registry 发布规范对齐：
- 通用 ``parse_semver`` 支持可选小写 ``v`` 前缀与 ``+build`` 元数据（用于宿主区间兼容解析）；
- 官方发布 ``parse_release_version`` 严格禁止 ``v`` 前缀与 ``+build`` 元数据；
- 官方 Git Tag ``parse_release_tag`` 要求 ``v<MAJOR.MINOR.PATCH[-prerelease]>``；
- 版本区间为闭区间 ``[min, max]``，空串表示无界。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache, total_ordering


@total_ordering
@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    prerelease: tuple[tuple[str, bool], ...] = ()
    build: str = field(default="", hash=False)

    @property
    def is_prerelease(self) -> bool:
        return bool(self.prerelease)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return compare_semver(self, other) == 0

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return compare_semver(self, other) < 0


def _parse_semver_int(segment: str) -> int:
    if not segment:
        raise ValueError("版本号数字段不能为空")
    if len(segment) > 1 and segment[0] == "0":
        raise ValueError(f"版本号数字段禁止前导零: {segment!r}")
    if not all("0" <= ch <= "9" for ch in segment):
        raise ValueError(f"版本号数字段包含非数字字符: {segment!r}")
    return int(segment)


def _valid_dot_identifiers(raw: str, *, disallow_numeric_leading_zero: bool) -> list[tuple[str, bool]]:
    if not raw:
        raise ValueError("标识段不能为空")
    parts = raw.split(".")
    out: list[tuple[str, bool]] = []
    for part in parts:
        if not part:
            raise ValueError(f"包含空标识段: {raw!r}")
        all_digits = True
        for ch in part:
            is_digit = "0" <= ch <= "9"
            is_alpha = ("a" <= ch <= "z") or ("A" <= ch <= "Z")
            if not (is_digit or is_alpha or ch == "-"):
                raise ValueError(f"标识段包含非法字符: {part!r}")
            if not is_digit:
                all_digits = False
        if disallow_numeric_leading_zero and all_digits and len(part) > 1 and part[0] == "0":
            raise ValueError(f"预发布数字标识禁止前导零: {part!r}")
        out.append((part, all_digits))
    return out


def parse_semver(raw: str) -> SemVer:
    """解析受限 SemVer 2.0.0 版本串，非法时抛出 ValueError。"""
    if not isinstance(raw, str):
        raise ValueError("版本号必须是字符串")
    s = raw.strip()
    if not s:
        raise ValueError("版本号不能为空")
    if s.startswith("v"):
        s = s[1:]
        if not s:
            raise ValueError(f"无效的 SemVer 版本: {raw!r}")

    build = ""
    if "+" in s:
        s, build = s.split("+", 1)
        try:
            _valid_dot_identifiers(build, disallow_numeric_leading_zero=False)
        except ValueError as exc:
            raise ValueError(f"无效的 build 元数据 {raw!r}: {exc}") from exc

    prerelease: tuple[tuple[str, bool], ...] = ()
    if "-" in s:
        s, pre_str = s.split("-", 1)
        try:
            prerelease = tuple(_valid_dot_identifiers(pre_str, disallow_numeric_leading_zero=True))
        except ValueError as exc:
            raise ValueError(f"无效的预发布标识 {raw!r}: {exc}") from exc

    parts = s.split(".")
    if len(parts) != 3:
        raise ValueError(f"无效的 SemVer 版本 {raw!r}，格式须为 MAJOR.MINOR.PATCH")
    try:
        major = _parse_semver_int(parts[0])
        minor = _parse_semver_int(parts[1])
        patch = _parse_semver_int(parts[2])
    except ValueError as exc:
        raise ValueError(f"无效的 SemVer 版本 {raw!r}: {exc}") from exc

    return SemVer(major=major, minor=minor, patch=patch, prerelease=prerelease, build=build)


def parse_release_version(raw: str) -> SemVer:
    """校验官方 Registry 发布版本号：不带 v 前缀、不带 +build 元数据的严格 SemVer 2.0.0。"""
    if not isinstance(raw, str):
        raise ValueError("发布版本号必须是字符串")
    s = raw.strip()
    if not s:
        raise ValueError("发布版本号不能为空")
    if s != raw:
        raise ValueError(f"发布版本号不能包含首尾空白: {raw!r}")
    if s.startswith(("v", "V")):
        raise ValueError(f"发布版本号不得带有 'v' 前缀: {raw!r}")
    if "+" in s:
        raise ValueError(f"官方 Registry 发布版本号禁止包含 '+build' 元数据: {raw!r}")
    return parse_semver(s)


def parse_release_tag(raw_tag: str) -> tuple[str, SemVer]:
    """校验官方 Git Tag：固定为 ``v<MAJOR.MINOR.PATCH[-prerelease]>``，返回 ``(无 v 版本号, SemVer)``。"""
    if not isinstance(raw_tag, str):
        raise ValueError("Git tag 必须是字符串")
    tag = raw_tag.strip()
    if not tag or tag != raw_tag:
        raise ValueError(f"Git tag 不能为空或包含首尾空白: {raw_tag!r}")
    if not tag.startswith("v"):
        raise ValueError(f"Git tag 必须以小写 'v' 开头（如 v1.2.0）: {raw_tag!r}")
    version = tag[1:]
    sv = parse_release_version(version)
    return version, sv


@lru_cache(maxsize=8192)
def try_parse_semver(raw: str) -> SemVer | None:
    try:
        return parse_semver(raw)
    except ValueError:
        return None


def compare_semver(a: SemVer, b: SemVer) -> int:
    """按 SemVer 2.0.0 §11 比较两个版本：a < b 返回 -1，a == b 返回 0，a > b 返回 1。"""
    for lhs, rhs in ((a.major, b.major), (a.minor, b.minor), (a.patch, b.patch)):
        if lhs < rhs:
            return -1
        if lhs > rhs:
            return 1

    a_pre = bool(a.prerelease)
    b_pre = bool(b.prerelease)
    if not a_pre and not b_pre:
        return 0
    if a_pre and not b_pre:
        return -1
    if not a_pre and b_pre:
        return 1

    for (x_raw, x_num), (y_raw, y_num) in zip(a.prerelease, b.prerelease):
        if x_raw == y_raw:
            continue
        if x_num and y_num:
            if len(x_raw) != len(y_raw):
                return -1 if len(x_raw) < len(y_raw) else 1
            return -1 if x_raw < y_raw else 1
        if x_num and not y_num:
            return -1
        if not x_num and y_num:
            return 1
        return -1 if x_raw < y_raw else 1

    if len(a.prerelease) < len(b.prerelease):
        return -1
    if len(a.prerelease) > len(b.prerelease):
        return 1
    return 0


def validate_version_range(min_ver: str | None, max_ver: str | None) -> tuple[str, str]:
    """校验闭区间 [min_ver, max_ver] 格式合法且 min <= max，返回去空白后的元组。"""
    min_str = (min_ver or "").strip()
    max_str = (max_ver or "").strip()
    min_sv = parse_semver(min_str) if min_str else None
    max_sv = parse_semver(max_str) if max_str else None
    if min_sv is not None and max_sv is not None and compare_semver(min_sv, max_sv) > 0:
        raise ValueError(f"最低版本 {min_str!r} 不能大于最高版本 {max_str!r}")
    return min_str, max_str


def ranges_overlap(
    min1: str | None,
    max1: str | None,
    min2: str | None,
    max2: str | None,
) -> bool:
    """判断两个 SemVer 闭区间是否存在交集（含端点相接）。空界表示无界。"""
    lo1_s, hi1_s = validate_version_range(min1, max1)
    lo2_s, hi2_s = validate_version_range(min2, max2)
    lo1 = parse_semver(lo1_s) if lo1_s else None
    hi1 = parse_semver(hi1_s) if hi1_s else None
    lo2 = parse_semver(lo2_s) if lo2_s else None
    hi2 = parse_semver(hi2_s) if hi2_s else None

    if hi1 is not None and lo2 is not None and compare_semver(hi1, lo2) < 0:
        return False
    if hi2 is not None and lo1 is not None and compare_semver(hi2, lo1) < 0:
        return False
    return True


def intersect_ranges(
    min1: str | None,
    max1: str | None,
    min2: str | None,
    max2: str | None,
) -> tuple[str, str] | None:
    """计算两个闭区间的交集；无交集返回 None。"""
    lo1_s, hi1_s = validate_version_range(min1, max1)
    lo2_s, hi2_s = validate_version_range(min2, max2)
    lo1 = parse_semver(lo1_s) if lo1_s else None
    hi1 = parse_semver(hi1_s) if hi1_s else None
    lo2 = parse_semver(lo2_s) if lo2_s else None
    hi2 = parse_semver(hi2_s) if hi2_s else None

    if lo1 is None:
        eff_lo_s, eff_lo = lo2_s, lo2
    elif lo2 is None:
        eff_lo_s, eff_lo = lo1_s, lo1
    elif compare_semver(lo1, lo2) >= 0:
        eff_lo_s, eff_lo = lo1_s, lo1
    else:
        eff_lo_s, eff_lo = lo2_s, lo2

    if hi1 is None:
        eff_hi_s, eff_hi = hi2_s, hi2
    elif hi2 is None:
        eff_hi_s, eff_hi = hi1_s, hi1
    elif compare_semver(hi1, hi2) <= 0:
        eff_hi_s, eff_hi = hi1_s, hi1
    else:
        eff_hi_s, eff_hi = hi2_s, hi2

    if eff_lo is not None and eff_hi is not None and compare_semver(eff_lo, eff_hi) > 0:
        return None
    return eff_lo_s, eff_hi_s


def range_is_subset(
    inner_min: str | None,
    inner_max: str | None,
    outer_min: str | None,
    outer_max: str | None,
) -> bool:
    """判断闭区间 [inner_min, inner_max] 是否完全包含于 [outer_min, outer_max] 内。"""
    in_lo_s, in_hi_s = validate_version_range(inner_min, inner_max)
    out_lo_s, out_hi_s = validate_version_range(outer_min, outer_max)

    if out_lo_s:
        if not in_lo_s:
            return False
        if compare_semver(parse_semver(in_lo_s), parse_semver(out_lo_s)) < 0:
            return False
    if out_hi_s:
        if not in_hi_s:
            return False
        if compare_semver(parse_semver(in_hi_s), parse_semver(out_hi_s)) > 0:
            return False
    return True


def is_valid_platform_token(value: str) -> bool:
    """平台/架构标识：1–32 字符，仅允许小写字母、数字、'_'、'-'。"""
    if not value or len(value) > 32:
        return False
    for ch in value:
        if ("a" <= ch <= "z") or ("0" <= ch <= "9") or ch in {"_", "-"}:
            continue
        return False
    return True


def normalize_platform_token(raw: str | None, *, allow_empty_as_any: bool = False) -> str:
    """规范化单个平台/架构标识；未允许空串时拒绝空白。"""
    s = (raw or "").strip().lower()
    if not s:
        if allow_empty_as_any:
            return "any"
        raise ValueError("平台或架构标识不能为空（通用制品请显式填写 any）")
    if not is_valid_platform_token(s):
        raise ValueError(f"非法平台/架构标识 {raw!r}（仅允许 1–32 位 [a-z0-9_-]）")
    return s


_ZERO_SEMVER = SemVer(0, 0, 0)


def version_sort_key(version_str: str) -> tuple[int, SemVer]:
    """版本排序键：合法 SemVer 优先于非 SemVer，按 SemVer 升序比较。"""
    sv = try_parse_semver(version_str)
    if sv is not None:
        return (1, sv)
    return (0, _ZERO_SEMVER)


_RANGE_OPERATORS = (">=", "<=", "==", ">", "<", "=")
_HOST_INT_MAX = 2**63 - 1  # 宿主用 Go strconv.Atoi 解析版本号数字段


def parse_version_range_expr(raw: str) -> tuple[tuple[str, SemVer], ...]:
    """解析撤销规则中的 SemVer 版本范围表达式（如 '>=1.0.0,<1.0.3' 或 '1.2.0'）。

    支持以逗号分隔的 AND 比较子句；运算符允许 '>=', '<=', '>', '<', '==', '=' 或省略（精确匹配）。
    版本操作数遵循严格发布 SemVer（无 v 前缀、无 +build）。与宿主一致：
    表达式不得含任何空白，版本号数字段不得超出 64 位有符号整数。
    """
    if not isinstance(raw, str):
        raise ValueError("version_range 必须是字符串")
    if not raw:
        raise ValueError("version_range 不能为空")
    if any(ch.isspace() for ch in raw):
        raise ValueError(f"version_range 不得含空白: {raw!r}")

    clauses: list[tuple[str, SemVer]] = []
    for clause in raw.split(","):
        if not clause:
            raise ValueError(f"version_range 包含空子句: {raw!r}")
        op = "="
        ver_str = clause
        for candidate in _RANGE_OPERATORS:
            if clause.startswith(candidate):
                op = "=" if candidate == "==" else candidate
                ver_str = clause[len(candidate) :]
                break
        if not ver_str:
            raise ValueError(f"version_range 子句缺少版本号: {clause!r}")
        sv = parse_release_version(ver_str)
        if max(sv.major, sv.minor, sv.patch) > _HOST_INT_MAX:
            raise ValueError(f"version_range 版本号数值超出宿主可解析范围: {clause!r}")
        clauses.append((op, sv))
    return tuple(clauses)


def version_matches_range_expr(version_str: str, range_expr: str) -> bool:
    """判断发布版本是否命中撤销规则的 version_range 表达式。"""
    target = parse_release_version(version_str)
    clauses = parse_version_range_expr(range_expr)
    for op, bound in clauses:
        cmp_val = compare_semver(target, bound)
        if op == "=" and cmp_val != 0:
            return False
        if op == ">" and not (cmp_val > 0):
            return False
        if op == ">=" and not (cmp_val >= 0):
            return False
        if op == "<" and not (cmp_val < 0):
            return False
        if op == "<=" and not (cmp_val <= 0):
            return False
    return True
