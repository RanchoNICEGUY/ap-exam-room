"""使用独立合成条目测试检查器，无需 Git 工作区或任何真实题库。"""
import contextlib
import hashlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_release as gate


def record(name, oid="b" * 40, mode="100644", kind="blob"):
    return (mode + " " + kind + " " + oid + "\t" + name + "\0").encode("utf-8")


class ReleaseCheck(unittest.TestCase):
    def setUp(self):
        # 只构造目录元数据，文件对象无正文。
        self.examples = [record(p, oid) for p, oid in gate.EXAMS.items()]
        self.index = [record(p, oid) for p, oid in gate.CATALOG.items()]
        self.extra = [record("Source/interface.swift"), record("Source/bin/start.sh", mode="100755")]
        self.rows = self.examples + self.index + self.extra
        self.base = b"".join(self.rows)
        self.fake_digest = hashlib.sha256(b"".join(sorted(self.rows))).hexdigest()
        patched = patch.multiple(gate, BASE_FILES=len(self.rows), BASE_CATALOG=self.fake_digest)
        patched.start()
        self.addCleanup(patched.stop)

    def invoke(self, raw, code, text="", argv=None):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = gate.main(argv if argv is not None else ["--tree-stdin"], io.BytesIO(raw))
        rendered = stdout.getvalue() + stderr.getvalue()
        self.assertEqual(result, code, rendered)
        self.assertIn(text, rendered)
        self.assertNotIn("HIDDEN_NAME", rendered)
        self.assertNotIn("a" * 40, rendered)

    def overlay(self):
        return [record(name, gate.trusted_id(name)) for name in gate.REVIEW_FILES]

    def test_clean(self):
        self.invoke(self.base, 0, '"一致示例数": 3')

    def test_order_independent(self):
        self.invoke(b"".join(reversed(self.rows)), 0)

    def test_full_overlay(self):
        self.invoke(self.base + b"".join(self.overlay()), 0, '"工具文件数": 3')

    def test_partial_overlay(self):
        self.invoke(self.base + self.overlay()[0], 1, "检查目录缺件")

    def test_other_tool(self):
        self.invoke(self.base + record("review-exams/other.py"), 1, "额外的检查目录文件")

    def test_changed_tool(self):
        self.invoke(self.base + record(gate.REVIEW_FILES[1]), 1, "检查工具与可信副本不同")

    def test_changed_tool_mode(self):
        name = gate.REVIEW_FILES[1]
        self.invoke(self.base + record(name, gate.trusted_id(name), "100755"), 1, "检查工具与可信副本不同")

    def test_untrusted_tool_path(self):
        with self.assertRaises(gate.InvalidListing):
            gate.trusted_id("review-exams/untrusted.py")

    def test_extra_bank_in_exams(self):
        self.invoke(self.base + record("Source/Data/exams/HIDDEN_NAME.json", "a" * 40), 1, "数据区有未审文件")

    def test_extra_demo(self):
        self.invoke(self.base + record("Source/Data/exams/demo_extra.json"), 1, "数据区有未审文件")

    def test_extra_opaque_file(self):
        self.invoke(self.base + record("Source/Assets/opaque.bin"), 1, "原始文件集合")

    def test_bank_outside_data(self):
        self.invoke(self.base + record("other/HIDDEN_NAME.json"), 1, "原始文件集合")

    def test_case_insensitive_pdf(self):
        self.invoke(self.base + record("other/HIDDEN_NAME.PdF"), 1, "含 PDF")

    def test_missing_exam(self):
        self.invoke(self.base.replace(self.examples[0], b""), 1, "示例缺失")

    def test_missing_catalog(self):
        self.invoke(self.base.replace(self.index[0], b""), 1, "目录索引缺失")

    def test_changed_exam(self):
        self.invoke(self.base.replace(self.examples[0], record(next(iter(gate.EXAMS)))), 1, "示例内容或权限")

    def test_changed_catalog(self):
        self.invoke(self.base.replace(self.index[0], record(next(iter(gate.CATALOG)))), 1, "目录索引内容或权限")

    def test_changed_known_source(self):
        self.invoke(self.base.replace(self.extra[0], record("Source/interface.swift", "a" * 40)), 1, "原始文件集合")

    def test_symlink(self):
        self.invoke(self.base + record("HIDDEN_NAME", mode="120000"), 1, "禁止链接")

    def test_submodule(self):
        self.invoke(self.base + record("other", mode="160000", kind="commit"), 1, "子模块")

    def test_bad_mode(self):
        self.invoke(self.base + record("other", mode="100600"), 1, "非常规模式")

    def test_empty_or_truncated(self):
        for raw in (b"", self.base[:-1], b"bad\0", self.base + b"\0"):
            with self.subTest(length=len(raw)):
                self.invoke(raw, 2)

    def test_duplicate(self):
        self.invoke(self.base + self.examples[0], 2)

    def test_case_collision(self):
        self.invoke(self.base + record("source/interface.swift"), 2)

    def test_normalization_collision(self):
        self.invoke(self.base + record("caf\u00e9") + record("cafe\u0301"), 2)

    def test_invalid_paths(self):
        for path in ("../x", "/x", "x/", "x//y", "x\\y", "x:y", "x/./test", ".GIT/HEAD",
                     "HIDDEN_NAME\n", "file\u202epdf", "trailing. ", "x" * 2049):
            with self.subTest(length=len(path)):
                self.invoke(self.base + record(path), 2)

    def test_invalid_utf8(self):
        self.invoke(self.base + record("a").replace(b"\ta\0", b"\t\xff\0"), 2)

    def test_invalid_id(self):
        for oid in ("0" * 40, "a" * 39, "g" * 40):
            self.invoke(self.base + record("other", oid), 2)

    def test_size_limit(self):
        self.invoke(b"x" * (gate.LIMIT + 1), 2)

    def test_count_limit(self):
        self.invoke(record("other") * (gate.MAX_RECORDS + 1), 2)

    def test_access_failure(self):
        with patch.object(gate, "trusted_id", side_effect=OSError("HIDDEN_NAME")):
            self.invoke(self.base + record(gate.REVIEW_FILES[0]), 2)

    def test_usage(self):
        self.invoke(b"", 0, "git ls-tree", ["--help"])
        self.invoke(b"", 2, "需提供", ["HIDDEN_NAME"])


if __name__ == "__main__":
    unittest.main()
