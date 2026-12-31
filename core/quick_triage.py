"""Bounded read-only triage. Recommendations never grant write permission."""
import ast
from pathlib import Path
import re

from core.candidate import git_run
from core.quick_control import checkpoint


def assess(issue):
    from core.quick_admission import classify
    info = classify(issue)
    return info["blocks"] + info["warnings"]


def names(source):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return {}, set()
    defs, imports = {}, set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs[node.name] = node.lineno
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            if getattr(node, "module", None):
                imports.update(node.module.split("."))
            for item in node.names:
                imports.update(item.name.split("."))
    return defs, imports


def _class_targets(targets, preferred, sources):
    """Map explicit class APIs to issue-named members, including property setters."""
    result = []
    for row in targets:
        path = row["path"]
        parts = Path(path).parts
        packages = parts[int(parts[0] == "src"):-1]
        if not packages or not preferred.intersection(row["symbols"]):
            continue
        try:
            tree = ast.parse(sources[path])
        except (SyntaxError, ValueError, RecursionError):
            continue
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            members = {m.name for m in cls.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
            hits = preferred & members
            if hits:
                result.append((path, packages, cls.name, hits))
    # A package may expose a concrete subclass instead of its mixin. Follow
    # only a single explicit sibling import in another issue-matched source.
    for path, packages, name, hits in tuple(result):
        for other, raw in sources.items():
            if (Path(other).parent != Path(path).parent or other == path
                    or name.encode() not in raw):
                continue
            try:
                tree = ast.parse(raw)
            except (SyntaxError, ValueError, RecursionError):
                continue
            aliases = {x.asname or x.name for n in tree.body if isinstance(n, ast.ImportFrom)
                       and n.level == 1 and n.module == Path(path).stem for x in n.names if x.name == name}
            for cls in tree.body:
                if isinstance(cls, ast.ClassDef) and any(isinstance(b, ast.Name) and b.id in aliases
                                                        for b in cls.bases):
                    result.append((path, packages, cls.name, hits))
    return result


def _class_tests(raw, targets):
    """Require package import, class use and an actual member access in the test file."""
    if not any(name.encode() in raw for _, _, name, _ in targets):
        return
    try:
        tree = ast.parse(raw)
    except (SyntaxError, ValueError, RecursionError):
        return
    used, attributes, imports = set(), set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            attributes.add(node.attr)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            imports.update((tuple(node.module.split(".")), x.name, x.asname or x.name) for x in node.names)
    for path, packages, name, members in targets:
        hits = sorted(members & attributes)
        if hits and any(cls == name and alias in used and packages[:len(pkg)] == pkg
                        for pkg, cls, alias in imports):
            yield path, f"导入并使用 {name} · 访问 {', '.join(hits)}"


def analyze(root, env, issue):
    files = sorted(git_run(root, ["ls-files", "-z", "--", "*.py"]).stdout.split("\0"))
    title = issue["title"][:512]
    body = (issue.get("body") or "")[:16000]
    # Short uppercase API names are often the only unambiguous locator in a title.
    acronyms = set(re.findall(r"\b[A-Z]{3}\b", title)) - {"API", "URL", "CLI", "SDK"}
    words = set(re.findall(r"[A-Za-z_]\w{3,}", title + "\n" + body)) | acronyms
    words -= set("test pytest http https example error import from return None True False github self main assert setup __init__".split())
    preferred = (set(re.findall(r"[A-Za-z_]\w{3,}", title)) & words) | acronyms
    test_files, modules = [], []
    for path in files:
        if not path or not path.isprintable() or any(p.startswith(".") for p in path.split("/")):
            continue
        if any(path == t or path.startswith(t + "/") for t in env.tests) and re.search(r"(?:^|/)test_[^/]+\.py$|_test\.py$", path):
            test_files.append(path)
        elif not re.search(r"(^|/)tests?/", path):
            modules.append(path)

    def priority(path):
        stem = Path(path).stem.removeprefix("test_").removesuffix("_test")
        return (stem not in preferred, stem not in words, len(path), path)

    def read(paths):
        remaining = 12 * 1024**2
        for path in sorted(paths, key=priority)[:800]:
            checkpoint()
            f = root / path
            if f.resolve() != f or not f.is_file() or f.stat().st_size > min(512 * 1024, remaining):
                continue
            raw = f.read_bytes()
            remaining -= len(raw)
            yield path, raw

    ranked, sources = [], {}
    seen = 0
    for path, raw in read(modules):
        seen += 1
        stem = Path(path).stem
        keys = {m.decode() for m in re.findall(rb"(?m)^\s*(?:async\s+)?(?:def|class)\s+([a-zA-Z_]\w*)", raw)} & words
        if not keys and stem not in words:
            continue
        defs, _ = names(raw)
        matches = {name: line for name, line in defs.items() if name in words}
        weight = (9 if stem in preferred else 5 if stem in words else 0)
        weight += sum(6 if name in preferred else 2 for name in matches)
        if weight:
            ranked.append(dict(path=path, score=weight, symbols=dict(list(matches.items())[:15])))
            sources[path] = raw
    ranked.sort(key=lambda r: (-r["score"],r["path"]))
    targets = [r for r in ranked[:4] if r["score"] >= max(5, ranked[0]["score"] * .65)]
    anchors = {Path(r["path"]).stem for r in targets} - {"__init__", "base", "main", "utils", "common"}
    related = {}
    covered = set()
    # Narrow high fan-out imports only when a test names the reported symbol.
    for_module = {m: [] for m in sorted(anchors)}
    symbols = {m: {name for r in targets if Path(r["path"]).stem == m
                   for name in r["symbols"] if name in preferred} for m in anchors}
    fallback = _class_targets(targets, preferred, {r["path"]: sources[r["path"]] for r in ranked[:8]})
    indirect = []
    if anchors:
        for path, raw in read(test_files):
            stem = Path(path).stem.removeprefix("test_").removesuffix("_test")
            matched = {stem} & anchors
            if any(name.encode() in raw for name in anchors):
                matched.update(names(raw)[1] & anchors)
            if not matched and fallback:
                indirect.extend((path, source, why) for source, why in _class_tests(raw, fallback))
            for module in matched:
                hits = []
                for name in sorted(symbols[module]):
                    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
                    if stem == snake or re.search(rb"\b" + re.escape(name.encode()) + rb"\s*\(", raw):
                        hits.append(name)
                for_module[module].append((path, stem == module, hits))
    for module, candidates in for_module.items():
        narrow = len(candidates) > 5 and any(hits for _, _, hits in candidates)
        for path, same, hits in candidates:
            if narrow and not hits:
                continue
            reason = "同名模块" if same else "导入 " + module
            if hits:
                reason += " · " + ", ".join(hits)
            related[path] = reason if path not in related else related[path] + " / " + reason
            covered.add(module)
    covered_paths = {r["path"] for r in targets if Path(r["path"]).stem in covered}
    # Decide before execution. Never remove a failing file or retry with a weaker scope.
    if not related and indirect and {src for _, src, _ in indirect} == {r["path"] for r in targets}:
        for path, source, reason in indirect:
            related[path] = reason if path not in related else related[path] + " / " + reason
            covered_paths.add(source)
    return dict(covered_sources=[r["path"] for r in targets if r["path"] in covered_paths],
                warnings=assess(issue), sources=ranked[:8], tests=related,
                inspected=seen, modules=len(modules), test_files=len(test_files))


def route(root, issue, summary, repro):
    """Choose investigation depth only. Do not change limits, scope or authorizations."""
    d = summary["admission"]
    flags = []
    if summary["mode"] == "quality":
        flags.append("指定质量模式")
    if d["stack"] == "node" or d["kind"] in ("性能", "重构"):
        flags.append("子项目、性能或重构任务")
    if d["warnings"] or len(d["criteria"]) >= 4:
        flags.append("存在环境或需求风险")
    if summary.get("acceptance_cases"):
        flags.append("需要逐项核对多条验收路径")
    if re.search(r"\b(?:auth(?:entication|orization)?|credential|permission|security|password|"
                 r"race|concurrent|asyncio|deadlock|migration|threading)\b|权限|认证|并发|死锁|迁移",
                 issue["title"] + "\n" + (issue.get("body") or "")[:16000], re.I):
        flags.append("涉及敏感操作或并发")
    if len(summary.get("triage", {}).get("covered_sources", [])) > 3:
        flags.append("涉及多个候选模块")
    hint = None
    if not flags and summary.get("smart") and summary.get("adaptive"):
        hint = lightweight_target(root, issue, summary, repro, allow_balanced=True)
    name = "full" if flags else "light" if hint else "standard"
    reason = "、".join(flags) or ("复现、标题和函数定位一致" if hint else "保留常规调查")
    summary["routing"] = [{"route": name, "reason": reason}]
    print(f"执行策略 {name} · {reason}", flush=True)
    return hint


def _method_context(file, symbol):
    """Resolve a qualified method and its direct self calls in one bounded module."""
    cls, method = symbol.split(".")
    try:
        text = file.read_text(encoding="utf8")
        tree = ast.parse(text)
    except (OSError, ValueError, SyntaxError, RecursionError):
        return None
    owners = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls]
    if len(owners) != 1:
        return None
    methods = {}
    for node in owners[0].body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            methods.setdefault(node.name, []).append(node)
    if len(methods.get(method, [])) != 1:
        return None
    target = methods[method][0]
    names = [method]
    for node in ast.walk(target):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "self"
                and node.func.attr not in names and len(methods.get(node.func.attr, [])) == 1):
            names.append(node.func.attr)
    lines = text.splitlines()
    chunks = []
    for name in names[:4]:
        fn = methods[name][0]
        doc = fn.body[0] if ast.get_docstring(fn) is not None else None
        start = min([fn.lineno] + [d.lineno for d in fn.decorator_list])
        excerpt = []
        for i in range(start, fn.end_lineno + 1):
            if doc and doc.end_lineno - doc.lineno > 8 and doc.lineno <= i <= doc.end_lineno:
                if i == doc.lineno:
                    excerpt.append(f"{i}: …长文档已折叠，可按行读取…")
                continue
            excerpt.append(f"{i}: {lines[i-1]}")
        block = "\n".join(excerpt)
        if len(block) + sum(len(s) + 1 for s in chunks) > 3000:
            break
        chunks.append(block)
    return "\n".join(chunks) or None


