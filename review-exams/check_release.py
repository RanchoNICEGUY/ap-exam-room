"""离线比较公开发行基线，只接受 Git 的树元数据，不展开任何题目。"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata

BASE = "1bc019df244c209922ac2cba035bcba926a1d257"
BASE_FILES = 313
BASE_CATALOG = "a684937e7ea9e63f4b43282a8faf2310de24e9a9b85c425b570c98d7fca355d6"
EXAMS = {
    "Source/Data/exams/demo_calc_bc.json": "0813bdda2c213e7cac83c1fd3ddf3a339582a525",
    "Source/Data/exams/demo_csa.json": "7f81bf4a495f7bd415bfa286e786f8ce2c305443",
    "Source/Data/exams/demo_stats.json": "b2b5b045248240f8c38b8a6e943a485b05fb5e38",
}
CATALOG = {"Source/Data/catalog.json": "835363a740bd4c04edec89dc2f3eedb2b669bb4f"}
REVIEW_FILES = (
    "review-exams/README.zh-CN.md",
    "review-exams/check_release.py",
    "review-exams/test_check_release.py",
)
LIMIT = 1024 * 1024
MAX_RECORDS = 4096
ROW = re.compile(rb"([0-7]{6}) (blob|commit) ([0-9a-f]{40})\t([^\t\r\n\x00]{1,2048})")


class InvalidListing(Exception):
    pass


def parse(raw):
    """保留字节级路径，拒绝重复、歧义、截断和错误参数产生的输出。"""
    if not raw or len(raw) > LIMIT or not raw.endswith(b"\0") or raw.count(b"\0") > MAX_RECORDS:
        raise InvalidListing
    names = set()
    result = {}
    for line in raw[:-1].split(b"\0"):
        match = ROW.fullmatch(line)
        if not match:
            raise InvalidListing
        mode, kind, oid, name = match.groups()
        path = name.decode("utf-8")
        key = unicodedata.normalize("NFC", path).casefold()
        if (key in names or oid == b"0" * 40 or "\\" in key or ":" in key
                or any(unicodedata.category(c) in {"Cc", "Cf"} for c in path)
                or any(part in ("", ".", "..", ".git") or part.endswith((" ", "."))
                       for part in key.split("/"))):
            raise InvalidListing
        names.add(key)
        result[path] = (mode, kind, oid.decode("ascii"), line + b"\0")
    return result


def trusted_id(relative):
    """只读可信检查工具自身的三个固定文件，不从受检清单拼接文件名。"""
    if relative not in REVIEW_FILES:
        raise InvalidListing
    source = Path(__file__).resolve().parent / Path(relative).name
    before = source.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_size > LIMIT or before.st_nlink != 1:
        raise InvalidListing
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(os.open(source, flags), "rb") as reader:
        after = os.fstat(reader.fileno())
        if not os.path.samestat(before, after) or not stat.S_ISREG(after.st_mode):
            raise InvalidListing
        content = reader.read(LIMIT + 1)
    if len(content) != before.st_size:
        raise InvalidListing
    # 复现 Git SHA-1 仓库的 Blob 标识，供互操作比对。
    header = b"blob " + str(len(content)).encode("ascii") + b"\0"
    return hashlib.sha1(header + content).hexdigest()


def evaluate(raw):
    rows = parse(raw)
    issues = set()
    original = []
    overlay = set()
    for path, (mode, kind, oid, line) in rows.items():
        if mode not in (b"100644", b"100755") or kind != b"blob":
            issues.add("禁止链接、子模块或非常规模式")
        if path.casefold().endswith(".pdf"):
            issues.add("含 PDF")
        if path in REVIEW_FILES:
            overlay.add(path)
            if mode != b"100644" or oid != trusted_id(path):
                issues.add("检查工具与可信副本不同")
            continue
        if path.casefold().startswith("review-exams/"):
            issues.add("额外的检查目录文件")
        if path.casefold().startswith("source/data/") and path not in EXAMS and path not in CATALOG:
            issues.add("数据区有未审文件")
        original.append(line)
    if overlay and overlay != set(REVIEW_FILES):
        issues.add("检查目录缺件")
    for group, title in ((EXAMS, "示例"), (CATALOG, "目录索引")):
        for name, expected in group.items():
            if name not in rows:
                issues.add(title + "缺失")
            elif rows[name][:3] != (b"100644", b"blob", expected):
                issues.add(title + "内容或权限偏离基线")
    fingerprint = hashlib.sha256(b"".join(sorted(original))).hexdigest()
    if len(original) != BASE_FILES or fingerprint != BASE_CATALOG:
        issues.add("原始文件集合、路径、模式或对象标识变化")
    return {
        "状态": "需要复核" if issues else "符合固定文件基线",
        "基线": BASE,
        "原始文件数": len(original),
        "工具文件数": len(overlay),
        "一致示例数": sum(name in rows and rows[name][:3] == (b"100644", b"blob", oid)
                          for name, oid in EXAMS.items()),
        "问题": sorted(issues),
    }


def main(argv, stream):
    if argv in (["-h"], ["--help"]):
        print("将 git ls-tree -r -z --full-tree 的结果经管道送给本脚本，参数为 --tree-stdin。")
        return 0
    if argv != ["--tree-stdin"]:
        print("需提供 --tree-stdin。用 --help 查看输入格式。", file=sys.stderr)
        return 2
    try:
        result = evaluate(stream.read(LIMIT + 1))
    except (InvalidListing, UnicodeError, OSError, ValueError):
        print("未完成检查。输入格式、大小、路径或可信工具文件异常。", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 1 if result["问题"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin.buffer))
