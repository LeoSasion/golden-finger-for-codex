"""Manage the Golden Finger instruction block in one explicit Codex project."""

import os
from pathlib import Path
import re
import shutil
import tempfile


START = "<!-- golden-finger-scope:start -->"
END = "<!-- golden-finger-scope:end -->"
BLOCK = f"""{START}
## Codex金手指 · 当前项目

- 在本 Codex 项目里，遇到普通的是非题或单选题，先加载 `$golden-finger`，检查窗口，再用 `request_decision` 提问。在收到答案前等待。普通文字提问和 `request_user_input` / `request_user_input_async` 都排在金手指分流之后。保持原选项顺序。
- 当已知下一步要发起 Codex 系统权限申请（例如沙箱提权、网络或文件访问）时，先用 `$golden-finger` 的 `request_consent` 说明确切动作、权限及理由。只有收到适用于该动作的同意才发起 Codex 原生权限申请。原生审批仍按宿主规则完成；已经弹出的原生卡由 Desktop 处理。
- 项目绑定只规定路由，每次决定独立处理。窗口不可达时询问是启动窗口还是解绑本项目。用户要求解绑时移除此标记块。
- 收到回执先看 `request.state`。只有 `pending` 或 `running` 才继续轮询；`polling.terminal=true` 时立即用终态结果继续，保留 `polling` 字段不表示还要等待。额外等待报错不撤销已经收到的答案。
{END}"""


def block_span(text):
    starts = list(re.finditer(rf"(?m)^{re.escape(START)}\r?$", text))
    ends = list(re.finditer(rf"(?m)^{re.escape(END)}\r?$", text))
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1 or starts[0].end() >= ends[0].start():
        raise ValueError("Golden Finger scope markers are incomplete or duplicated. Review the project instructions.")
    end = ends[0].end()
    return starts[0].start(), end + int(text[end:end + 1] == "\n")


def project_instruction_files(directory):
    root = directory.resolve(strict=True)
    home = Path.home().resolve()
    codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex").resolve()
    if (not root.is_dir() or home.is_relative_to(root) or codex_home.is_relative_to(root)
            or root.is_relative_to(codex_home)):
        raise ValueError("Choose a specific Codex project directory outside the user's Codex home.")
    instructions = root / "AGENTS.md"
    override = root / "AGENTS.override.md"
    for path in (instructions, override):
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.resolve().parent != root)):
            raise ValueError(f"Project instructions must be a regular file inside the project: {path}")
    return root, override if override.exists() else instructions, (instructions, override)


def replace_instructions(path, before, after):
    if before == after:
        return False
    # Write beside the original so a failed edit leaves the original intact.
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".golden-finger-scope-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(after)
            stream.close()
            current = path.read_bytes() if path.exists() else None
            if current != before or path.is_symlink():
                raise ValueError(f"Project instructions changed while editing: {path}")
            if before is not None:
                shutil.copymode(path, temporary)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return True


def edit_project_scope(directory, action):
    root, active, paths = project_instruction_files(directory)
    contents = {}
    for path in paths:
        raw = path.read_bytes() if path.exists() else None
        encoding = "utf-8-sig" if raw and raw.startswith(b"\xef\xbb\xbf") else "utf-8"
        text = raw.decode(encoding) if raw is not None else ""
        contents[path] = raw, encoding, text, block_span(text)

    changed = []
    for path, (raw, encoding, text, span) in contents.items():
        if action == "bind-project" and path == active:
            newline = "\r\n" if "\r\n" in text else "\n"
            block = BLOCK.replace("\n", newline) + newline
            if span is None:
                separator = newline if text and not text.endswith("\n") else ""
                updated = text + separator + block
            else:
                updated = text[:span[0]] + block + text[span[1]:]
        elif action == "unbind-project" and span is not None:
            updated = text[:span[0]] + text[span[1]:]
        else:
            continue
        if replace_instructions(path, raw, updated.encode(encoding)):
            changed.append(str(path))
    bound = action == "bind-project" or (action == "project-status" and contents[active][3] is not None)
    return {"ok": True, "project_root": str(root), "instructions": str(active), "bound": bound, "changed": changed}
