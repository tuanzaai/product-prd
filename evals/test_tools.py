"""Offline behavioral regression tests. Run python3 -B -m unittest discover -s evals."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import reselect
import select_components
import versions as v


def choice(value, evidence="测试依据"):
    return {"value": value, "evidence": evidence}


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.base = {k: choice("no") for k in reselect.IDS}
        self.base.update(destructive_ops=choice("yes"), audit_needed=choice("yes"))

    def test_cli_indirect_change_and_preservation(self):
        req = {"before": self.base, "changes": {"scheduled": choice("yes", "定时触发测试")}}
        out = subprocess.check_output([sys.executable, "-B", str(SCRIPTS / "reselect.py"), "-"],
                                      input=json.dumps(req), text=True)
        result = json.loads(out)
        self.assertEqual(result["missing_baseline"], [])
        self.assertEqual(result["features"], {**self.base, **req["changes"]})
        self.assertEqual({d["id"]: d["to"] for d in result["decision_changes"]},
                         {"s12": "必选", "s15": "必选"})
        self.assertEqual(result["table"].count("| s"), 17)

    def test_later_then_remove(self):
        result = reselect.reselect({"before": self.base, "changes": {"scheduled": choice("later")}})
        self.assertEqual([d["to"] for d in result["decision_changes"]], ["二期", "二期"])
        undo = reselect.reselect({"before": result["features"], "changes": {"scheduled": choice("no")}})
        self.assertEqual([d["to"] for d in undo["decision_changes"]], ["放弃", "放弃"])

    def test_evidence_only(self):
        out = reselect.reselect({"before": self.base, "changes": {"scheduled": choice("no", "单次触发")}})
        self.assertEqual(out["changed_features"], ["scheduled"])
        self.assertEqual(out["decision_changes"], [])

    def test_unknown_incomplete_baseline(self):
        out = reselect.reselect({"before": {}, "changes": {"scheduled": choice("yes")}})
        self.assertEqual(len(out["missing_baseline"]), 14)
        self.assertEqual(out["table"].count("❓ 待确认"), 13)

    def test_invalid_feature(self):
        for change in ({"s12": choice("yes")}, {"scheduled": choice("bad")},
                       {"scheduled": choice("yes", "")}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                reselect.reselect({"before": self.base, "changes": change})

    def test_original_selector_consistency(self):
        for key in self.base:
            for val in ("yes", "no", "later", "unknown"):
                changes = {key: choice(val)}
                res = reselect.reselect({"before": self.base, "changes": changes})
                expected = select_components.select_components({**self.base, **changes})
                self.assertEqual(res["table"], select_components.render_markdown(expected))


class VersionTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name) / "目录 带空格"
        self.root.mkdir()
        self.old = {v.PRD: "| 当前版本 | V1 |\nFR1 原需求", v.PLAN: "方案 V1"}
        self.new = {v.PRD: "| 当前版本 | V2 |\nFR1 原需求\nFR2 新需求", v.PLAN: "方案 V2"}
        for name, data in self.old.items():
            (self.root / name).write_text(data, encoding="utf8")
        tmp = patch.object(tempfile, "tempdir", sandbox.name)
        tmp.start()
        self.addCleanup(tmp.stop)

    def stage(self, scope="both"):
        work = v.prepare(self.root, scope)
        for name in v.SCOPES[scope]:
            (work / "draft" / name).write_text(self.new[name], encoding="utf8")
        return work

    def current(self):
        return {n: (self.root / n).read_text(encoding="utf8") for n in self.old}

    def test_publish_and_restore_forward(self):
        work = self.stage()
        self.assertEqual(self.current(), self.old)
        v.publish(self.root, work, "both", "V1")
        self.assertEqual(self.current(), self.new)
        restore = v.prepare(self.root, "both", "V1")
        for name, data in self.old.items():
            self.assertEqual((restore / "draft" / name).read_text(encoding="utf8"), data)
            (restore / "draft" / name).write_text(data.replace("V1", "V3"), encoding="utf8")
        with self.assertRaises(ValueError):
            v.publish(self.root, restore, "both")
        v.publish(self.root, restore, "both", "V2")
        for name, data in self.old.items():
            self.assertEqual(v.archive(self.root, "V1", name).read_text(encoding="utf8"), data)
            self.assertEqual(v.archive(self.root, "V2", name).read_text(encoding="utf8"), self.new[name])
            self.assertEqual(self.current()[name], data.replace("V1", "V3"))

    def test_answer_does_not_bump(self):
        work = v.prepare(self.root, "prd")
        text = self.old[v.PRD] + "\n回答：PNG"
        (work / "draft" / v.PRD).write_text(text, encoding="utf8")
        v.publish(self.root, work, "prd")
        self.assertEqual(self.current(), {**self.old, v.PRD: text})
        self.assertFalse((self.root / "prd").exists())

    def test_reject_scope_change(self):
        with self.assertRaises(ValueError):
            v.publish(self.root, self.stage("prd"), "both", "V1")
        self.assertEqual(self.current(), self.old)

    def test_single_doc_and_retry(self):
        work = self.stage("plan")
        v.publish(self.root, work, "plan", "V1")
        self.assertEqual(self.current()[v.PRD], self.old[v.PRD])
        self.assertFalse((self.root / "prd" / "V1.md").exists())
        with self.assertRaises(ValueError):
            v.publish(self.root, work, "plan", "V1")

    def test_mismatched_archive(self):
        (self.root / "prd").mkdir()
        prior = self.root / "prd" / "V1.方案.md"
        prior.write_bytes(b"previous")
        with self.assertRaises(ValueError):
            v.publish(self.root, self.stage(), "both", "V1")
        self.assertEqual(self.current(), self.old)
        self.assertEqual(prior.read_bytes(), b"previous")
        self.assertFalse((self.root / "prd" / "V1.md").exists())

    def test_original_edited_after_prepare(self):
        work = self.stage()
        (self.root / v.PLAN).write_bytes(b"external")
        with self.assertRaises(ValueError):
            v.publish(self.root, work, "both", "V1")
        self.assertEqual(self.current(), {**self.old, v.PLAN: "external"})

    def test_interrupted_second_write_recovers_first(self):
        work = self.stage()
        old_write = v.write_doc

        def fail_second(path, *args, **kwargs):
            if path == self.root / v.PLAN:
                raise OSError("simulated failure")
            old_write(path, *args, **kwargs)

        with patch.object(v, "write_doc", fail_second), self.assertRaises(OSError):
            v.publish(self.root, work, "both", "V1")
        self.assertEqual(self.current(), self.old)
        self.assertFalse(list((self.root / "prd").glob("*.md")))
        v.publish(self.root, work, "both", "V1")
        self.assertEqual(self.current(), self.new)

    def test_legacy_workshop_stages_one_heading_only(self):
        source = (self.old[v.PRD] + "\n" + v.LEGACY + "\n原始引用\n" + v.ANSWERS
                  + "\n问答\n" + v.LEGACY + "\n### V1（2000-01-01，待消化）\n历史原话")
        source = source.replace("\n", "\r\n").encode()
        (self.root / v.PRD).write_bytes(source)
        work = v.prepare(self.root, "prd")
        expected = source.decode().rsplit(v.LEGACY, 1)
        self.assertEqual((work / "draft" / v.PRD).read_bytes(), v.PENDING.join(expected).encode())
        self.assertEqual((self.root / v.PRD).read_bytes(), source)
        self.assertEqual((work / "before" / v.PRD).read_bytes(), source)

    def test_duplicate_sections_keep_original(self):
        source = "\n".join([self.old[v.PRD], v.ANSWERS, v.LEGACY, "变更甲", v.PENDING, "变更乙"]).encode()
        (self.root / v.PRD).write_bytes(source)
        with self.assertRaises(ValueError):
            v.prepare(self.root, "prd")
        self.assertEqual((self.root / v.PRD).read_bytes(), source)

    def test_answer_with_technical_change_same_version(self):
        work = v.prepare(self.root, "both")
        delta = reselect.reselect({"before": {k: choice("unknown") for k in reselect.IDS},
                                   "changes": {"scheduled": choice("yes", "用户补答")}})
        self.assertEqual([(d["id"], d["to"]) for d in delta["decision_changes"]], [("s12", "必选")])
        (work / "draft" / v.PRD).write_text(self.old[v.PRD] + "\n回答：启用调度", encoding="utf8")
        (work / "draft" / v.PLAN).write_text(delta["table"], encoding="utf8")
        v.publish(self.root, work, "both")
        self.assertEqual(v.prd_version((self.root / v.PRD).read_bytes()), "V1")
        self.assertEqual(self.current()[v.PLAN], delta["table"])
        self.assertFalse((self.root / "prd").exists())

    def test_archive_reuse(self):
        (self.root / "prd").mkdir()
        prior = self.root / "prd" / "V1.md"
        prior.write_bytes((self.root / v.PRD).read_bytes())
        inode = prior.stat().st_ino
        v.publish(self.root, self.stage(), "both", "V1")
        self.assertEqual(prior.stat().st_ino, inode)
        self.assertEqual(self.current(), self.new)

    def test_no_external_overwrite_on_rollback(self):
        work = self.stage()
        old_write = v.write_doc

        def concurrent_edit(path, *args, **kwargs):
            if path == self.root / v.PLAN:
                (self.root / v.PRD).write_bytes(b"external")
                raise OSError("write failure")
            old_write(path, *args, **kwargs)

        with patch.object(v, "write_doc", concurrent_edit), self.assertRaises(RuntimeError):
            v.publish(self.root, work, "both", "V1")
        self.assertEqual(self.current()[v.PRD], "external")
        self.assertEqual(v.archive(self.root, "V1", v.PRD).read_text(encoding="utf8"), self.old[v.PRD])

    def test_archive_symlink_rejected(self):
        (self.root / "prd").symlink_to(self.root.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            v.publish(self.root, self.stage(), "both", "V1")
        self.assertEqual(self.current(), self.old)

    def test_version_guard(self):
        for version in (None, "", "V2", "../V1"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                v.publish(self.root, self.stage(), "both", version)
        self.assertEqual(self.current(), self.old)

    def test_missing_or_empty_draft(self):
        work = self.stage()
        (work / "draft" / v.PLAN).write_bytes(b" ")
        with self.assertRaises(ValueError):
            v.publish(self.root, work, "both", "V1")
        self.assertEqual(self.current(), self.old)


if __name__ == "__main__":
    unittest.main()