def lightweight_target(root, issue, summary, repro, *, allow_balanced=False):
    """Select a bounded planning hint only when the title, call and scope agree."""
    from core.symbols import read_symbol_source

    info = summary.get("triage", {})
    decision = summary.get("admission", {})
    modes = ("economy", "balanced") if allow_balanced else ("economy",)
    if (summary.get("mode") not in modes or not summary.get("repro_sha256")
            or not repro or not summary.get("automatic_focus")
            or decision.get("kind") not in ("缺陷", "待确认", "功能")
            or decision.get("warnings") or len(decision.get("criteria", [])) > 1
            or not 1 <= len(info.get("tests", {})) <= 8):
        return None
    calls, aliases, constructed = set(), {}, set()
    for node in ast.walk(ast.parse(repro.decode("utf8"))):
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Attribute)):
            aliases[node.targets[0].id] = node.value.attr
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                calls.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                calls.add(node.func.attr)
                receiver = node.func.value
                if isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Name):
                    constructed.add((receiver.func.id, node.func.attr))
    calls.update({aliases[name] for name in calls if name in aliases})
    names = re.findall(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\b", issue["title"][:512])
    crash = summary.get("repro_crash")
    if crash:
        calls.intersection_update({crash["callee"]})
    for i, name in enumerate(names):
        if (i and name in calls and names[i-1][0].isupper() and names[i-1].isidentifier()
                and (crash or (names[i-1], name) in constructed)):
            names[i] = names[i-1] + "." + name
    matches = {(r["path"], name) for name in names for r in info["sources"]
               if name.split(".")[-1] in calls and (
                   name.split(".")[-1] in r["symbols"] or
                   (name.count(".") == 1 and name.split(".")[0] in r["symbols"]))}
    # A constructor and its qualified method may both appear in the same title.
    # Prefer an explicit method over its own constructor, never over another target.
    matches -= {(path, name.split(".")[0]) for path, name in matches if name.count(".") == 1}
    if len(matches) != 1:
        return None
    path, symbol = matches.pop()
    file = root / path
    if (path not in info["covered_sources"] or not file.is_relative_to(root)
            or file.resolve() != file or not file.is_file() or file.stat().st_size > 512 * 1024):
        return None
    if crash and (crash["source"] != path or crash["callee"] != symbol.split(".")[-1]):
        return None
    if symbol.count(".") == 1:
        snippet = _method_context(file, symbol)
        return (path, symbol, snippet) if snippet else None
    if decision.get("kind") == "功能":
        return None
    snippet = read_symbol_source(file, symbol, context_lines=1)
    if (snippet.get("status") != "ok" or snippet["kind"] not in ("function", "method")
            or len(snippet["source"]) > 3000):
        return None
    return path, snippet["symbol"], snippet["source"]


def describe(info):
    lines = [*info["warnings"], f"静态定位 · 读取 {info['inspected']}/{info['modules']} 个 Python 模块 · {info['test_files']} 个测试文件"]
    for r in info["sources"][:4]:
        refs = ", ".join(f"{k}@{v}" for k,v in list(r["symbols"].items())[:5])
        lines.append(f"{r['path']}  {refs}")
    for path, why in list(info["tests"].items())[:8]:
        lines.append(f"  {path} · {why}")
    if not info["tests"]:
        lines.append("未找到可靠的定向入口，需核实默认测试范围")
    return "\n".join(lines)
