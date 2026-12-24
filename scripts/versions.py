"""Stage and publish existing PRD.md / 方案.md. See references/versions.md."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import tempfile

PRD, PLAN = "PRD.md", "方案.md"
SCOPES = {"prd": (PRD,), "plan": (PLAN,), "both": (PRD, PLAN)}


def archive(root, version, name):
    if not re.fullmatch(r"V[1-9][0-9]*", version):
        raise ValueError("归档版本格式应为 V1、V2 等")
    directory = root / "prd"
    if directory.is_symlink():
        raise ValueError("归档目录不能是符号链接")
    return directory / (version + (".md" if name == PRD else ".方案.md"))


def read_doc(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"仅接受已有普通文档：{path}")
    data = path.read_bytes()
    if not data.decode("utf-8-sig").strip():
        raise ValueError(f"拒绝空白文档：{path}")
    return data


ANSWERS = "## 6. 待确认问题与回答"
LEGACY = "## 7. 待消化的新需求"
PENDING = "## 7. 新增需求（待消化）"


def workshop_draft(data):
    """Normalize one known legacy heading in a working copy, never the input."""
    lines = data.decode("utf-8").splitlines(keepends=True)
    answers = [i for i, line in enumerate(lines) if line.rstrip() == ANSWERS]
    if len(answers) != 1 or not prd_version(data):
        return data
    sections = [i for i in range(answers[0] + 1, len(lines))
                if lines[i].rstrip() in (LEGACY, PENDING)]
    if len(sections) > 1:
        raise ValueError("检测到多份第 7 节，请先核对并合并工作稿中的历史块")
    if sections:
        i = sections[0]
        lines[i] = lines[i].replace(LEGACY, PENDING, 1)
    return "".join(lines).encode("utf-8")


def prepare(root, scope, restore=None):
    names = SCOPES[scope]
    originals = {name: read_doc(root / name) for name in names}
    drafts = ({n: read_doc(archive(root, restore, n)) for n in names}
              if restore is not None else originals)
    if PRD in names:
        drafts = {**drafts, PRD: workshop_draft(drafts[PRD])}
    work = Path(tempfile.mkdtemp(prefix="prd-edit-"))
    (work / "before").mkdir()
    (work / "draft").mkdir()
    for name in names:
        (work / "before" / name).write_bytes(originals[name])
        (work / "draft" / name).write_bytes(drafts[name])
    info = {"root": str(root.resolve()), "scope": scope, "restore": restore}
    (work / "info.json").write_text(json.dumps(info), encoding="utf-8")
    return work


def write_doc(path, data, mode, create=False):
    """Replace a single file atomically, or link without clobbering an archive."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
            os.chmod(temp, mode)
            if create:
                os.link(temp, path)
            else:
                os.replace(temp, path)
        finally:
            if temp.exists():
                temp.unlink()


def prd_version(data):
    match = re.search(r"^\|\s*当前版本\s*\|\s*(V[1-9][0-9]*)\s*\|",
                      data.decode("utf-8-sig"), flags=re.M)
    return match.group(1) if match else None


def publish(root, work, scope, version=None):
    info = json.loads((work / "info.json").read_text(encoding="utf-8"))
    if info["root"] != str(root.resolve()) or info["scope"] != scope:
        raise ValueError("目标或授权范围与工作稿不符")
    if version == "":
        raise ValueError("归档版本不能为空")
    if info.get("restore") and not version:
        raise ValueError("历史恢复须保留当前版并升版")
    names = SCOPES[scope]
    before = {name: read_doc(work / "before" / name) for name in names}
    draft = {name: read_doc(work / "draft" / name) for name in names}
    if PRD in names and workshop_draft(draft[PRD]) != draft[PRD]:
        raise ValueError("请先更新工作稿中的旧版第 7 节标题")
    if before == draft:
        raise ValueError("无变动，不发布")
    if PRD in names:
        current = prd_version(before[PRD])
        proposed = prd_version(draft[PRD])
        if version:
            archive(root, version, PRD)
            if current and current != version:
                raise ValueError("当前版本与归档版本不符")
            expected = "V" + str(int(version[1:]) + 1)
        else:
            expected = current
        if (current or proposed) and proposed != expected:
            raise ValueError(f"请核对 PRD 当前版本，应为 {expected}")
    modes = {}
    pending = {}
    for name in names:
        path = root / name
        if read_doc(path) != before[name]:
            raise ValueError(f"原稿已变化，请先合并：{path}")
        modes[name] = stat.S_IMODE(path.stat().st_mode)
        if version:
            dest = archive(root, version, name)
            if dest.exists() or dest.is_symlink():
                if read_doc(dest) != before[name]:
                    raise ValueError(f"同名档案内容不同，未覆盖：{dest}")
            else:
                pending[name] = dest
    written = []
    created = []
    try:
        for name, dest in pending.items():
            dest.parent.mkdir(exist_ok=True)
            write_doc(dest, before[name], 0o600, create=True)
            created.append(name)
        for name in names:
            path = root / name
            if read_doc(path) != before[name]:
                raise ValueError(f"发布期间原稿变化：{name}")
            if draft[name] != before[name]:
                write_doc(path, draft[name], modes[name])
                written.append(name)
        if any(read_doc(root / n) != draft[n] for n in names):
            raise ValueError("发布核验不一致")
    except BaseException as error:
        conflicts = []
        for name in reversed(written):
            path = root / name
            try:
                if read_doc(path) != draft[name]:
                    raise ValueError("发布后被修改")
                write_doc(path, before[name], modes[name])
                if read_doc(path) != before[name]:
                    raise ValueError("恢复校验失败")
            except (OSError, ValueError):
                conflicts.append(name)
        if not conflicts:
            for name in created:
                if read_doc(pending[name]) == before[name]:
                    pending[name].unlink()
        if conflicts:
            raise RuntimeError(f"请手动核对 {conflicts}，原稿在 {work / 'before'}") from error
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("prepare")
    start.add_argument("--restore", metavar="Vn")
    commit = sub.add_parser("publish")
    for p in (start, commit):
        p.add_argument("root", type=Path)
        p.add_argument("--scope", required=True, choices=SCOPES)
    commit.add_argument("work", type=Path)
    mode = commit.add_mutually_exclusive_group(required=True)
    mode.add_argument("--same-version", action="store_true")
    mode.add_argument("--archive", metavar="Vn")
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            print(prepare(args.root, args.scope, args.restore))
        else:
            publish(args.root, args.work, args.scope, args.archive)
            print("已写入并核验", *SCOPES[args.scope])
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
